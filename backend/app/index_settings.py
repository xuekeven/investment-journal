from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database_models import IndexCollectionSetting
from app.models import IndexCollectionConfig, IndexCollectionItem


DEFAULTS = (
    ("csi-300", "沪深300", "沪深300,300ETF"),
    ("csi-500", "中证500", "中证500,中证小盘500,500ETF"),
    ("gold", "黄金", "黄金,上海金,金ETF"),
    ("sp-500", "标普500", "标普500,标准普尔500"),
    ("nasdaq-100", "纳斯达克100", "纳斯达克100,纳指100,纳指,纳斯达克"),
    ("other-qdii", "其他QDII", ""),
)


def get_index_settings(session: Session | None = None) -> IndexCollectionConfig:
    stored = {
        row.family_id: row
        for row in session.scalars(select(IndexCollectionSetting)).all()
    } if session is not None else {}
    items = []
    for position, (family_id, name, keywords) in enumerate(DEFAULTS):
        row = stored.get(family_id)
        items.append(IndexCollectionItem(
            id=family_id,
            name=name,
            order=row.sort_order if row else position,
            on_exchange=row.on_exchange if row else True,
            off_exchange=row.off_exchange if row else True,
            keywords=row.keywords if row else keywords,
        ))
    return IndexCollectionConfig(items=sorted(items, key=lambda item: item.order))


def save_index_settings(session: Session, config: IndexCollectionConfig) -> IndexCollectionConfig:
    expected = {item[0] for item in DEFAULTS}
    if len(config.items) != len(expected) or {item.id for item in config.items} != expected:
        raise ValueError("基金种类必须完整且不能重复")
    if any(not item.on_exchange and not item.off_exchange for item in config.items):
        raise ValueError("每种基金至少选择一个采集范围")
    if any(len(item.keywords.strip()) > 200 for item in config.items):
        raise ValueError("关键词不能超过 200 字")
    for order, item in enumerate(config.items):
        row = session.get(IndexCollectionSetting, item.id)
        if row is None:
            row = IndexCollectionSetting(family_id=item.id)
            session.add(row)
        row.sort_order = order
        row.on_exchange = item.on_exchange
        row.off_exchange = item.off_exchange
        row.keywords = item.keywords.strip()
    session.commit()
    return get_index_settings(session)


def allows(config: IndexCollectionConfig, family_id: str, venue: str) -> bool:
    item = next((item for item in config.items if item.id == family_id), None)
    if item is None:
        return False
    return item.on_exchange if venue == "场内" else item.off_exchange


def matches_keywords(config: IndexCollectionConfig, family_id: str, name: str) -> bool:
    item = next((item for item in config.items if item.id == family_id), None)
    if item is None:
        return False
    tokens = [token.strip().upper() for token in item.keywords.replace("，", ",").split(",") if token.strip()]
    return not tokens or any(token in name.upper() for token in tokens)


def configured_keywords(config: IndexCollectionConfig, family_id: str) -> tuple[str, ...]:
    item = next((item for item in config.items if item.id == family_id), None)
    if item is None:
        return ()
    return tuple(token.strip() for token in item.keywords.replace("，", ",").split(",") if token.strip())
