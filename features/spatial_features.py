"""Spatial feature engineering for enrolled farms.

Computes GPS-based proximity features that capture disease spread risk via
geographic nearness to other farms with active disease events.

Data sources
------------
- farms.latitude / farms.longitude  — farm GPS coordinates
- events (Disease test, Treatment, Batch Treatment) with disease_id → diseases.name
- farm_monitoring_profiles.is_active = TRUE  — enrollment gate

Main entry point
----------------
build_spatial_features(farm_id=None, days_back=90) -> pd.DataFrame
    Returns one row per farm with spatial risk features.

Graceful degradation
---------------------
If geopy is not installed, falls back to a Euclidean-degree approximation
(accurate enough for Uganda's ~900 km north-south span at ~±10% error).

Usage
-----
    python -m features.spatial_features
    python -m features.spatial_features --farm 186
"""

from __future__ import annotations

import logging
import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from config.db import get_session

logger = logging.getLogger(__name__)

# Uganda approximate bounding box
_UGANDA_LAT_CENTER = 1.0
_UGANDA_LON_CENTER = 32.0

# Radius thresholds for proximity counts (km)
_RADIUS_NEAR_KM = 25
_RADIUS_MID_KM  = 50
_RADIUS_FAR_KM  = 100

# High-priority diseases for spatial risk (Uganda cattle focus)
_HIGH_RISK_DISEASES = {
    "east coast fever", "ecf",
    "foot and mouth disease", "fmd",
    "contagious bovine pleuropneumonia", "cbpp",
    "blackquarter", "anthrax",
    "trypanosomosis", "trypanosomiasis",
    "babesiosis", "anaplasmosis",
}


# ============================================================================
# Data fetchers
# ============================================================================

def _fetch_enrolled_farm_gps() -> pd.DataFrame:
    """Return GPS coordinates for all enrolled (active) farms."""
    sql = text("""
        SELECT
            f.id AS farm_id,
            f.district_id,
            CAST(f.latitude  AS DECIMAL(10, 7)) AS latitude,
            CAST(f.longitude AS DECIMAL(10, 7)) AS longitude
        FROM farms f
        INNER JOIN farm_monitoring_profiles fmp
               ON fmp.farm_id = f.id
              AND fmp.is_active = TRUE
        WHERE f.latitude  IS NOT NULL
          AND f.longitude IS NOT NULL
          AND f.latitude  != 0
          AND f.longitude != 0
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql).mappings().all())
    if df.empty:
        return pd.DataFrame(columns=["farm_id", "district_id", "latitude", "longitude"])
    df["latitude"]  = pd.to_numeric(df["latitude"],  errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    return df.dropna(subset=["latitude", "longitude"])


def _fetch_all_farm_gps() -> pd.DataFrame:
    """Return GPS for ALL farms (enrolled + non-enrolled) for proximity context.

    Non-enrolled farms are sources of disease risk even if they don't train models.
    """
    sql = text("""
        SELECT
            f.id AS farm_id,
            f.district_id,
            CAST(f.latitude  AS DECIMAL(10, 7)) AS latitude,
            CAST(f.longitude AS DECIMAL(10, 7)) AS longitude
        FROM farms f
        WHERE f.latitude  IS NOT NULL
          AND f.longitude IS NOT NULL
          AND f.latitude  != 0
          AND f.longitude != 0
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql).mappings().all())
    if df.empty:
        return pd.DataFrame(columns=["farm_id", "district_id", "latitude", "longitude"])
    df["latitude"]  = pd.to_numeric(df["latitude"],  errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    return df.dropna(subset=["latitude", "longitude"])


def _fetch_recent_disease_events(days_back: int = 90) -> pd.DataFrame:
    """Return farms with confirmed disease events in the last N days.

    Joins events → diseases to capture disease names; enrollement NOT required
    (we want disease context from all farms in the area).
    """
    since = (date.today() - timedelta(days=days_back)).isoformat()
    sql = text("""
        SELECT
            e.farm_id,
            DATE(e.created_at)  AS event_date,
            d.name              AS disease_name,
            e.type              AS event_type
        FROM events e
        LEFT JOIN diseases d ON d.id = e.disease_id
        WHERE e.type IN ('Disease test', 'Treatment', 'Batch Treatment')
          AND e.created_at >= :since
          AND e.farm_id IS NOT NULL
          AND (e.disease_id IS NOT NULL OR e.disease_text IS NOT NULL)
        GROUP BY e.farm_id, DATE(e.created_at), d.name, e.type
        ORDER BY e.farm_id, event_date
    """)
    with get_session() as session:
        df = pd.DataFrame(session.execute(sql, {"since": since}).mappings().all())
    if df.empty:
        return pd.DataFrame(columns=["farm_id", "event_date", "disease_name", "event_type"])
    df["event_date"] = pd.to_datetime(df["event_date"], errors="coerce")
    df["disease_name"] = df["disease_name"].fillna("unknown").str.lower().str.strip()
    return df


# ============================================================================
# Distance calculation
# ============================================================================

def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km between two GPS points."""
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _euclidean_deg_approx_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Fast approximation: 1° lat ≈ 111 km, 1° lon ≈ 111*cos(lat) km."""
    dlat = (lat2 - lat1) * 111.0
    dlon = (lon2 - lon1) * 111.0 * math.cos(math.radians((lat1 + lat2) / 2))
    return math.sqrt(dlat ** 2 + dlon ** 2)


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute distance, using haversine if available else fast approximation."""
    try:
        return _haversine_km(lat1, lon1, lat2, lon2)
    except Exception:
        return _euclidean_deg_approx_km(lat1, lon1, lat2, lon2)


# ============================================================================
# Spatial feature builder
# ============================================================================

def _build_distance_matrix(enrolled: pd.DataFrame, all_farms: pd.DataFrame) -> pd.DataFrame:
    """Compute pairwise distances from each enrolled farm to all other farms.

    Returns long-form DataFrame: (focal_farm_id, other_farm_id, dist_km).
    """
    records = []
    enrolled_ids = set(enrolled["farm_id"].tolist())

    for _, focal in enrolled.iterrows():
        fid   = int(focal["farm_id"])
        flat  = float(focal["latitude"])
        flon  = float(focal["longitude"])

        for _, other in all_farms.iterrows():
            oid = int(other["farm_id"])
            if oid == fid:
                continue
            dist = _distance_km(flat, flon, float(other["latitude"]), float(other["longitude"]))
            records.append({
                "focal_farm_id": fid,
                "other_farm_id": oid,
                "dist_km":       round(dist, 2),
                "same_district": int(focal["district_id"] == other["district_id"]),
            })

    if not records:
        return pd.DataFrame(columns=["focal_farm_id", "other_farm_id", "dist_km", "same_district"])
    return pd.DataFrame(records)


def build_spatial_features(
    farm_id: int | None = None,
    days_back: int = 90,
) -> pd.DataFrame:
    """Build GPS-based spatial risk features for enrolled farms.

    Parameters
    ----------
    farm_id : int | None
        Restrict to one enrolled farm, or None for all.
    days_back : int
        Look-back window for disease event proximity signals.

    Returns
    -------
    pd.DataFrame — one row per enrolled farm with columns:

    farm_id, latitude, longitude, district_id,
    n_farms_25km, n_farms_50km, n_farms_100km,     — neighbour counts
    n_disease_farms_25km, n_disease_farms_50km,     — farms with recent disease
    n_high_risk_disease_farms_25km,                 — high-priority disease nearby
    dist_nearest_farm_km,                           — closest farm distance
    dist_nearest_disease_farm_km,                   — closest farm with disease
    same_district_disease_farms,                    — district-level disease count
    disease_pressure_score,                         — composite risk index [0–1]
    """
    logger.info("Fetching enrolled farm GPS (farm_id=%s, days_back=%d)", farm_id, days_back)
    enrolled = _fetch_enrolled_farm_gps()

    if farm_id is not None:
        enrolled = enrolled[enrolled["farm_id"] == farm_id]

    if enrolled.empty:
        logger.warning("No enrolled farms with GPS found")
        return pd.DataFrame()

    all_farms = _fetch_all_farm_gps()
    disease_events = _fetch_recent_disease_events(days_back=days_back)

    # Farms with any disease event
    disease_farm_ids = set(disease_events["farm_id"].unique())
    # Farms with HIGH-risk disease
    high_risk_ids = set(
        disease_events[
            disease_events["disease_name"].isin(_HIGH_RISK_DISEASES)
        ]["farm_id"].unique()
    )

    logger.info(
        "Farms with GPS: enrolled=%d, all=%d | disease farms (last %dd): %d (high-risk: %d)",
        len(enrolled), len(all_farms), days_back, len(disease_farm_ids), len(high_risk_ids)
    )

    dist_matrix = _build_distance_matrix(enrolled, all_farms)

    results = []
    for _, focal in enrolled.iterrows():
        fid = int(focal["farm_id"])

        # Neighbours within each radius
        if not dist_matrix.empty:
            focal_dists = dist_matrix[dist_matrix["focal_farm_id"] == fid].copy()
        else:
            focal_dists = pd.DataFrame(columns=["other_farm_id", "dist_km", "same_district"])

        def _count_nearby(radius_km: float) -> int:
            return int((focal_dists["dist_km"] <= radius_km).sum())

        def _count_disease_nearby(radius_km: float, ids: set) -> int:
            mask = (focal_dists["dist_km"] <= radius_km) & focal_dists["other_farm_id"].isin(ids)
            return int(mask.sum())

        n_25  = _count_nearby(_RADIUS_NEAR_KM)
        n_50  = _count_nearby(_RADIUS_MID_KM)
        n_100 = _count_nearby(_RADIUS_FAR_KM)

        nd_25  = _count_disease_nearby(_RADIUS_NEAR_KM, disease_farm_ids)
        nd_50  = _count_disease_nearby(_RADIUS_MID_KM,  disease_farm_ids)
        nhr_25 = _count_disease_nearby(_RADIUS_NEAR_KM, high_risk_ids)

        dist_nearest = float(focal_dists["dist_km"].min()) if not focal_dists.empty else 999.0

        disease_dists = focal_dists[focal_dists["other_farm_id"].isin(disease_farm_ids)]["dist_km"]
        dist_nearest_disease = float(disease_dists.min()) if not disease_dists.empty else 999.0

        same_district_disease = int(
            focal_dists[
                (focal_dists["same_district"] == 1) &
                focal_dists["other_farm_id"].isin(disease_farm_ids)
            ].shape[0]
        )

        # Composite disease pressure score [0–1]:
        # Weighted: 40% high-risk within 25km, 35% any disease within 25km, 25% district count
        hr_score   = min(nhr_25  / 5.0, 1.0) * 0.40
        near_score = min(nd_25   / 3.0, 1.0) * 0.35
        dist_score = min(same_district_disease / 10.0, 1.0) * 0.25
        pressure   = round(hr_score + near_score + dist_score, 4)

        results.append({
            "farm_id":                       fid,
            "latitude":                      float(focal["latitude"]),
            "longitude":                     float(focal["longitude"]),
            "district_id":                   int(focal["district_id"]) if focal["district_id"] else None,
            "n_farms_25km":                  n_25,
            "n_farms_50km":                  n_50,
            "n_farms_100km":                 n_100,
            "n_disease_farms_25km":          nd_25,
            "n_disease_farms_50km":          nd_50,
            "n_high_risk_disease_farms_25km": nhr_25,
            "dist_nearest_farm_km":          round(dist_nearest, 2),
            "dist_nearest_disease_farm_km":  round(dist_nearest_disease, 2),
            "same_district_disease_farms":   same_district_disease,
            "disease_pressure_score":        pressure,
        })

    df = pd.DataFrame(results)
    logger.info(
        "Spatial features built: %d farms, avg pressure=%.3f, max pressure=%.3f",
        len(df),
        df["disease_pressure_score"].mean() if not df.empty else 0,
        df["disease_pressure_score"].max()  if not df.empty else 0,
    )
    return df


def get_spatial_feature_cols() -> list[str]:
    """Return column names used as model inputs (excludes identity/coordinate cols)."""
    return [
        "n_farms_25km",
        "n_farms_50km",
        "n_farms_100km",
        "n_disease_farms_25km",
        "n_disease_farms_50km",
        "n_high_risk_disease_farms_25km",
        "dist_nearest_farm_km",
        "dist_nearest_disease_farm_km",
        "same_district_disease_farms",
        "disease_pressure_score",
    ]


# ============================================================================
# CLI smoke test
# ============================================================================

if __name__ == "__main__":
    import argparse
    import sys
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stdout,
        format="%(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Spatial feature engineering")
    parser.add_argument("--farm", type=int, default=None, help="Restrict to one farm")
    parser.add_argument("--days", type=int, default=90, help="Look-back window in days")
    args = parser.parse_args()

    print(f"\n=== Spatial Features (farm={args.farm}, days={args.days}) ===")
    df = build_spatial_features(farm_id=args.farm, days_back=args.days)
    if df.empty:
        print("No spatial features generated.")
    else:
        print(f"Shape: {df.shape}")
        print(df[[
            "farm_id", "n_farms_25km", "n_disease_farms_25km",
            "dist_nearest_disease_farm_km", "disease_pressure_score"
        ]].to_string(index=False))
