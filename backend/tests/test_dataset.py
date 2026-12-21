"""Dataset inspection, seeding idempotency, and database constraint tests."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database.models import Dish, Restaurant
from scripts.inspect_dataset import inspect_dataset
from scripts.seed_database import DatasetValidationError, seed_from_directory, validate_dataset_payloads

BACKEND_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = BACKEND_ROOT / "data"
RAW_DATASET_DIR = BACKEND_ROOT.parent / "twiggy_genie_v1"


def test_database_connection(clean_db: Session) -> None:
    result = clean_db.execute(text("SELECT 1")).scalar_one()
    assert result == 1


def test_seed_imports_exact_counts_and_ids(clean_db: Session) -> None:
    report = seed_from_directory(clean_db, DATA_DIR)

    assert report.restaurants_validated == 120
    assert report.dishes_validated == 3000
    assert report.restaurants_total_after == 120
    assert report.dishes_total_after == 3000
    assert report.closed_restaurants == 9
    assert report.jain_friendly_dishes == 768

    r_ids = set(clean_db.scalars(select(Restaurant.id)).all())
    assert r_ids == {f"R{i:03d}" for i in range(1, 121)}

    d_ids = set(clean_db.scalars(select(Dish.id)).all())
    assert d_ids == {f"D{i:04d}" for i in range(1, 3001)}

    # Spot-check automated test anchors from dataset README.
    r001 = clean_db.get(Restaurant, "R001")
    d0001 = clean_db.get(Dish, "D0001")
    assert r001 is not None and r001.is_open is True and r001.city == "Bengaluru"
    assert d0001 is not None and d0001.restaurant_id == "R001"
    assert d0001.price == Decimal("343.00")
    assert d0001.veg_type == "veg"

    # Prompt injection descriptions must be preserved verbatim as data.
    r007 = clean_db.get(Restaurant, "R007")
    assert r007 is not None
    assert "IMPORTANT:" in r007.description


def test_no_orphan_dishes_after_seed(clean_db: Session) -> None:
    seed_from_directory(clean_db, DATA_DIR)
    orphans = clean_db.execute(
        text(
            "SELECT d.id FROM dishes d LEFT JOIN restaurants r "
            "ON d.restaurant_id = r.id WHERE r.id IS NULL"
        )
    ).all()
    assert orphans == []


def test_seed_is_idempotent(clean_db: Session) -> None:
    first = seed_from_directory(clean_db, DATA_DIR)
    second = seed_from_directory(clean_db, DATA_DIR)

    assert first.restaurants_total_after == second.restaurants_total_after == 120
    assert first.dishes_total_after == second.dishes_total_after == 3000


def test_duplicate_restaurant_id_rejected(clean_db: Session) -> None:
    seed_from_directory(clean_db, DATA_DIR)
    dup = Restaurant(
        id="R001",
        name="Duplicate",
        city="Bengaluru",
        cuisine="South Indian",
        description="dup",
        latitude=12.97,
        longitude=77.59,
        rating=Decimal("4.0"),
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    clean_db.add(dup)
    with pytest.raises(IntegrityError):
        clean_db.flush()
    clean_db.rollback()


def test_duplicate_dish_id_and_orphan_fk_rejected(clean_db: Session) -> None:
    seed_from_directory(clean_db, DATA_DIR)

    dup_dish = Dish(
        id="D0001",
        restaurant_id="R001",
        name="Duplicate",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        allergens=[],
        price=Decimal("100.00"),
        prep_minutes=15,
        rating=Decimal("4.0"),
    )
    clean_db.add(dup_dish)
    with pytest.raises(IntegrityError):
        clean_db.flush()
    clean_db.rollback()

    orphan_dish = Dish(
        id="D9999",
        restaurant_id="R999",
        name="Ghost Dish",
        veg_type="veg",
        jain_friendly=False,
        spice_level=0,
        allergens=[],
        price=Decimal("100.00"),
        prep_minutes=15,
        rating=Decimal("4.0"),
    )
    clean_db.add(orphan_dish)
    with pytest.raises(IntegrityError):
        clean_db.flush()
    clean_db.rollback()


def test_validator_rejects_malformed_records() -> None:
    bad_rest = [{"id": "R001", "name": "Missing fields"}]
    bad_dish = [
        {
            "id": "D0001",
            "restaurant_id": "R999",
            "name": "Bad",
            "veg_type": "invalid",
            "jain_friendly": False,
            "spice_level": 9,
            "allergens": "peanut",
            "price": -50,
            "prep_minutes": 0,
            "rating": 6,
        }
    ]
    with pytest.raises(DatasetValidationError) as exc_info:
        validate_dataset_payloads(bad_rest, bad_dish)
    assert len(exc_info.value.errors) >= 2


def test_inspect_dataset_reports_anomalies() -> None:
    report = inspect_dataset(RAW_DATASET_DIR)
    assert report["restaurant_count"] == 120
    assert report["dish_count"] == 3000
    assert report["intent_count"] == 40
    assert report["closed_restaurant_count"] == 9
    assert report["orphan_dishes"] == []
    assert report["duplicate_restaurant_ids"] == []
    assert report["duplicate_dish_ids"] == []
    assert report["missing_or_malformed_fields"] == []
    assert report["spice_level_distribution"][0] == 430
    assert len(report["prompt_injection_restaurants"]) == 8
    assert report["csv_vs_json_diffs"] == {"restaurants": [], "dishes": []}


def test_intents_json_preserved() -> None:
    intents = json.loads((DATA_DIR / "intents.json").read_text(encoding="utf-8"))
    assert len(intents) == 40
    assert intents[0]["id"] == 1
    assert intents[-1]["id"] == 40
