"""Excel writer for the executive analytics pack."""

from __future__ import annotations

from pathlib import Path

import pandas as pd


def _frame(rows: list[dict[str, object]] | list[object]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame([{"status": "no data"}])
    if isinstance(rows[0], dict):
        return pd.DataFrame(rows)
    return pd.DataFrame({"value": rows})


def write_excel_pack(bundle: dict[str, object], output_path: Path) -> Path:
    """Write the executive pack as a multi-sheet XLSX workbook."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    sections = bundle.get("sections", {}) if isinstance(bundle.get("sections"), dict) else {}
    summary = bundle.get("summary", {}) if isinstance(bundle.get("summary"), dict) else {}

    summary_rows = [{"metric": key, "value": value} for key, value in summary.items()]

    forecast_rows = []
    for row in sections.get("forecast_preview", []):
        row_copy = dict(row)
        values = list(row_copy.get("forecast_values", [])[:3])
        dates = list(row_copy.get("forecast_dates", [])[:3])
        row_copy["forecast_day_1"] = values[0] if len(values) > 0 else None
        row_copy["forecast_day_2"] = values[1] if len(values) > 1 else None
        row_copy["forecast_day_3"] = values[2] if len(values) > 2 else None
        row_copy["forecast_date_1"] = dates[0] if len(dates) > 0 else None
        row_copy["forecast_date_2"] = dates[1] if len(dates) > 1 else None
        row_copy["forecast_date_3"] = dates[2] if len(dates) > 2 else None
        forecast_rows.append(row_copy)

    butchery_rows = [
        {"metric": key, "value": value}
        for key, value in (sections.get("butchery_summary", {}).get("row_counts", {}) or {}).items()
    ]
    delivery_rows = []
    for key, value in (sections.get("alert_delivery", {}).items() if isinstance(sections.get("alert_delivery"), dict) else []):
        delivery_rows.append({"metric": key, "value": value})

    sheets: list[tuple[str, pd.DataFrame]] = [
        ("Summary", _frame(summary_rows)),
        ("Weekly KPI", _frame(sections.get("weekly_kpis", []))),
        ("Early Warnings", _frame(sections.get("early_warnings", []))),
        ("Mortality Risk", _frame(sections.get("mortality_top_risks", []))),
        ("Disease Risk", _frame(sections.get("disease_top_risks", []))),
        ("Advanced Anomalies", _frame(sections.get("advanced_anomalies", []))),
        ("Quality", _frame(sections.get("quality_snapshot", []))),
        ("Forecast", _frame(forecast_rows)),
        ("Butchery", _frame(butchery_rows)),
        ("Delivery", _frame(delivery_rows)),
    ]

    with pd.ExcelWriter(output_path, engine="xlsxwriter") as writer:
        workbook = writer.book
        header_fmt = workbook.add_format({
            "bold": True,
            "bg_color": "#111111",
            "font_color": "#ffffff",
            "border": 1,
        })
        cell_fmt = workbook.add_format({"text_wrap": True, "valign": "top", "border": 1})

        for sheet_name, frame in sheets:
            frame.to_excel(writer, sheet_name=sheet_name[:31], index=False)
            worksheet = writer.sheets[sheet_name[:31]]
            worksheet.freeze_panes(1, 0)
            for col_idx, column in enumerate(frame.columns):
                width = min(max(len(str(column)) + 4, 14), 42)
                series = frame[column].astype(str) if not frame.empty else pd.Series(dtype=str)
                if not series.empty:
                    width = min(max(width, series.str.len().quantile(0.9)), 48)
                worksheet.set_column(col_idx, col_idx, int(width), cell_fmt)
                worksheet.write(0, col_idx, column, header_fmt)

    return output_path
