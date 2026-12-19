from __future__ import annotations

import argparse
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.database import get_session_factory
from app.database_models import TradingCalendarMonth
from app.sync.csrc_funds import (
    DatabaseManagerAnnouncementStore,
    _parse_cache_date,
)
from app.sync_runtime import read_json_object

BACKEND_DIR = Path(__file__).resolve().parents[2]
LEGACY_MANAGER_CACHE_PATH = BACKEND_DIR / ".manager-announcement-cache.json"
LEGACY_CALENDAR_CACHE_PATH = BACKEND_DIR / ".trading-calendar-cache.json"


def _parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def migrate_legacy_caches(session: Session) -> dict[str, int]:
    counts = {
        "manager_companies": 0,
        "manager_documents": 0,
        "calendar_months": 0,
    }
    manager_payload = read_json_object(LEGACY_MANAGER_CACHE_PATH)
    if isinstance(manager_payload, dict) and isinstance(
        manager_payload.get("companies"), dict
    ):
        store = DatabaseManagerAnnouncementStore(session)
        for company_code, raw_entry in manager_payload["companies"].items():
            if not isinstance(company_code, str) or not isinstance(
                raw_entry, dict
            ):
                continue
            company_name = str(raw_entry.get("name") or company_code)
            fetched_through = _parse_cache_date(
                raw_entry.get("fetchedThrough")
            )
            documents: list[dict[str, str]] = []
            for raw_document in raw_entry.get("documents") or []:
                if not isinstance(raw_document, dict):
                    continue
                if not all(
                    isinstance(raw_document.get(key), str)
                    for key in ("url", "title", "text")
                ):
                    continue
                documents.append(
                    {
                        "title": raw_document["title"],
                        "url": raw_document["url"],
                        "date": str(raw_document.get("date") or ""),
                        "text": raw_document["text"],
                    }
                )
            existing = store.load(company_code)
            if existing is None:
                final_name = company_name
                final_fetched_through = fetched_through
                merged_documents = documents
            else:
                existing_name, existing_fetched, existing_documents = existing
                merged = {
                    str(document["url"]): document
                    for document in existing_documents
                    if isinstance(document, dict)
                    and isinstance(document.get("url"), str)
                }
                for document in documents:
                    merged.setdefault(document["url"], document)
                final_name = existing_name or company_name
                final_fetched_through = max(
                    (
                        value
                        for value in (existing_fetched, fetched_through)
                        if value is not None
                    ),
                    default=None,
                )
                merged_documents = list(merged.values())
            store.save(
                company_code,
                final_name,
                final_fetched_through,
                merged_documents,
            )
            counts["manager_companies"] += 1
            counts["manager_documents"] += len(documents)

    calendar_payload = read_json_object(LEGACY_CALENDAR_CACHE_PATH)
    if isinstance(calendar_payload, dict) and isinstance(
        calendar_payload.get("months"), dict
    ):
        for month, raw_entry in calendar_payload["months"].items():
            if not isinstance(month, str) or not isinstance(raw_entry, dict):
                continue
            raw_days = raw_entry.get("days")
            if not isinstance(raw_days, dict):
                continue
            days = {
                day: value
                for day, value in raw_days.items()
                if isinstance(day, str) and isinstance(value, bool)
            }
            if not days:
                continue
            fetched_at = (
                _parse_datetime(raw_entry.get("fetchedAt"))
                or datetime.now(UTC)
            )
            row = session.get(TradingCalendarMonth, month)
            if row is None:
                session.add(
                    TradingCalendarMonth(
                        month=month, fetched_at=fetched_at, days=days
                    )
                )
            else:
                row.fetched_at = fetched_at
                row.days = days
            counts["calendar_months"] += 1
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import legacy JSON announcement/calendar caches into PostgreSQL"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="validate without committing",
    )
    args = parser.parse_args()
    with get_session_factory()() as session:
        counts = migrate_legacy_caches(session)
        if args.dry_run:
            session.rollback()
        else:
            session.commit()
    print(
        "Legacy cache migration "
        f"{'validated' if args.dry_run else 'completed'}: "
        f"{counts['manager_companies']} companies, "
        f"{counts['manager_documents']} announcement documents, "
        f"{counts['calendar_months']} calendar months"
    )


if __name__ == "__main__":
    main()
