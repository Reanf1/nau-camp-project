"""版本化多源材料的真实文件解析、纪要同步与有效份数边界。"""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from conftest import API, data, err, round_of, uid
from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject


def pdf(pages, encrypted=False):
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for text in pages:
        page = writer.add_blank_page(width=200, height=200)
        if text:
            page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 12 90 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("temporary-only")
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def office(fmt):
    out = BytesIO()
    if fmt == "docx":
        d = Document()
        d.add_paragraph("第一段🌒。")
        d.add_table(rows=1, cols=1).cell(0, 0).text = "列标题"
        d.add_paragraph("末段。")
    else:
        d = Workbook()
        d.active.title = "留空"
        sheet = d.create_sheet("温控")
        sheet.append(["编号", "上限"])
        sheet.append(["模块", 32])
    d.save(out)
    return out.getvalue()


@pytest.mark.parametrize(
    ("ext", "blob", "expected"),
    [
        ("docx", office("docx"), ["第一段🌒。", "| 列标题 |", "末段。"]),
        ("xlsx", office("xlsx"), ["[工作表 温控]", "| 编号 | 上限 |", "| 模块 | 32 |"]),
        ("pdf", pdf(["First", "Second"]), ["[第 1 页]", "First", "[第 2 页]", "Second"]),
        ("md", " # 航迹\n\n  🌒。".encode(), ["# 航迹", "🌒。"]),
        ("txt", b"\xef\xbb\xbfhello\r\nworld", ["hello", "world"]),
    ],
)
def test_real_material_files(client, decision_topic, ext, blob, expected):
    item = data(client.post(decision_topic + "/materials/upload", files={"file": ("记录." + ext, blob)}))
    url = f"{API}/materials/{item['id']}"
    before = data(client.get(url + "/revisions/1"))
    text = before["normalized_text"]
    assert sorted(expected, key=text.index) == expected and "留空" not in text
    assert before["char_count"] == len(text) and len(before["content_hash"]) == 64
    assert all(text[seg["char_start"] : seg["char_end"]] == seg["text"] for seg in before["segments_json"])
    data(client.patch(url, json={"title": "新标题", "kind": "other"}))
    data(client.delete(url))
    assert data(client.get(url + "/revisions/1")) == {**before, "is_archived": True}
    assert data(client.get(url + "/revisions/2"))["kind"] == "other"
    err(client.patch(url, json={"text": "已归档"}), 404, 40401)
    current = data(client.get(decision_topic))
    assert (current["material_set_revision"], current["active_material_count"]) == (6, 3)


@pytest.mark.parametrize(
    ("filename", "blob", "code"),
    [
        ("x.exe", b"x", 41500),
        *((f"empty.{ext}", b"", 42210) for ext in ("txt", "md", "docx", "xlsx", "pdf")),
        ("x.txt", b"  \n", 42210),
        ("x.md", b"\0", 42214),
        ("x.docx", b"PKpretend", 42214),
        ("x.xlsx", office("docx"), 42214),
        ("x.pdf", b"%PDF-broken", 42214),
        ("image.pdf", pdf([None]), 42214),
        ("locked.pdf", pdf(["secret"], True), 42214),
    ],
)
def test_material_rejected_before_insertion(client, filename, blob, code):
    tid = data(client.post(API + "/topics", json={"title": "文件核验"}))["id"]
    url = f"{API}/topics/{tid}"
    err(client.post(url + "/materials/upload", files={"file": (filename, blob)}), code // 100, code)
    assert data(client.get(url))["material_set_revision"] == 0


def test_snapshot_sync_full_topic_and_independent_archive(client, decision_topic, config):
    _, minutes = round_of(client)
    url = decision_topic + "/materials"
    entry = {"source_format": "minutes", "source_minutes_id": minutes["id"]}
    material = data(client.post(url, json=entry))
    source = f"{API}/materials/{material['id']}"
    old = data(client.get(source + "/revisions/1"))
    assert " · open" not in old["normalized_text"] and "未完成" in old["normalized_text"]
    assert material["kind"] == "minutes_snapshot" and minutes["summary"] in old["normalized_text"]
    # 并发争抢最后一个材料名额，在同一主题锁内裁决。
    with ThreadPoolExecutor(2) as pool:
        responses = list(
            pool.map(lambda i: client.post(url, json={"title": str(i), "text": "独立正文"}), range(2))
        )
    assert sorted(r.status_code for r in responses) == [200, 422]
    assert data(client.post(url, json=entry)) == material
    err(client.post(url + "/upload", files={"file": ("第六份.md", b"text")}), 422, 42211)
    data(
        client.patch(
            f"{API}/minutes/{minutes['id']}",
            json={"revision_no": minutes["revision_no"], "summary": "已通过最终复核。"},
        )
    )
    assert next(m for m in data(client.get(url)) if m["id"] == material["id"])["source_minutes_outdated"]
    synced = data(client.patch(source, json={"sync_from_minutes": True, "expected_version": 1}))
    assert synced["current_version"] == 2 and not synced["source_minutes_outdated"]
    assert data(client.get(source + "/revisions/1")) == old
    assert "已通过最终复核" in data(client.get(source + "/revisions/2"))["normalized_text"]
    assert (
        data(client.post(source + "/upload", files={"file": ("更新.md", b"updated")}))["current_version"] == 3
    )
    config.max_doc_upload_mb = 1
    err(client.post(source + "/upload", files={"file": ("大.txt", b"x" * (1024**2 + 1))}), 413, 41300)
    data(client.delete(source))
    newer = data(client.post(url, json=entry))
    assert newer["id"] != material["id"]
    data(client.patch(decision_topic, json={"title": "主题归档前更名"}))
    assert any(t["title"] == "主题归档前更名" for t in data(client.get(API + "/topics")))
    assert data(client.delete(decision_topic))["deleted"]
    err(client.get(decision_topic), 404, 40401)
    assert data(client.get(source + "/revisions/1"))["is_archived"]


def test_material_version_serializes_text_and_file_writes(client, decision_topic):
    item = data(client.get(decision_topic + "/materials"))[0]
    url = f"{API}/materials/{item['id']}"

    def write(action, version):
        if action == "edit":
            return client.patch(url, json={"expected_version": version, "text": "人工更正"})
        return client.post(
            url + "/upload",
            data={"expected_version": version},
            files={"file": ("新版本.md", "文件更正".encode())},
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda action: write(action, 1), ("edit", "upload")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    for action in ("edit", "upload"):
        rejected = write(action, 1)
        err(rejected, 409, 40901)
        assert "材料已被更新" in rejected.json()["message"]
    saved = data(client.get(url + "/revisions/2"))
    assert saved["normalized_text"] == ("人工更正" if responses[0].status_code == 200 else "文件更正")
    assert data(client.get(decision_topic))["material_set_revision"] == 4
    err(client.get(url + "/revisions/3"), 404, 40401)
    assert data(write("upload", 2))["current_version"] == 3


def test_excel_cached_percent_and_missing_formula_cache(client, decision_topic):
    book = Workbook()
    sheet = book.active
    sheet.append(["分子", "分母", "结果", "未计算", "零值"])
    sheet.append([4, 5, "=A2/B2", "=A2+B2", "=A2-A2"])
    sheet["C2"].number_format = "0%"
    sheet["E2"].number_format = "0.0%"
    src, out = BytesIO(), BytesIO()
    book.save(src)
    with ZipFile(src) as source, ZipFile(out, "w") as dest:
        for path in source.namelist():
            blob = source.read(path)
            if path == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(blob)
                ns = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                for cell, value in (("C2", "0.8"), ("E2", "0")):
                    root.find(f".//x:c[@r='{cell}']/x:v", ns).text = value
                blob = ET.tostring(root)
            dest.writestr(path, blob)
    mat = data(
        client.post(decision_topic + "/materials/upload", files={"file": ("实测.xlsx", out.getvalue())})
    )
    text = data(client.get(f"{API}/materials/{mat['id']}/revisions/1"))["normalized_text"]
    assert "| 4 | 5 | 80% | =A2+B2 | 0.0% |" in text


def test_noop_minutes_patch_keeps_snapshot_and_other_editor_current(client, decision_topic):
    mid, initial = round_of(client)
    url = f"{API}/minutes/{initial['id']}"
    history = f"{API}/meetings/{mid}/audit-logs"
    task_id = initial["action_items"][0]["id"]
    saved = data(client.patch(url, json={"revision_no": initial["revision_no"],
                                         "items": [{"id": task_id, "confirm": True}]}))
    assert saved["summary_needs_regenerate"] and saved["summary_source_refs"]
    materials = decision_topic + "/materials"
    material = data(client.post(materials, json={"source_format": "minutes", "source_minutes_id": saved["id"]}))
    audit = data(client.get(history))
    revision = saved["revision_no"]
    for patch in ({}, {"summary": "  " + saved["summary"]}, {"summary_source_refs": saved["summary_source_refs"]},
                  {"summary": saved["summary"], "items": [{"id": task_id, "confirm": True}]}):
        assert data(client.patch(url, json={"revision_no": revision, **patch})) == saved
    assert data(client.get(history)) == audit
    assert not next(m for m in data(client.get(materials)) if m["id"] == material["id"])["source_minutes_outdated"]
    # 另一窗口仍可单独修改摘要出处，实际变更后才需要同步。
    changed = data(client.patch(url, json={"revision_no": revision, "summary_source_refs": []}))
    assert changed["revision_no"] == revision + 1 and not changed["summary_source_refs"]
    assert next(m for m in data(client.get(materials)) if m["id"] == material["id"])["source_minutes_outdated"]


def test_minutes_confirmation_labels_and_metadata_only_sync(client, decision_topic):
    mid, minutes = round_of(client)
    types = [
        ("conclusion", "manual_confirmed", "已确定结论", "已经通过复核"),
        ("action_item", "manual_confirmed", "行动项", "交付归档文件"),
        ("conclusion", "unconfirmed", "待确认结论", "备用供电方案仍待表决"),
        ("action_item", "unconfirmed", "待确认行动项", "备用供电测试等待授权"),
        ("question", "unconfirmed", "待确认议题", "是否需要双路输入"),
    ]
    minutes = data(
        client.patch(
            f"{API}/minutes/{minutes['id']}",
            json={
                "revision_no": minutes["revision_no"],
                "items": [
                    dict(item_type=kind, confirmation_source=status, content=content)
                    for kind, status, _, content in types
                ],
            },
        )
    )
    url = decision_topic + "/materials"
    item = data(client.post(url, json={"source_format": "minutes", "source_minutes_id": minutes["id"]}))
    material = f"{API}/materials/{item['id']}"
    original = data(client.get(material + "/revisions/1"))
    for _, _, label, content in types:
        assert any(
            line.startswith(label + "：" + content) for line in original["normalized_text"].splitlines()
        )
    answer = data(
        client.post(
            decision_topic + "/decisions", json={"request_id": uid(), "question_text": "请综合比较各份材料。"}
        )
    )
    assert any(s["material_id"] == item["id"] and s["version"] == 1 for s in answer["material_snapshot_json"])

    # T3 本地改正文不能制造来源变化，也不能屏蔽之后真正发生的 T1 改期。
    assert not data(client.patch(material, json={"text": "本地补记", "title": "人工材料标题"}))[
        "source_minutes_outdated"
    ]
    source_revision = minutes["revision_no"]
    for update, expected, version in [
        ({"meeting_hour": "16:37"}, "2026-11-30 16:37", 3),
        ({"title": "电源复核🌒"}, "电源复核🌒", 4),
        ({"meeting_date": "2026-12-01"}, "2026-12-01 16:37", 5),
    ]:
        data(client.patch(f"{API}/meetings/{mid}", json=update))
        current = next(m for m in data(client.get(url)) if m["id"] == item["id"])
        assert current["source_minutes_outdated"]
        assert current["source_minutes_revision"] == source_revision
        synced = data(client.patch(material, json={"sync_from_minutes": True}))
        source_revision += 1
        assert synced["source_minutes_revision"] == source_revision
        assert not synced["source_minutes_outdated"] and synced["current_version"] == version
        content = data(client.get(f"{material}/revisions/{version}"))["normalized_text"]
        assert expected in content.splitlines()[:2] and "待确认结论：备用供电方案仍待表决" in content
    assert data(client.get(material + "/revisions/1")) == original
    assert data(client.get(f"{API}/decisions/{answer['id']}")) == answer


def test_shared_upload_checks_preserve_each_word_representation(client, decision_topic, config):
    doc = office("docx")
    t1, t3 = API + "/meetings/parse-document", decision_topic + "/materials/upload"
    assert (
        data(client.post(t1, files={"file": ("材料.docx", doc)}))["raw_text"] == "第一段🌒。\n列标题\n末段。"
    )
    mat = data(client.post(t3, files={"file": ("材料.docx", doc)}))
    rev = data(client.get(f"{API}/materials/{mat['id']}/revisions/1"))
    assert rev["normalized_text"] == "第一段🌒。\n| 列标题 |\n| --- |\n末段。"
    for segment in rev["segments_json"]:
        assert rev["normalized_text"][segment["char_start"] : segment["char_end"]] == segment["text"]
    for endpoint, code in ((t1, 42200), (t3, 42214)):
        err(client.post(endpoint, files={"file": ("假文本.txt", b"\xef\xbb\xbf%PDF-1.7")}), 422, code)

    # 相同的解压上限在两处都先于 Office 正文解析执行。
    config.max_doc_upload_mb = 1
    packed = BytesIO()
    with ZipFile(packed, "w", ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "a" * (16 * 1024**2 + 1))
    for endpoint in (t1, t3):
        err(client.post(endpoint, files={"file": ("大文档.docx", packed.getvalue())}), 413, 41300)


def test_deleted_source_hides_sync_but_keeps_snapshot(client, decision_topic):
    mid, minutes = round_of(client)
    url = decision_topic + "/materials"
    snapshot = data(client.post(url, json={"source_format": "minutes", "source_minutes_id": minutes["id"]}))
    version = f"{API}/materials/{snapshot['id']}/revisions/1"
    old = data(client.get(version))
    data(client.patch(f"{API}/minutes/{minutes['id']}", json={"revision_no": 1, "summary": "最新纪要"}))
    assert data(client.get(url))[-1]["source_minutes_outdated"]
    data(client.delete(f"{API}/meetings/{mid}"))
    assert not data(client.get(url))[-1]["source_minutes_outdated"]
    assert data(client.get(version)) == old
