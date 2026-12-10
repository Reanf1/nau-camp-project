"""仅记录日期改动后的复核建议，原行动项留给用户决定是否修改。"""

from sqlalchemy import delete, select

from app.models import MinutesItem
from app.models.projects import MinutesDateWarning
from .datetime_parser import ABSOLUTE_DATE, deadline_values


def clear(session, minutes_id, item_ids=None):
    items = select(MinutesItem.id).where(MinutesItem.minutes_id == minutes_id)
    if item_ids is not None:
        items = items.where(MinutesItem.id.in_(item_ids))
    session.execute(delete(MinutesDateWarning).where(MinutesDateWarning.item_id.in_(items)))


def refresh(session, minutes_id, day):
    clear(session, minutes_id)
    for item in session.scalars(
        select(MinutesItem).filter_by(
            minutes_id=minutes_id, deleted_at=None, item_type="action_item", due_date_status="explicit"
        )
    ):
        raw = item.due_date_raw
        # “3天后”也以数字起始，只有具体年月日或月日可直接排除。
        if not raw or ABSOLUTE_DATE.match(raw.strip()):
            continue
        parsed, suggested = deadline_values(raw, day)
        if parsed:
            session.add(MinutesDateWarning(item_id=item.id, suggested_due_display=suggested))


def list_for(session, minutes_id):
    rows = session.execute(
        select(MinutesItem, MinutesDateWarning.suggested_due_display)
        .join(MinutesDateWarning, MinutesDateWarning.item_id == MinutesItem.id)
        .where(MinutesItem.minutes_id == minutes_id, MinutesItem.deleted_at.is_(None))
        .order_by(MinutesItem.ordinal, MinutesItem.id)
    )
    return [
        dict(
            item_id=i.id,
            content=i.content,
            due_date_raw=i.due_date_raw,
            current_due_display=i.due_time_display or (i.due_date and i.due_date.isoformat()),
            suggested_due_display=value,
        )
        for i, value in rows
    ]
