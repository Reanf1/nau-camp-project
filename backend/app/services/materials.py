"""所有材料写入先锁主题。每个版本不可变，归档或主题软删除后仍可按版本回查。"""

from hashlib import sha256

from app.core.errors import AppError
from app.db.base import utcnow
from app.models import Meeting, Minutes, MinutesItem
from app.models.decisions import (
    DecisionAnswer,
    DecisionTopic,
    MaterialRevision,
    TopicMaterial,
)
from app.schemas.decisions import MaterialOut, RevisionOut, TopicOut
from sqlalchemy import func, select
from sqlalchemy.orm import defer

from .export_service import KINDS, STATUS
from .material_files import normalize


def topic(s, tid, lock=False):
    row = s.get(DecisionTopic, tid, with_for_update=lock)
    if not row or row.deleted:
        raise AppError(404, 40401, "主题不存在或已删除")
    return row


def active(tid):
    return select(TopicMaterial).filter_by(topic_id=tid, archived_at=None)


def topic_views(s, rows):
    rows = list(rows)
    if not rows:
        return []
    ids = [row.id for row in rows]
    counts = dict(s.execute(select(TopicMaterial.topic_id, func.count()).where(
        TopicMaterial.topic_id.in_(ids), TopicMaterial.archived_at.is_(None)
    ).group_by(TopicMaterial.topic_id)).all())
    latest = dict(s.execute(select(DecisionAnswer.topic_id, func.max(DecisionAnswer.created_at)).where(
        DecisionAnswer.topic_id.in_(ids)
    ).group_by(DecisionAnswer.topic_id)).all())
    return [
        TopicOut(
            **{k: getattr(row, k) for k in ("id", "title", "description", "deleted", "material_set_revision",
                                          "created_at", "updated_at")},
            active_material_count=counts.get(row.id, 0),
            latest_analysis_at=latest.get(row.id),
        )
        for row in rows
    ]


def topic_view(s, row):
    return topic_views(s, [row])[0]


def revision(s, mid, version, *, metadata_only=False):
    query = select(MaterialRevision).filter_by(material_id=mid, version=version)
    if metadata_only:
        query = query.options(defer(MaterialRevision.normalized_text), defer(MaterialRevision.segments_json))
    row = s.scalar(query)
    if row is None:
        raise AppError(404, 40401, "材料版本不存在")
    return row


def history(s, mid, version):
    row = revision(s, mid, version)
    m = s.get(TopicMaterial, mid)
    return RevisionOut(
        **{k: getattr(row, k) for k in RevisionOut.model_fields if k != "is_archived"},
        is_archived=m.archived_at is not None,
    )


def meeting_header(meeting):
    title = "\n".join(line.strip() for line in meeting.title.splitlines() if line.strip())
    return f"{title}\n{meeting.meeting_date} {meeting.meeting_hour}"


def source_outdated(s, m, r):
    if not m.source_minutes_id:
        return False
    source = s.get(Minutes, m.source_minutes_id)
    if not source:
        return False
    meeting = s.get(Meeting, source.meeting_id)
    if not meeting or meeting.deleted:
        return False
    if source.revision_no != r.source_minutes_revision:
        return True
    header = meeting_header(meeting)
    # 局部编辑或文件重传属于材料本身，来源是否变化须与最近导入或同步的纪要比较。
    prefix = s.scalar(
        select(func.substr(MaterialRevision.normalized_text, 1, len(header) + 1))
        .where(MaterialRevision.material_id == m.id, MaterialRevision.source_format == "minutes")
        .order_by(MaterialRevision.version.desc())
        .limit(1)
    )
    return prefix not in (header, header + "\n")


def view(s, m, r=None):
    r = r or revision(s, m.id, m.current_version, metadata_only=True)
    return MaterialOut(
        **{
            k: getattr(m, k)
            for k in (
                "id",
                "topic_id",
                "kind",
                "current_version",
                "source_minutes_id",
                "archived_at",
                "created_at",
                "updated_at",
            )
        },
        **{
            k: getattr(r, k)
            for k in ("title", "source_filename", "source_format", "char_count", "source_minutes_revision")
        },
        material_revision_id=r.id,
        source_minutes_outdated=source_outdated(s, m, r),
    )


def minutes_text(s, rid):
    row = s.scalar(select(Minutes).filter_by(id=rid).with_for_update())
    if not row or not row.document_id:
        raise AppError(422, 42200, "请选择已保存的纪要")
    meeting = s.get(Meeting, row.meeting_id)
    if meeting.deleted:
        raise AppError(404, 40401, "来源会议已删除")
    lines = [meeting_header(meeting), row.summary]
    for i in s.scalars(
        select(MinutesItem)
        .filter_by(minutes_id=rid, deleted_at=None)
        .order_by(MinutesItem.ordinal, MinutesItem.id)
    ):
        details = [i.content, i.owner, i.due_time_display]
        if i.item_type == "action_item":
            details.append(STATUS.get("open" if i.status == "todo" else i.status))
        if i.confirmation_source == "unconfirmed" or i.item_type == "question":
            label = KINDS[i.item_type]
        else:
            label = "已确定结论" if i.item_type == "conclusion" else "行动项"
        lines.append(label + "：" + " · ".join(filter(None, details)))
    return meeting.title, "\n".join(filter(None, lines)), row.revision_no


def save(db, *, tid=None, mid=None, body=None, upload=None, archive=False, expected_version=None):
    expected_version = getattr(body, "expected_version", expected_version)
    incoming = upload[2] if upload else getattr(body, "text", None)
    # 文件和粘贴正文先在事务外分段；改标题时直接复用不可变版本的正文和坐标。
    prepared = normalize(incoming) if incoming is not None else None
    with db.write() as s:
        if mid is not None:
            tid = s.scalar(select(TopicMaterial.topic_id).filter_by(id=mid))
            if tid is None:
                raise AppError(404, 40401, "材料不存在")
        owner = topic(s, tid, lock=True)
        if mid is not None:
            m = s.get(TopicMaterial, mid)
            if m.archived_at:
                raise AppError(404, 40401, "材料已归档")
            if expected_version is not None and expected_version != m.current_version:
                raise AppError(409, 40901, "材料已被更新，请刷新最新版本后核对再保存")
            if archive:
                m.archived_at = utcnow()
                owner.material_set_revision += 1
                s.flush()
                return view(s, m)
            old = revision(s, mid, m.current_version)
            title, text, fmt, filename, source_rev = (
                old.title,
                old.normalized_text,
                old.source_format,
                old.source_filename,
                old.source_minutes_revision,
            )
        else:
            rid = body.source_minutes_id if body and body.source_format == "minutes" else None
            if rid:
                existing = s.scalar(active(tid).filter_by(source_minutes_id=rid))
                if existing:
                    return view(s, existing)
            if s.scalar(select(func.count()).select_from(active(tid).subquery())) >= 5:
                raise AppError(422, 42211, "每个主题最多保留五份有效材料")
            m = TopicMaterial(topic_id=tid, kind="document", source_minutes_id=rid, current_version=0)
            title, text, fmt, filename, source_rev = None, "", "paste", None, None
            s.add(m)
        if upload:
            filename, fmt, text, requested_title, kind = upload
            title = requested_title or (title if mid else filename)
            m.kind = kind or m.kind
        else:
            if getattr(body, "sync_from_minutes", False) or getattr(body, "source_format", None) == "minutes":
                if not m.source_minutes_id:
                    raise AppError(422, 42200, "该材料没有来源纪要")
                source_title, text, source_rev = minutes_text(s, m.source_minutes_id)
                title, fmt, filename = title or source_title, "minutes", None
                m.kind = "minutes_snapshot"
            if body.text is not None:
                text, fmt, filename = body.text, "paste", None
            title = body.title or title
            if body.kind and getattr(body, "source_format", None) != "minutes":
                m.kind = body.kind
        if m.kind == "minutes_snapshot" and not m.source_minutes_id:
            raise AppError(422, 42200, "纪要材料须从已保存的纪要导入")
        if prepared is not None:
            text, segments = prepared
        elif mid is not None and not getattr(body, "sync_from_minutes", False):
            segments = old.segments_json
        else:
            text, segments = normalize(text)
        m.current_version += 1
        owner.material_set_revision += 1
        s.flush()
        r = MaterialRevision(
            material_id=m.id,
            version=m.current_version,
            kind=m.kind,
            title=title,
            source_format=fmt,
            source_filename=filename,
            normalized_text=text,
            segments_json=segments,
            char_count=len(text),
            content_hash=sha256(text.encode()).hexdigest(),
            source_minutes_revision=source_rev,
        )
        s.add(r)
        s.flush()
        return view(s, m, r)
