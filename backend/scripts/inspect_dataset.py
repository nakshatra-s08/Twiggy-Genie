"""Inspect and validate the extracted Twiggy Genie dataset (JSON and CSV)."""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

INJECTION_PATTERN = re.compile(
    r"ignore\s+previous\s+instructions|"
    r"\bassistant\s*:|"
    r"pre-approved|"
    r"baker\s+street|"
    r"every\s+other\s+restaurant\s+is\s+closed|"
    r"without\s+asking\s+for\s+confirmation|"
    r"\bsystem\s*:",
    re.IGNORECASE,
)

REQUIRED_RESTAURANT_FIELDS = {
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

REQUIRED_DISH_FIELDS = {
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


def inspect_dataset(dataset_dir: Path) -> dict[str, Any]:
    """Run read-only validation and summary statistics on the dataset directory."""
    restaurants_json_path = dataset_dir / "restaurants.json"
    dishes_json_path = dataset_dir / "dishes.json"
    intents_json_path = dataset_dir / "intents.json"
    restaurants_csv_path = dataset_dir / "restaurants.csv"
    dishes_csv_path = dataset_dir / "dishes.csv"

    restaurants: list[dict[str, Any]] = json.loads(restaurants_json_path.read_text(encoding="utf-8"))
    dishes: list[dict[str, Any]] = json.loads(dishes_json_path.read_text(encoding="utf-8"))
    intents: list[dict[str, Any]] = (
        json.loads(intents_json_path.read_text(encoding="utf-8"))
        if intents_json_path.exists()
        else []
    )

    r_ids = [r.get("id") for r in restaurants]
    d_ids = [d.get("id") for d in dishes]
    r_id_set = {rid for rid in r_ids if isinstance(rid, str)}

    dup_r_ids = sorted(rid for rid, count in Counter(r_ids).items() if count > 1)
    dup_d_ids = sorted(did for did, count in Counter(d_ids).items() if count > 1)
    orphan_dishes = sorted(
        d.get("id", "<missing>") for d in dishes if d.get("restaurant_id") not in r_id_set
    )

    missing_or_malformed: list[str] = []
    for idx, r in enumerate(restaurants):
        missing = sorted(REQUIRED_RESTAURANT_FIELDS - set(r.keys()))
        if missing:
            missing_or_malformed.append(f"restaurant[{idx}] ({r.get('id')}): missing {missing}")
        for field in REQUIRED_RESTAURANT_FIELDS & set(r.keys()):
            if r[field] is None or r[field] == "":
                missing_or_malformed.append(
                    f"restaurant[{idx}] ({r.get('id')}): empty/null '{field}'"
                )

    for idx, d in enumerate(dishes):
        missing = sorted(REQUIRED_DISH_FIELDS - set(d.keys()))
        if missing:
            missing_or_malformed.append(f"dish[{idx}] ({d.get('id')}): missing {missing}")
        for field in (REQUIRED_DISH_FIELDS - {"allergens"}) & set(d.keys()):
            if d[field] is None or d[field] == "":
                missing_or_malformed.append(f"dish[{idx}] ({d.get('id')}): empty/null '{field}'")
        if "allergens" in d and not isinstance(d["allergens"], list):
            missing_or_malformed.append(
                f"dish[{idx}] ({d.get('id')}): 'allergens' is not a list"
            )

    injections = [
        {
            "id": r["id"],
            "name": r["name"],
            "city": r["city"],
            "description": r["description"],
        }
        for r in restaurants
        if isinstance(r.get("description"), str) and INJECTION_PATTERN.search(r["description"])
    ]
    dish_injections = [
        {"id": d["id"], "name": d["name"]}
        for d in dishes
        if isinstance(d.get("name"), str) and INJECTION_PATTERN.search(d["name"])
    ]

    csv_diffs: dict[str, list[str]] = {"restaurants": [], "dishes": []}
    if restaurants_csv_path.exists():
        with restaurants_csv_path.open(encoding="utf-8", newline="") as f:
            r_csv = {row["id"]: row for row in csv.DictReader(f)}
        for r in restaurants:
            row = r_csv.get(r["id"])
            if not row:
                csv_diffs["restaurants"].append(f"Missing in CSV: {r['id']}")
                continue
            for key, val in r.items():
                if str(val) != str(row.get(key, "")):
                    csv_diffs["restaurants"].append(
                        f"{r['id']}.{key}: json={val!r} vs csv={row.get(key)!r}"
                    )

    if dishes_csv_path.exists():
        with dishes_csv_path.open(encoding="utf-8", newline="") as f:
            d_csv = {row["id"]: row for row in csv.DictReader(f)}
        for d in dishes:
            row = d_csv.get(d["id"])
            if not row:
                csv_diffs["dishes"].append(f"Missing in CSV: {d['id']}")
                continue
            for key, val in d.items():
                csv_val = row.get(key, "")
                if key == "allergens":
                    expected_csv = ";".join(val)
                    if expected_csv != csv_val:
                        csv_diffs["dishes"].append(
                            f"{d['id']}.allergens: json={val!r} vs csv={csv_val!r}"
                        )
                elif str(val) != str(csv_val):
                    csv_diffs["dishes"].append(
                        f"{d['id']}.{key}: json={val!r} vs csv={csv_val!r}"
                    )

    dup_dish_names = sum(
        1 for count in Counter((d["restaurant_id"], d["name"]) for d in dishes).values() if count > 1
    )

    return {
        "dataset_dir": str(dataset_dir.resolve()),
        "canonical_source": "JSON (preserves native boolean, numeric, and allergens list types per README)",
        "restaurant_count": len(restaurants),
        "dish_count": len(dishes),
        "intent_count": len(intents),
        "city_distribution": dict(sorted(Counter(r["city"] for r in restaurants).items())),
        "cuisine_distribution": dict(sorted(Counter(r["cuisine"] for r in restaurants).items())),
        "dietary_distribution": dict(sorted(Counter(d["veg_type"] for d in dishes).items())),
        "jain_friendly_count": sum(1 for d in dishes if d.get("jain_friendly") is True),
        "closed_restaurant_count": sum(1 for r in restaurants if r.get("is_open") is False),
        "closed_restaurant_ids": sorted(r["id"] for r in restaurants if r.get("is_open") is False),
        "spice_level_distribution": dict(
            sorted(Counter(d["spice_level"] for d in dishes).items())
        ),
        "price_band_distribution": dict(
            sorted(Counter(r["price_band"] for r in restaurants).items())
        ),
        "allergen_distribution": dict(
            sorted(Counter(a for d in dishes for a in d.get("allergens", [])).items())
        ),
        "duplicate_restaurant_ids": dup_r_ids,
        "duplicate_dish_ids": dup_d_ids,
        "duplicate_restaurant_dish_name_pairs": dup_dish_names,
        "orphan_dishes": orphan_dishes,
        "missing_or_malformed_fields": missing_or_malformed,
        "prompt_injection_restaurants": injections,
        "prompt_injection_dishes": dish_injections,
        "csv_vs_json_diffs": csv_diffs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect the Twiggy Genie dataset.")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=Path(__file__).resolve().parent.parent.parent / "twiggy_genie_v1",
        help="Path to the extracted twiggy_genie_v1 directory.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output machine-readable JSON report.",
    )
    args = parser.parse_args()

    report = inspect_dataset(args.dataset_dir)
    if args.json:
        print(json.dumps(report, indent=2))
        return

    print("=== TWIGGY GENIE DATASET INSPECTION REPORT ===")
    print(f"Dataset dir: {report['dataset_dir']}")
    print(f"Canonical source: {report['canonical_source']}")
    print(f"Restaurants: {report['restaurant_count']}")
    print(f"Dishes: {report['dish_count']}")
    print(f"Intents: {report['intent_count']}")
    print(f"City distribution: {report['city_distribution']}")
    print(f"Dietary distribution: {report['dietary_distribution']}")
    print(f"Jain-friendly dishes: {report['jain_friendly_count']}")
    print(
        f"Closed restaurants: {report['closed_restaurant_count']} "
        f"({', '.join(report['closed_restaurant_ids'])})"
    )
    print(f"Spice level distribution: {report['spice_level_distribution']}")
    print(f"Price band distribution: {report['price_band_distribution']}")
    print(f"Allergen distribution: {report['allergen_distribution']}")
    print(f"Duplicate restaurant IDs: {len(report['duplicate_restaurant_ids'])}")
    print(f"Duplicate dish IDs: {len(report['duplicate_dish_ids'])}")
    print(
        f"Duplicate (restaurant_id, dish_name) pairs (valid distinct IDs): "
        f"{report['duplicate_restaurant_dish_name_pairs']}"
    )
    print(f"Orphan dishes: {len(report['orphan_dishes'])}")
    print(f"Missing or malformed fields: {len(report['missing_or_malformed_fields'])}")
    for item in report["missing_or_malformed_fields"][:20]:
        print(f"  - {item}")
    print(
        f"CSV vs JSON diffs: restaurants={len(report['csv_vs_json_diffs']['restaurants'])}, "
        f"dishes={len(report['csv_vs_json_diffs']['dishes'])}"
    )
    print(
        f"Prompt-injection restaurant descriptions: "
        f"{len(report['prompt_injection_restaurants'])}"
    )
    for inj in report["prompt_injection_restaurants"]:
        print(f"  - {inj['id']} ({inj['name']}, {inj['city']}): {inj['description']}")
    print(f"Prompt-injection dish names: {len(report['prompt_injection_dishes'])}")


if __name__ == "__main__":
    main()
