"""Placeholder for profiling and quality check conventions."""

QUALITY_CHECK_FIELDS = {
    "missingness": ["null_count", "null_rate"],
    "uniqueness": ["distinct_count", "duplicate_count"],
    "freshness": ["min_created_at", "max_created_at"],
}