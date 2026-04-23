"""PDF writer for the executive analytics pack."""

from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


REPORT_TYPE = "pdf"


def _text(value: object, limit: int = 96) -> str:
	if value is None:
		return "-"
	text = str(value).replace("\n", " ").strip()
	if len(text) <= limit:
		return text
	return f"{text[:limit - 3]}..."


def _section_table(rows: list[list[object]], col_widths: list[int] | None = None) -> Table:
	table = Table(rows, colWidths=col_widths, repeatRows=1)
	table.setStyle(TableStyle([
		("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111111")),
		("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
		("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
		("FONTSIZE", (0, 0), (-1, -1), 8),
		("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d9d9d9")),
		("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f7f7")]),
		("VALIGN", (0, 0), (-1, -1), "TOP"),
		("LEFTPADDING", (0, 0), (-1, -1), 6),
		("RIGHTPADDING", (0, 0), (-1, -1), 6),
		("TOPPADDING", (0, 0), (-1, -1), 5),
		("BOTTOMPADDING", (0, 0), (-1, -1), 5),
	]))
	return table


def write_pdf_pack(bundle: dict[str, object], output_path: Path) -> Path:
	"""Render the executive pack as a compact multi-page PDF."""
	output_path.parent.mkdir(parents=True, exist_ok=True)

	doc = SimpleDocTemplate(
		str(output_path),
		pagesize=landscape(letter),
		rightMargin=24,
		leftMargin=24,
		topMargin=24,
		bottomMargin=24,
	)

	styles = getSampleStyleSheet()
	title_style = styles["Title"]
	heading_style = styles["Heading2"]
	body_style = styles["BodyText"]
	meta_style = ParagraphStyle(
		"ExecutiveMeta",
		parent=styles["BodyText"],
		fontSize=9,
		textColor=colors.HexColor("#666666"),
		leading=12,
	)

	summary = bundle.get("summary", {}) if isinstance(bundle.get("summary"), dict) else {}
	sections = bundle.get("sections", {}) if isinstance(bundle.get("sections"), dict) else {}

	story = [
		Paragraph("U-LITS Executive Analytics Pack", title_style),
		Spacer(1, 6),
		Paragraph(
			_text(
				f"Generated {bundle.get('generated_at', '-') } | "
				f"Window {bundle.get('days_back', '-') } days | "
				f"Anchor {summary.get('anchor_date', '-') } | "
				f"Status {summary.get('status_level', 'unknown') }"
			),
			meta_style,
		),
		Spacer(1, 12),
		Paragraph("Executive Summary", heading_style),
		Spacer(1, 6),
	]

	summary_rows = [["Metric", "Value"]]
	for key in [
		"status_level",
		"anchor_date",
		"farms_scored",
		"warnings_total",
		"warnings_high",
		"disease_high_risk_farms",
		"mortality_high_risk_farms",
		"advanced_anomaly_signals",
		"advanced_high_severity",
		"forecast_farms_modeled",
		"quality_level",
	]:
		summary_rows.append([key.replace("_", " ").title(), _text(summary.get(key))])
	story.append(_section_table(summary_rows, [200, 500]))
	story.extend([
		Spacer(1, 12),
		Paragraph("Narrative", heading_style),
		Spacer(1, 4),
		Paragraph(_text(summary.get("narrative_summary", "No narrative available."), 400), body_style),
		Spacer(1, 12),
		Paragraph("KPI Snapshot", heading_style),
		Spacer(1, 6),
	])

	kpi_rows = [["KPI", "Value", "Unit", "Trend"]]
	for item in sections.get("weekly_kpis", [])[:8]:
		kpi_rows.append([
			_text(item.get("label")),
			_text(item.get("value")),
			_text(item.get("unit")),
			_text(item.get("trend")),
		])
	story.append(_section_table(kpi_rows, [220, 110, 90, 90]))
	story.extend([Spacer(1, 12), Paragraph("Top Warnings", heading_style), Spacer(1, 6)])

	warning_rows = [["Farm", "Level", "Score", "Disease Risk", "Signals", "Action"]]
	for item in sections.get("early_warnings", [])[:8]:
		warning_rows.append([
			_text(item.get("farm_id")),
			_text(item.get("warning_level")),
			_text(item.get("warning_score")),
			_text(item.get("disease_risk_probability")),
			_text(item.get("anomaly_signal_count")),
			_text(item.get("recommended_action"), 70),
		])
	story.append(_section_table(warning_rows, [60, 70, 70, 90, 60, 390]))
	story.extend([PageBreak(), Paragraph("Risk and Anomaly Detail", heading_style), Spacer(1, 6)])

	mortality_rows = [["Farm", "Level", "Probability", "Inactivity", "Notes"]]
	for item in sections.get("mortality_top_risks", [])[:8]:
		mortality_rows.append([
			_text(item.get("farm_id")),
			_text(item.get("risk_level")),
			_text(item.get("risk_probability")),
			_text(item.get("inactivity_days")),
			_text(item.get("notes"), 76),
		])
	story.append(_section_table(mortality_rows, [60, 70, 90, 70, 490]))
	story.extend([Spacer(1, 12), Paragraph("Advanced Anomalies", heading_style), Spacer(1, 6)])

	anomaly_rows = [["Type", "Severity", "Entity", "Reason", "Action"]]
	for item in sections.get("advanced_anomalies", [])[:8]:
		anomaly_rows.append([
			_text(item.get("anomaly_type")),
			_text(item.get("severity")),
			_text(item.get("entity_id")),
			_text(item.get("reason"), 66),
			_text(item.get("recommended_action"), 66),
		])
	story.append(_section_table(anomaly_rows, [90, 70, 60, 260, 300]))
	story.extend([PageBreak(), Paragraph("Quality, Forecast, and Operations", heading_style), Spacer(1, 6)])

	quality_rows = [["Table", "Overall", "Level", "Recommendation"]]
	for item in sections.get("quality_snapshot", [])[:6]:
		quality_rows.append([
			_text(item.get("table_name")),
			_text(item.get("overall_score")),
			_text(item.get("quality_level")),
			_text(item.get("top_recommendation")),
		])
	story.append(_section_table(quality_rows, [120, 80, 80, 420]))
	story.extend([Spacer(1, 12), Paragraph("Forecast Preview", heading_style), Spacer(1, 6)])

	forecast_rows = [["Farm", "Confidence", "Last Known", "Next 3 Days"]]
	for item in sections.get("forecast_preview", [])[:6]:
		next_values = ", ".join(str(value) for value in item.get("forecast_values", [])[:3])
		forecast_rows.append([
			_text(item.get("farm_id")),
			_text(item.get("confidence")),
			_text(item.get("last_known_value")),
			_text(next_values, 120),
		])
	story.append(_section_table(forecast_rows, [80, 90, 100, 510]))
	story.extend([Spacer(1, 12), Paragraph("Butchery Summary", heading_style), Spacer(1, 6)])

	butchery_rows = [["Metric", "Value"]]
	for key, value in (sections.get("butchery_summary", {}).get("row_counts", {}) or {}).items():
		butchery_rows.append([_text(key.replace("_", " ").title()), _text(value)])
	story.append(_section_table(butchery_rows, [240, 460]))

	doc.build(story)
	return output_path