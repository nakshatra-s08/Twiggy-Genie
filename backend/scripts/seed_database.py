"""Strict validation and idempotent PostgreSQL/SQLAlchemy seeding for Twiggy Genie."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

# Ensure backend root is importable when executed directly as a script.
BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database.connection import get_session_factory  # noqa: E402
from app.database.models import SUPPORTED_VEG_TYPES, Dish, Restaurant  # noqa: E402

REQUIRED_RESTAURANT_KEYS = {
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
}

REQUIRED_DISH_KEYS = {
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
}


class DatasetValidationError(ValueError):
    """Raised when one or more records fail validation prior to ingestion."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        preview = "\n  - ".join(errors[:20])
        suffix = f"\n  ... and {len(errors) - 20} more" if len(errors) > 20 else ""
        super().__init__(f"Dataset validation failed with {len(errors)} error(s):\n  - {preview}{suffix}")


@dataclass
class IngestionReport:
    """Summary returned after a successful transactional ingestion run."""

    restaurants_validated: int = 0
    dishes_validated: int = 0
    restaurants_upserted: int = 0
    dishes_upserted: int = 0
    restaurants_total_after: int = 0
    dishes_total_after: int = 0
    closed_restaurants: int = 0
    jain_friendly_dishes: int = 0
    warnings: list[str] = field(default_factory=list)


def _to_decimal(value: Any, field_name: str, context: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{context}: '{field_name}' must be a valid number")
    try:
        dec = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{context}: '{field_name}' is not a valid decimal: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"{context}: '{field_name}' must be finite")
    return dec


def _validate_restaurants(raw: Any) -> tuple[list[dict[str, Any]], set[str], list[str]]:
    errors: list[str] = []
    if not isinstance(raw, list):
        raise DatasetValidationError(["restaurants.json must contain a JSON array"])

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, item in enumerate(raw):
        ctx = f"restaurants[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{ctx}: must be a JSON object")
            continue

        missing = sorted(REQUIRED_RESTAURANT_KEYS - set(item.keys()))
        if missing:
            errors.append(f"{ctx} ({item.get('id')}): missing required fields {missing}")
            continue

        rid = item["id"]
        if not isinstance(rid, str) or not rid.strip():
            errors.append(f"{ctx}: 'id' must be a non-empty string")
            continue
        rid = rid.strip()
        if rid in seen_ids:
            errors.append(f"{ctx}: duplicate restaurant id '{rid}'")
            continue
        seen_ids.add(rid)

        try:
            for str_field in ("name", "city", "cuisine", "description", "open_hours"):
                if not isinstance(item[str_field], str) or not item[str_field].strip():
                    raise ValueError(f"{ctx} ({rid}): '{str_field}' must be a non-empty string")

            lat = float(item["lat"])
            lng = float(item["lng"])
            if not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
                raise ValueError(f"{ctx} ({rid}): coordinates out of range ({lat}, {lng})")

            rating = _to_decimal(item["rating"], "rating", f"{ctx} ({rid})")
            if not (Decimal("0") <= rating <= Decimal("5")):
                raise ValueError(f"{ctx} ({rid}): rating out of range ({rating})")

            if not isinstance(item["is_open"], bool):
                raise ValueError(f"{ctx} ({rid}): 'is_open' must be a boolean")

            price_band = item["price_band"]
            if isinstance(price_band, bool) or not isinstance(price_band, int) or not (1 <= price_band <= 4):
                raise ValueError(f"{ctx} ({rid}): 'price_band' must be an integer 1..4")

            records.append(
                {
                    "id": rid,
                    "name": item["name"].strip(),
                    "city": item["city"].strip(),
                    "cuisine": item["cuisine"].strip(),
                    "description": item["description"],  # Preserve verbatim (untrusted data).
                    "latitude": lat,
                    "longitude": lng,
                    "rating": rating.quantize(Decimal("0.1")),
                    "open_hours": item["open_hours"].strip(),
                    "is_open": item["is_open"],
                    "price_band": price_band,
                }
            )
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))

    return records, seen_ids, errors


def _validate_dishes(
    raw: Any, valid_restaurant_ids: set[str]
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, list):
        raise DatasetValidationError(["dishes.json must contain a JSON array"])

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, item in enumerate(raw):
        ctx = f"dishes[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{ctx}: must be a JSON object")
            continue

        missing = sorted(REQUIRED_DISH_KEYS - set(item.keys()))
        if missing:
            errors.append(f"{ctx} ({item.get('id')}): missing required fields {missing}")
            continue

        did = item["id"]
        if not isinstance(did, str) or not did.strip():
            errors.append(f"{ctx}: 'id' must be a non-empty string")
            continue
        did = did.strip()
        if did in seen_ids:
            errors.append(f"{ctx}: duplicate dish id '{did}'")
            continue
        seen_ids.add(did)

        try:
            rid = item["restaurant_id"]
            if not isinstance(rid, str) or rid.strip() not in valid_restaurant_ids:
                raise ValueError(f"{ctx} ({did}): orphan restaurant_id {rid!r}")
            rid = rid.strip()

            name = item["name"]
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{ctx} ({did}): 'name' must be a non-empty string")

            veg_type = item["veg_type"]
            if veg_type not in SUPPORTED_VEG_TYPES:
                raise ValueError(
                    f"{ctx} ({did}): invalid veg_type {veg_type!r}; "
                    f"expected one of {SUPPORTED_VEG_TYPES}"
                )

            jain_friendly = item["jain_friendly"]
            if not isinstance(jain_friendly, bool):
                raise ValueError(f"{ctx} ({did}): 'jain_friendly' must be a boolean")
            if jain_friendly and veg_type != "veg":
                warnings.append(
                    f"{ctx} ({did}): jain_friendly=true but veg_type={veg_type!r}"
                )

            spice_level = item["spice_level"]
            if (
                isinstance(spice_level, bool)
                or not isinstance(spice_level, int)
                or not (0 <= spice_level <= 5)
            ):
                raise ValueError(
                    f"{ctx} ({did}): 'spice_level' must be an integer 0..5, got {spice_level!r}"
                )

            allergens_raw = item["allergens"]
            if not isinstance(allergens_raw, list):
                raise ValueError(f"{ctx} ({did}): 'allergens' must be a list")
            allergens: list[str] = []
            for allergen in allergens_raw:
                if not isinstance(allergen, str) or not allergen.strip():
                    raise ValueError(f"{ctx} ({did}): allergen entries must be non-empty strings")
                normalized = allergen.strip().lower()
                if normalized not in allergens:
                    allergens.append(normalized)

            price = _to_decimal(item["price"], "price", f"{ctx} ({did})")
            if price <= 0:
                raise ValueError(f"{ctx} ({did}): 'price' must be > 0, got {price}")

            prep_minutes = item["prep_minutes"]
            if isinstance(prep_minutes, bool) or not isinstance(prep_minutes, int) or prep_minutes <= 0:
                raise ValueError(
                    f"{ctx} ({did}): 'prep_minutes' must be an integer > 0, got {prep_minutes!r}"
                )

            rating = _to_decimal(item["rating"], "rating", f"{ctx} ({did})")
            if not (Decimal("0") <= rating <= Decimal("5")):
                raise ValueError(f"{ctx} ({did}): rating out of range ({rating})")

            records.append(
                {
                    "id": did,
                    "restaurant_id": rid,
                    "name": name.strip(),
                    "veg_type": veg_type,
                    "jain_friendly": jain_friendly,
                    "spice_level": spice_level,
                    "allergens": allergens,
                    "price": price.quantize(Decimal("0.01")),
                    "prep_minutes": prep_minutes,
                    "rating": rating.quantize(Decimal("0.1")),
                }
            )
        except (TypeError, ValueError) as exc:
            errors.append(str(exc))

    return records, errors, warnings


def validate_dataset_payloads(
    restaurants_raw: Any, dishes_raw: Any
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Validate both restaurant and dish payloads before any database write."""
    restaurants, valid_r_ids, r_errors = _validate_restaurants(restaurants_raw)
    dishes, d_errors, warnings = _validate_dishes(dishes_raw, valid_r_ids)
    all_errors = r_errors + d_errors
    if all_errors:
        raise DatasetValidationError(all_errors)
    return restaurants, dishes, warnings


def _dialect_insert(session: Session, model: type[Restaurant] | type[Dish]):
    dialect_name = session.get_bind().dialect.name
    if dialect_name == "postgresql":
        return pg_insert(model)
    if dialect_name == "sqlite":
        return sqlite_insert(model)
    raise NotImplementedError(f"Unsupported dialect for upsert: {dialect_name}")


def seed_from_directory(session: Session, data_dir: Path) -> IngestionReport:
    """Validate JSON dataset files and idempotently upsert them in a single transaction."""
    restaurants_path = data_dir / "restaurants.json"
    dishes_path = data_dir / "dishes.json"

    if not restaurants_path.exists():
        raise FileNotFoundError(f"Missing dataset file: {restaurants_path}")
    if not dishes_path.exists():
        raise FileNotFoundError(f"Missing dataset file: {dishes_path}")

    restaurants_raw = json.loads(restaurants_path.read_text(encoding="utf-8"))
    dishes_raw = json.loads(dishes_path.read_text(encoding="utf-8"))

    restaurants, dishes, warnings = validate_dataset_payloads(restaurants_raw, dishes_raw)

    report = IngestionReport(
        restaurants_validated=len(restaurants),
        dishes_validated=len(dishes),
        closed_restaurants=sum(1 for r in restaurants if not r["is_open"]),
        jain_friendly_dishes=sum(1 for d in dishes if d["jain_friendly"]),
        warnings=warnings,
    )

    try:
        r_insert = _dialect_insert(session, Restaurant)
        r_stmt = r_insert.values(restaurants)
        r_update_cols = {
            col.name: r_stmt.excluded[col.name]
            for col in Restaurant.__table__.columns
            if col.name != "id"
        }
        session.execute(
            r_stmt.on_conflict_do_update(index_elements=["id"], set_=r_update_cols)
        )
        report.restaurants_upserted = len(restaurants)

        # Batch dish upserts to stay comfortably below SQL parameter limits.
        batch_size = 250
        for start in range(0, len(dishes), batch_size):
            batch = dishes[start : start + batch_size]
            d_insert = _dialect_insert(session, Dish)
            d_stmt = d_insert.values(batch)
            d_update_cols = {
                col.name: d_stmt.excluded[col.name]
                for col in Dish.__table__.columns
                if col.name != "id"
            }
            session.execute(
                d_stmt.on_conflict_do_update(index_elements=["id"], set_=d_update_cols)
            )
        report.dishes_upserted = len(dishes)

        session.commit()
    except Exception:
        session.rollback()
        raise

    report.restaurants_total_after = session.query(Restaurant).count()
    report.dishes_total_after = session.query(Dish).count()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate and seed Twiggy Genie dataset.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=BACKEND_ROOT / "data",
        help="Directory containing restaurants.json and dishes.json.",
    )
    args = parser.parse_args()

    session_factory = get_session_factory()
    with session_factory() as session:
        report = seed_from_directory(session, args.data_dir)

    print("=== TWIGGY GENIE INGESTION REPORT ===")
    print(f"Source directory:       {args.data_dir.resolve()}")
    print(f"Restaurants validated:  {report.restaurants_validated}")
    print(f"Restaurants upserted:   {report.restaurants_upserted}")
    print(f"Restaurants in DB:      {report.restaurants_total_after}")
    print(f"Closed restaurants:     {report.closed_restaurants}")
    print(f"Dishes validated:       {report.dishes_validated}")
    print(f"Dishes upserted:        {report.dishes_upserted}")
    print(f"Dishes in DB:           {report.dishes_total_after}")
    print(f"Jain-friendly dishes:   {report.jain_friendly_dishes}")
    if report.warnings:
        print(f"Warnings ({len(report.warnings)}):")
        for warning in report.warnings:
            print(f"  - {warning}")


if __name__ == "__main__":
    main()
