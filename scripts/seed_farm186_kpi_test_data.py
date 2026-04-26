"""
Comprehensive KPI test data seeder for Farm 186 (KASAGAMA - ALBERT).

Covers all 20 KPI scenarios across all polarities (good/bad/neutral),
pass/breach/dq-gated states, and edge cases.

Run: python scripts/seed_farm186_kpi_test_data.py
"""

from __future__ import annotations

import sys
import os

# Allow running from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timedelta, timezone
from config.db import get_session
from sqlalchemy import text

FARM_ID = 186
ADMIN_ID = 777
DISTRICT_ID = 14
SUB_COUNTY_ID = 1001169

NOW = datetime.now(timezone.utc).replace(tzinfo=None)


def ts(days_ago: float = 0, hours_ago: float = 0) -> str:
    """Return a MySQL-compatible datetime string offset from now."""
    dt = NOW - timedelta(days=days_ago, hours=hours_ago)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def run(session):
    # -----------------------------------------------------------------------
    # 1. Fetch existing active animal IDs for this farm
    # -----------------------------------------------------------------------
    rows = session.execute(
        text("SELECT id FROM animals WHERE farm_id=:f AND status='Active' LIMIT 60"),
        {"f": FARM_ID},
    ).fetchall()
    existing_ids = [r[0] for r in rows]
    print(f"Using {len(existing_ids)} existing active animals")

    # -----------------------------------------------------------------------
    # 2. Insert test animals
    #    Mix: tagged, untagged (for track_untagged_animals_count breach),
    #         purchased (for track_purchase_intake_events neutral)
    # -----------------------------------------------------------------------
    print("\n=== Inserting test animals ===")

    new_animal_ids = []

    # 5 normal tagged animals (boost track_new_animal_events)
    for i in range(5):
        tag = f"TEST_EID_186_{i:04d}"
        vtag = f"TEST_VID_186_{i:04d}"
        result = session.execute(
            text("""
                INSERT INTO animals
                  (created_at, updated_at, administrator_id, district_id, sub_county_id,
                   farm_id, status, type, breed, sex, e_id, v_id)
                VALUES
                  (:ca, :ua, :adm, :dist, :sc,
                   :farm, 'Active', 'Cattle', 'Ankole', 'Female', :eid, :vid)
            """),
            {
                "ca": ts(days_ago=5 + i * 2),
                "ua": ts(days_ago=5 + i * 2),
                "adm": ADMIN_ID, "dist": DISTRICT_ID, "sc": SUB_COUNTY_ID,
                "farm": FARM_ID, "eid": tag, "vid": vtag,
            },
        )
        aid = result.lastrowid
        new_animal_ids.append(aid)
        print(f"  Tagged animal: id={aid} e_id={tag}")

    # 4 UNTAGGED animals (triggers track_untagged_animals_count breach)
    untagged_ids = []
    for i in range(4):
        result = session.execute(
            text("""
                INSERT INTO animals
                  (created_at, updated_at, administrator_id, district_id, sub_county_id,
                   farm_id, status, type, breed, sex)
                VALUES
                  (:ca, :ua, :adm, :dist, :sc,
                   :farm, 'Active', 'Cattle', 'Friesian', 'Female')
            """),
            {
                "ca": ts(days_ago=10 + i),
                "ua": ts(days_ago=10 + i),
                "adm": ADMIN_ID, "dist": DISTRICT_ID, "sc": SUB_COUNTY_ID,
                "farm": FARM_ID,
            },
        )
        aid = result.lastrowid
        untagged_ids.append(aid)
        new_animal_ids.append(aid)
        print(f"  UNTAGGED animal: id={aid}")

    # 3 PURCHASED animals (triggers track_purchase_intake_events neutral data)
    purchased_ids = []
    for i in range(3):
        tag = f"PURCH_EID_{i:04d}"
        vtag = f"PURCH_VID_{i:04d}"
        purchase_date = (NOW - timedelta(days=7 + i * 3)).strftime("%Y-%m-%d")
        result = session.execute(
            text("""
                INSERT INTO animals
                  (created_at, updated_at, administrator_id, district_id, sub_county_id,
                   farm_id, status, type, breed, sex, e_id, v_id,
                   was_purchases, purchase_date, purchase_price)
                VALUES
                  (:ca, :ua, :adm, :dist, :sc,
                   :farm, 'Active', 'Cattle', 'Holstein', 'Female', :eid, :vid,
                   'Yes', :pd, 1500000)
            """),
            {
                "ca": ts(days_ago=7 + i * 3),
                "ua": ts(days_ago=7 + i * 3),
                "adm": ADMIN_ID, "dist": DISTRICT_ID, "sc": SUB_COUNTY_ID,
                "farm": FARM_ID, "eid": tag, "vid": vtag,
                "pd": purchase_date,
            },
        )
        aid = result.lastrowid
        purchased_ids.append(aid)
        new_animal_ids.append(aid)
        print(f"  Purchased animal: id={aid} purchase_date={purchase_date}")

    # 3 animals created 45 days ago (outside 30-day window — test new_animal KPI boundary)
    for i in range(3):
        tag = f"OLD_EID_186_{i:04d}"
        result = session.execute(
            text("""
                INSERT INTO animals
                  (created_at, updated_at, administrator_id, district_id, sub_county_id,
                   farm_id, status, type, breed, sex, e_id, v_id)
                VALUES
                  (:ca, :ua, :adm, :dist, :sc,
                   :farm, 'Active', 'Cattle', 'Local', 'Male', :eid, :vid)
            """),
            {
                "ca": ts(days_ago=45 + i),
                "ua": ts(days_ago=45 + i),
                "adm": ADMIN_ID, "dist": DISTRICT_ID, "sc": SUB_COUNTY_ID,
                "farm": FARM_ID, "eid": tag, "vid": f"OLD_VID_{i:04d}",
            },
        )
        new_animal_ids.append(result.lastrowid)

    all_animal_ids = existing_ids + new_animal_ids
    print(f"\nTotal animal pool for events: {len(all_animal_ids)}")

    # -----------------------------------------------------------------------
    # 3. Insert events
    # -----------------------------------------------------------------------
    print("\n=== Inserting events ===")
    event_counts = {}

    def insert_event(animal_id, event_type, days_ago=0, hours_ago=0, extras=None):
        d = {"ca": ts(days_ago, hours_ago), "ua": ts(days_ago, hours_ago),
             "adm": ADMIN_ID, "dist": DISTRICT_ID, "sc": SUB_COUNTY_ID,
             "farm": FARM_ID, "animal": animal_id, "type": event_type}
        if extras:
            d.update(extras)
        cols = ["created_at", "updated_at", "administrator_id", "district_id", "sub_county_id",
                "farm_id", "animal_id", "type"]
        vals = [":ca", ":ua", ":adm", ":dist", ":sc", ":farm", ":animal", ":type"]
        if extras:
            for k in extras:
                cols.append(k)
                vals.append(f":{k}")
        session.execute(
            text(f"INSERT INTO events ({', '.join(cols)}) VALUES ({', '.join(vals)})"),
            d,
        )
        event_counts[event_type] = event_counts.get(event_type, 0) + 1

    # -------------------------------------------------------------------
    # KPI: track_milk_production_events (is_good=Yes, min=5, period=1 day)
    # Scenario A: 10 milking events TODAY → DQ pass, KPI pass
    # -------------------------------------------------------------------
    for i in range(10):
        insert_event(all_animal_ids[i % len(all_animal_ids)], "Milking",
                     hours_ago=i + 1,
                     extras={"milk": str(round(8.5 + i * 0.3, 2))})
    # Extra milking across last 28 days for minimum_event_of_animal_in_period
    for i in range(30):
        insert_event(all_animal_ids[i % len(all_animal_ids)], "Milking",
                     days_ago=1 + (i % 28),
                     extras={"milk": str(round(7.0 + (i % 5) * 0.4, 2))})

    # -------------------------------------------------------------------
    # KPI: track_rollcall_events (is_good=Yes, min=1, period=30)
    # Already 595 in last 30 days → DQ pass, KPI pass
    # Add a few more for completeness
    # -------------------------------------------------------------------
    for i in range(5):
        insert_event(all_animal_ids[i], "Roll call", days_ago=i + 1)

    # -------------------------------------------------------------------
    # KPI: track_vaccination_events (is_good=Yes, min=1, period=30)
    # Already 564 in last 30 days → DQ pass, KPI pass
    # Add a few more covering new animals
    # -------------------------------------------------------------------
    for i in range(8):
        insert_event(new_animal_ids[i % len(new_animal_ids)], "Vaccination",
                     days_ago=2 + i,
                     extras={"vaccine_id": "1", "detail": "FMD vaccine booster"})

    # -------------------------------------------------------------------
    # KPI: track_calving_events (is_good=Yes, min=1, period=30)
    # 0 in last 30 days → DQ breach, KPI breach without adding
    # Scenario: ADD calvings → DQ pass, KPI pass
    # -------------------------------------------------------------------
    for i in range(5):
        insert_event(all_animal_ids[i + 5], "Calving", days_ago=3 + i * 4,
                     extras={
                         "calf_sex": "Female" if i % 2 == 0 else "Male",
                         "calf_weight": str(30 + i * 2),
                         "detail": f"Test calving event {i+1}",
                     })

    # -------------------------------------------------------------------
    # KPI: track_disease_events (is_good=No, min=1, period=30)
    # Scenario: ADD disease test events → DQ pass, KPI BREACH (-10 pts)
    # -------------------------------------------------------------------
    for i in range(3):
        insert_event(all_animal_ids[i + 10], "Disease test", days_ago=5 + i * 3,
                     extras={"disease_id": "1", "detail": f"Test disease diagnosis {i+1}"})

    # -------------------------------------------------------------------
    # KPI: track_treatment_events (is_good=No, min=1, period=30)
    # Already 162 in last 30 days → DQ pass, KPI BREACH (-8 pts)
    # Add more treatments for different animals
    # -------------------------------------------------------------------
    for i in range(10):
        insert_event(all_animal_ids[i + 15], "Treatment", days_ago=1 + i * 2,
                     extras={"medicine_id": "1", "medicine_quantity": "10",
                             "detail": f"Test treatment record {i+1}"})

    # -------------------------------------------------------------------
    # KPI: track_abortion_events (is_good=No, min=1, period=30)
    # Already 2 in last 30 days → DQ pass, KPI BREACH (-10 pts)
    # Add 2 more for extra coverage
    # -------------------------------------------------------------------
    for i in range(2):
        insert_event(all_animal_ids[i + 25], "Abortion", days_ago=8 + i * 5,
                     extras={"detail": f"Test abortion event {i+1}"})

    # -------------------------------------------------------------------
    # KPI: track_mortality_events (is_good=No, min=1, period=30)
    # Currently 0 Slaughter/Mortality/Death in last 30 days
    # Scenario A: ADD Slaughter → DQ pass, KPI BREACH (-10 pts)
    # -------------------------------------------------------------------
    for i in range(3):
        insert_event(all_animal_ids[i + 30], "Slaughter", days_ago=6 + i * 4,
                     extras={"detail": f"Test slaughter/offtake record {i+1}",
                             "weight": str(350 + i * 20)})

    # Also add a Death event for mortality variety
    insert_event(all_animal_ids[33], "Death", days_ago=12,
                 extras={"detail": "Test death record - natural causes"})

    # -------------------------------------------------------------------
    # KPI: track_offtake_events (neutral, min=1, period=30)
    # Slaughter events above cover this → DQ pass, KPI neutral (0 pts)
    # -------------------------------------------------------------------

    # -------------------------------------------------------------------
    # KPI: track_insemination_events (is_good=Yes, min=1, period=30)
    # Already 1 Service in last 30 days → near boundary. Add more.
    # -------------------------------------------------------------------
    for i in range(6):
        insert_event(all_animal_ids[i + 35], "Service", days_ago=4 + i * 3,
                     extras={
                         "service_type": "AI" if i % 2 == 0 else "Natural",
                         "inseminator": "Dr. Okello" if i % 2 == 0 else None,
                         "simen_code": f"BULL_{i:03d}" if i % 2 == 0 else None,
                         "detail": f"Test breeding event {i+1}",
                     })

    # -------------------------------------------------------------------
    # KPI: track_pregnancy_check_events (is_good=Yes, min=1, period=30)
    # Currently 0 → DQ breach, KPI breach without adding
    # Scenario: ADD pregnancy checks → DQ pass, KPI pass
    # -------------------------------------------------------------------
    for i in range(4):
        insert_event(all_animal_ids[i + 40], "Pregnancy check", days_ago=7 + i * 4,
                     extras={
                         "pregnancy_check_results": "Positive" if i < 3 else "Negative",
                         "pregnancy_delivery_expected_date": ts(days_ago=-180 + i * 15).split(" ")[0],
                         "detail": f"Test pregnancy check {i+1}",
                     })

    # -------------------------------------------------------------------
    # KPI: track_weighing_events (is_good=Yes, min=1, period=30)
    # 186 total but 0 in last 30 days → breach. ADD weight checks.
    # -------------------------------------------------------------------
    for i in range(10):
        insert_event(all_animal_ids[i % 50], "Weight check", days_ago=2 + i * 2,
                     extras={"weight": str(280 + i * 15), "detail": f"Test weight check {i+1}"})

    # -------------------------------------------------------------------
    # KPI: track_batch_operations (is_good=Yes, min=1, period=30)
    # 4003 total Batch Treatment but 0 in last 30 days → breach. ADD.
    # -------------------------------------------------------------------
    for i in range(5):
        insert_event(all_animal_ids[i + 20], "Batch Treatment", days_ago=5 + i * 4,
                     extras={
                         "medicine_id": "2",
                         "medicine_quantity": "50",
                         "detail": f"Test batch treatment {i+1} - deworming",
                     })

    # -------------------------------------------------------------------
    # KPI: track_new_animal_events (is_good=Yes, min=1, period=30)
    # Already 10 new animals in last 30 days + our 5 new tagged ones → pass
    # -------------------------------------------------------------------

    # -------------------------------------------------------------------
    # KPI: track_minimum_event_of_animal_in_period (is_good=Yes, min=1, period=30)
    # actual = total_events_period / active_animals
    # With ~1500+ milking + roll call etc → easily >1 per animal → DQ pass, KPI pass
    # -------------------------------------------------------------------

    # -------------------------------------------------------------------
    # KPI: track_untagged_animals_count (is_good=No, min=0, period=None)
    # We inserted 4 untagged animals → actual=4 > 0 → DQ pass (min=0), KPI BREACH
    # -------------------------------------------------------------------
    print(f"  Untagged animals created: {len(untagged_ids)} → KPI breach expected")

    # -------------------------------------------------------------------
    # KPI: track_animals_without_recent_events (is_good=No, min=0, period=30)
    # actual = animals with no events in period
    # With many existing events, most have events. But the untagged+purchased
    # animals we just created need events to NOT be in this count.
    # Give all new animals at least one recent event.
    # -------------------------------------------------------------------
    for aid in new_animal_ids:
        insert_event(aid, "Roll call", days_ago=1)

    # -------------------------------------------------------------------
    # KPI: track_purchase_intake_events (neutral, min=1, period=30)
    # 3 purchased animals in last 30 days → DQ pass, KPI neutral (0 pts)
    # -------------------------------------------------------------------
    print(f"  Purchased animals: {len(purchased_ids)} → KPI neutral expected")

    # -------------------------------------------------------------------
    # KPI: track_drying_off_events (neutral, min=0) → always 0, neutral, 0 pts
    # KPI: track_offline_sync_events (neutral, min=0) → always 0, neutral, 0 pts
    # These have no data source in the system — correct behavior is 0 pts
    # -------------------------------------------------------------------

    # -------------------------------------------------------------------
    # EXTRA: 100 more varied events to hit 200+ total inserted
    # Spread across all animal IDs and last 30 days
    # -------------------------------------------------------------------
    extra_types = [
        "Milking", "Roll call", "Weight check", "Vaccination",
        "Treatment", "Batch Treatment", "Service", "Pregnancy check",
        "Note", "Temperature check",
    ]
    for i in range(100):
        etype = extra_types[i % len(extra_types)]
        aid = all_animal_ids[i % len(all_animal_ids)]
        extras = {}
        if etype == "Milking":
            extras = {"milk": str(round(6.0 + (i % 8) * 0.5, 2))}
        elif etype == "Weight check":
            extras = {"weight": str(200 + (i % 30) * 5)}
        elif etype == "Vaccination":
            extras = {"vaccine_id": str(1 + (i % 3)), "detail": "Routine vaccination"}
        elif etype == "Treatment":
            extras = {"medicine_id": str(1 + (i % 5)), "medicine_quantity": "15"}
        elif etype == "Batch Treatment":
            extras = {"medicine_id": "2", "medicine_quantity": "100"}
        elif etype == "Service":
            extras = {"service_type": "AI", "detail": "Routine AI service"}
        elif etype == "Temperature check":
            extras = {"temperature": str(round(38.2 + (i % 10) * 0.05, 2))}
        elif etype == "Note":
            extras = {"detail": f"General observation note #{i}"}
        insert_event(aid, etype, days_ago=(i % 28) + 1, extras=extras)

    # -------------------------------------------------------------------
    # Summary
    # -------------------------------------------------------------------
    session.commit()
    print("\n=== Seeding complete ===")
    print(f"New animals inserted: {len(new_animal_ids)}")
    print("Events inserted by type:")
    total = 0
    for etype, cnt in sorted(event_counts.items()):
        print(f"  {etype}: {cnt}")
        total += cnt
    print(f"Total events inserted: {total}")


def verify(session):
    """Run quick counts to verify seeding results."""
    print("\n=== Verification: last 30 days data for farm 186 ===")

    # Events by type in last 30 days
    rows = session.execute(text("""
        SELECT type, COUNT(*) cnt
        FROM events
        WHERE farm_id=:f AND created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
        GROUP BY type ORDER BY cnt DESC
    """), {"f": FARM_ID}).fetchall()
    print("Events (last 30 days):")
    for r in rows:
        print(f"  {r[0]}: {r[1]}")

    # Events today (last 1 day) - for milking KPI
    rows2 = session.execute(text("""
        SELECT type, COUNT(*) cnt
        FROM events
        WHERE farm_id=:f AND created_at >= DATE_SUB(NOW(), INTERVAL 1 DAY)
        GROUP BY type
    """), {"f": FARM_ID}).fetchall()
    print("Events (today / last 1 day):")
    for r in rows2:
        print(f"  {r[0]}: {r[1]}")

    # Animal stats
    untagged = session.execute(text("""
        SELECT COUNT(*) FROM animals
        WHERE farm_id=:f AND status='Active'
          AND (e_id IS NULL OR e_id='') AND (v_id IS NULL OR v_id='')
    """), {"f": FARM_ID}).scalar()
    print(f"Untagged active animals: {untagged}")

    new_30 = session.execute(text("""
        SELECT COUNT(*) FROM animals
        WHERE farm_id=:f AND created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
    """), {"f": FARM_ID}).scalar()
    print(f"New animals (last 30 days): {new_30}")

    purchased = session.execute(text("""
        SELECT COUNT(*) FROM animals
        WHERE farm_id=:f AND was_purchases='Yes'
          AND purchase_date >= DATE_SUB(NOW(), INTERVAL 30 DAY)
    """), {"f": FARM_ID}).scalar()
    print(f"Purchased animals (last 30 days): {purchased}")

    active_count = session.execute(text("""
        SELECT COUNT(*) FROM animals WHERE farm_id=:f AND status='Active'
    """), {"f": FARM_ID}).scalar()
    print(f"Total active animals: {active_count}")

    total_events_30 = session.execute(text("""
        SELECT COUNT(*) FROM events
        WHERE farm_id=:f AND created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
    """), {"f": FARM_ID}).scalar()
    avg_per_animal = round(total_events_30 / active_count, 2) if active_count else 0
    print(f"Total events last 30 days: {total_events_30}")
    print(f"Avg events per animal (for min_event KPI): {avg_per_animal}")

    no_recent = session.execute(text("""
        SELECT COUNT(*) FROM animals a
        WHERE a.farm_id=:f AND a.status='Active'
          AND a.id NOT IN (
              SELECT DISTINCT animal_id FROM events
              WHERE farm_id=:f AND created_at >= DATE_SUB(NOW(), INTERVAL 30 DAY)
              AND animal_id IS NOT NULL
          )
    """), {"f": FARM_ID}).scalar()
    print(f"Animals WITHOUT events in last 30 days: {no_recent}")


def predict_kpi_outcomes():
    """Print expected KPI outcomes after seeding for manual verification."""
    print("\n=== Expected KPI Outcomes (post-seed) ===")
    expectations = [
        # (kpi_code, is_good, expected_dq, expected_kpi, note)
        ("track_milk_production_events",   "Yes",     "Pass",   "Pass",   "10 milking events today >= min 5"),
        ("track_rollcall_events",          "Yes",     "Pass",   "Pass",   "595+ roll calls in 30d >= min 1"),
        ("track_vaccination_events",       "Yes",     "Pass",   "Pass",   "564+ vaccinations in 30d >= min 1"),
        ("track_calving_events",           "Yes",     "Pass",   "Pass",   "5 calving events added >= min 1"),
        ("track_insemination_events",      "Yes",     "Pass",   "Pass",   "7 Service events in 30d >= min 1"),
        ("track_pregnancy_check_events",   "Yes",     "Pass",   "Pass",   "4 Pregnancy check events added >= min 1"),
        ("track_weighing_events",          "Yes",     "Pass",   "Pass",   "10 Weight check events added >= min 1"),
        ("track_batch_operations",         "Yes",     "Pass",   "Pass",   "5 Batch Treatment events added >= min 1"),
        ("track_new_animal_events",        "Yes",     "Pass",   "Pass",   "10+ new animals in 30d >= min 1"),
        ("track_minimum_event_of_animal_in_period", "Yes", "Pass", "Pass", "avg events/animal >1"),
        ("track_abortion_events",          "No",      "Pass",   "Breach", "4+ abortions in 30d > threshold 0 = breach"),
        ("track_disease_events",           "No",      "Pass",   "Breach", "3 Disease test events > threshold 0 = breach"),
        ("track_treatment_events",         "No",      "Pass",   "Breach", "162+ treatments > threshold 0 = breach"),
        ("track_mortality_events",         "No",      "Pass",   "Breach", "4 Slaughter/Death events > threshold 0 = breach"),
        ("track_untagged_animals_count",   "No",      "Pass",   "Breach", "4 untagged animals > max 0 = breach"),
        ("track_animals_without_recent_events", "No", "Pass",  "Breach", "some animals without recent events = breach"),
        ("track_offtake_events",           "Neutral", "Pass",   "Neutral","3 Slaughter events = neutral KPI"),
        ("track_purchase_intake_events",   "Neutral", "Pass",   "Neutral","3 purchased animals = neutral KPI"),
        ("track_drying_off_events",        "Neutral", "Pass",   "Neutral","always 0 (no event type), neutral = 0 pts"),
        ("track_offline_sync_events",      "Neutral", "Pass",   "Neutral","always 0 (no event type), neutral = 0 pts"),
    ]
    print(f"{'KPI Code':<45} {'IsGood':<8} {'DQ':<8} {'KPI':<8}  Note")
    print("-" * 120)
    for kpi, ig, dq, kpi_r, note in expectations:
        print(f"{kpi:<45} {ig:<8} {dq:<8} {kpi_r:<8}  {note}")


if __name__ == "__main__":
    print(f"Seeding KPI test data for farm {FARM_ID}...")
    print(f"Timestamp base: {NOW.strftime('%Y-%m-%d %H:%M:%S')}")

    with get_session() as session:
        run(session)
        verify(session)

    predict_kpi_outcomes()
    print("\nDone! Now run evaluate_farm(186) or trigger a snapshot from the UI.")
