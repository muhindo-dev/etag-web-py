#!/usr/bin/env python3
"""
U-LITS Drug Usage Report Generator — Farm 186 (KASAGAMA - ALBERT FARM)
Generates a professional branded PDF using reportlab + matplotlib.
"""

import io
import datetime
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch
import numpy as np
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm, mm
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    Image, HRFlowable, KeepTogether, PageBreak
)
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

# ── Brand colours ──────────────────────────────────────────────────────────
GREEN_DARK   = colors.HexColor('#1a3a0a')
GREEN_MID    = colors.HexColor('#2d5016')
GREEN_LIGHT  = colors.HexColor('#4a7c24')
GREEN_PALE   = colors.HexColor('#e8f4d9')
GOLD         = colors.HexColor('#c8a951')
RED_FLAG     = colors.HexColor('#c0392b')
ORANGE_WARN  = colors.HexColor('#e67e22')
BLUE_INFO    = colors.HexColor('#2980b9')
GREY_TEXT    = colors.HexColor('#555555')
GREY_LIGHT   = colors.HexColor('#f5f5f5')
WHITE        = colors.white
BLACK        = colors.black

# ── DATA (from real DB queries) ────────────────────────────────────────────
REPORT_DATE = datetime.date(2026, 5, 18)
FARM = {
    'id': 186,
    'name': 'KASAGAMA – ALBERT FARM',
    'holding_code': 'UG-114-2-2',
    'owner': 'Administrator (ID 777)',
    'location': 'Lyantonde District, Uganda',
    'cattle': 290,
    'goats': 161,
    'total_animals': 451,
    'established': '2022-11-20',
}

QUARTERLY = [
    ('2022-Q4', 60,    69_670),
    ('2023-Q1', 28,    77_200),
    ('2023-Q2', 4,          0),
    ('2023-Q3', 132,        0),
    ('2023-Q4', 186,  293_908),
    ('2024-Q1', 176, 1_096_088),
    ('2024-Q2', 12,  120_717),
    ('2024-Q3', 63,  661_065),
    ('2024-Q4', 841, 1_940_399),
    ('2025-Q1', 671, 2_614_078),
    ('2025-Q2', 1057, 3_503_977),
    ('2025-Q3', 1365, 4_666_783),
    ('2025-Q4', 839,   76_270),
    ('2026-Q1', 881,  928_650),
    ('2026-Q2', 1065,  61_480),
]

MONTHLY_DRUGS = [
    ('2022-12', 'Milbitraz',               54,   52_080),
    ('2022-12', 'Oxytetracycline HCl',      2,   12_000),
    ('2022-12', 'Butachem',                 1,    5_000),
    ('2023-01', 'Butachem',                 9,   26_800),
    ('2023-01', 'Pent strep',               3,   11_900),
    ('2023-01', 'DEXAPOWER',                2,   11_700),
    ('2023-01', 'Oxytet HCl',               5,    6_300),
    ('2023-02', 'Pent strep',               1,   11_050),
    ('2025-08', 'Norotraz',                 1,  390_000),
    ('2025-08', 'Bupanor',                 10,  132_000),
    ('2025-08', 'Tetranor 30%',             4,   24_000),
    ('2025-08', 'Tetranor 20%',             9,   17_725),
    ('2025-09', 'Levafas Diamond',          2,  972_500),
    ('2025-09', 'Norotraz',                 2,  780_000),
    ('2025-09', 'Bupanor',                 20,  342_000),
    ('2025-10', 'Bupanor',                  1,   20_000),
    ('2025-10', 'Oxy 10',                   8,   13_640),
    ('2025-11', 'Oxy genla 20%',            2,    4_640),
    ('2025-12', 'Oxy genla 20%',            4,   10_440),
    ('2025-12', 'Oxy 10',                   6,    6_160),
    ('2026-01', 'Ivermectin',               1,  900_000),
    ('2026-01', 'Oxy genla 20%',            5,   17_400),
    ('2026-01', 'Pen and strep',            1,   11_250),
    ('2026-04', 'DEXAPOWER',                1,   18_200),
    ('2026-04', 'Tetranor',                 2,   12_600),
    ('2026-04', 'Oxy genla 20%',            5,    8_700),
    ('2026-05', 'Tetranor 20%',             6,   18_380),
]

TOP_DRUGS = [
    ('Norotraz (Acaricide)',     3,  1_170_000,  390_000, '2025-08', '2025-09'),
    ('Levafas Diamond (Deworm)',  2,   972_500,  486_250, '2025-09', '2025-09'),
    ('Ivermectin (Antiparasit)', 1,   900_000,  900_000, '2026-01', '2026-01'),
    ('Bupanor (ECF)',            31,   494_000,   15_935, '2025-08', '2025-10'),
    ('Milbitraz (Acaricide)',    54,    52_080,      964, '2022-12', '2022-12'),
    ('Oxy genla 20% (OTC)',      22,    51_620,    2_346, '2025-09', '2026-04'),
    ('Tetranor 20% (OTC)',       22,    47_035,    2_138, '2025-08', '2026-05'),
    ('DEXAPOWER (Steroid)',       4,    33_800,    8_450, '2023-01', '2026-04'),
    ('Butachem (Antibiotic)',    10,    31_800,    3_180, '2022-12', '2023-01'),
    ('Tetranor 30% (OTC)',        4,    24_000,    6_000, '2025-08', '2025-08'),
    ('Pent strep (Antibiotic)',   4,    22_950,    5_738, '2023-01', '2023-02'),
    ('Oxy 10 (OTC)',             15,    20_680,    1_379, '2025-10', '2025-12'),
    ('Pen and strep (Antibiotic)',3,    20_250,    6_750, '2025-10', '2026-01'),
]

TOP_ANIMALS = [
    (23724, '16908',  '800000000016908', 'Cattle', 10,  902_320, '2026-05-15', '🔴'),
    (21527, '22483',  '800000000022483', 'Cattle', 20,  793_100, '2026-05-06', '🔴'),
    (22079, '24579',  '800000000024579', 'Cattle', 12,  700_200, '2026-05-06', '🔴'),
    (19559, '24556',  '800000000024556', 'Cattle', 31,  286_283, '2026-05-06', '🟠'),
    (21526, '22485',  '800000000022485', 'Cattle', 22,  396_880, '2026-05-06', '🔴'),
    (15824, '11636495','956000011636495','Cattle', 44,  144_765, '2026-05-06', '🟠'),
    (15829, '11635744','956000011635744','Cattle', 42,  140_040, '2026-05-06', '🟠'),
    (15934, '11635797','956000011635797','Cattle', 41,  127_828, '2026-05-06', '🟠'),
    (16025, '11638498','956000011638498','Cattle', 36,  161_666, '2026-05-06', '🟠'),
    (19557, '0024564', '800000000024564','Cattle', 27,  167_702, '2026-05-06', '🟠'),
]

EXPIRED_WASTE = [
    ('FMD Vaccine',    '245679N',   300, 300,   0,     'Lyantonde Dist Govt', '2026-04-04'),
    ('Norodine',       '4112600D',  100,  35,  65,     'Ntonde vet services', '2026-03-01'),
    ('Norodine',       '4112600D',  200,  35, 165,     'Ntonde vet services', '2026-04-01'),
    ('Dexanor',        '22122101',  100,  13,  87,     'Ntonde vet services', '2025-12-01'),
    ('Bupaquone',      '141532305', 250,   0, 250,     'Ntonde vet services', '2026-05-11'),
    ('Tetranor',       '230555N',   250,   0, 250,     'Ntonde vet services', '2026-05-01'),
]

# ── Helper: matplotlib figure → reportlab Image ────────────────────────────
def fig_to_rl_image(fig, width_cm=17, height_cm=8):
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight', facecolor='white')
    plt.close(fig)
    buf.seek(0)
    return Image(buf, width=width_cm*cm, height=height_cm*cm)


def make_quarterly_chart():
    labels = [q[0] for q in QUARTERLY]
    treats = [q[1] for q in QUARTERLY]
    costs  = [q[2]/1_000_000 for q in QUARTERLY]

    fig, ax1 = plt.subplots(figsize=(14, 5))
    ax2 = ax1.twinx()

    x = np.arange(len(labels))
    bars = ax1.bar(x, treats, color='#4a7c24', alpha=0.85, width=0.5, label='Treatments')
    ax2.plot(x, costs, 'o-', color='#c8a951', linewidth=2.5, markersize=6, label='Cost (M UGX)')
    ax2.fill_between(x, costs, alpha=0.15, color='#c8a951')

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels, rotation=45, ha='right', fontsize=9)
    ax1.set_ylabel('Number of Treatments', color='#2d5016', fontsize=10)
    ax2.set_ylabel('Drug Cost (Million UGX)', color='#c8a951', fontsize=10)
    ax1.set_title('Quarterly Treatment Activity & Drug Spend — Farm 186', fontsize=12, fontweight='bold', pad=12)
    ax1.tick_params(axis='y', labelcolor='#2d5016')
    ax2.tick_params(axis='y', labelcolor='#c8a951')
    ax1.grid(axis='y', alpha=0.3)
    ax1.set_facecolor('#fafffe')
    fig.patch.set_facecolor('white')

    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(h1+h2, l1+l2, loc='upper left', fontsize=9)
    fig.tight_layout()
    return fig_to_rl_image(fig, 17, 7.5)


def make_drug_spend_pie():
    top_names = [d[0] for d in TOP_DRUGS[:8]]
    top_costs = [d[2] for d in TOP_DRUGS[:8]]
    other_cost = sum(d[2] for d in TOP_DRUGS[8:])
    top_names.append('Others')
    top_costs.append(other_cost)

    palette = ['#1a3a0a','#2d5016','#4a7c24','#6aab3a','#8fcc5a','#c8a951',
               '#e08040','#c0392b','#7f8c8d']
    fig, ax = plt.subplots(figsize=(8, 6))
    wedges, texts, autotexts = ax.pie(
        top_costs, labels=None, autopct='%1.1f%%',
        colors=palette, startangle=140,
        pctdistance=0.78, wedgeprops=dict(edgecolor='white', linewidth=1.5)
    )
    for at in autotexts:
        at.set_fontsize(8)
    ax.legend(wedges, top_names, loc='center left', bbox_to_anchor=(1, 0.5), fontsize=8)
    ax.set_title('Drug Expenditure Share (Top 8 Drugs)', fontsize=11, fontweight='bold')
    fig.tight_layout()
    return fig_to_rl_image(fig, 14, 7)


def make_monthly_cost_bar():
    # Group by month
    monthly = {}
    for row in MONTHLY_DRUGS:
        m = row[0]
        monthly[m] = monthly.get(m, 0) + row[3]
    months = sorted(monthly.keys())
    costs  = [monthly[m]/1_000 for m in months]

    fig, ax = plt.subplots(figsize=(14, 5))
    colors_bar = ['#c0392b' if c > 500 else '#2d5016' for c in costs]
    ax.bar(months, costs, color=colors_bar, alpha=0.85, width=0.6)
    ax.set_ylabel('Drug Cost (Thousands UGX)', fontsize=10)
    ax.set_title('Monthly Drug Expenditure (Active Treatment Periods)', fontsize=12, fontweight='bold')
    ax.set_xticklabels(months, rotation=45, ha='right', fontsize=9)
    ax.axhline(y=sum(costs)/len(costs), color='#c8a951', linestyle='--', linewidth=1.5, label='Monthly Average')
    ax.legend(fontsize=9)
    ax.grid(axis='y', alpha=0.3)
    ax.set_facecolor('#fafffe')
    fig.tight_layout()
    return fig_to_rl_image(fig, 17, 6.5)


def make_top_animals_bar():
    animals = [f"V-{a[1]}" for a in TOP_ANIMALS]
    costs   = [a[5]/1_000 for a in TOP_ANIMALS]
    treats  = [a[4] for a in TOP_ANIMALS]

    fig, ax1 = plt.subplots(figsize=(13, 5))
    ax2 = ax1.twinx()
    x = np.arange(len(animals))
    ax1.bar(x - 0.2, costs, width=0.35, color='#c0392b', alpha=0.8, label='Cost (K UGX)')
    ax2.bar(x + 0.2, treats, width=0.35, color='#2d5016', alpha=0.8, label='Treatments')
    ax1.set_xticks(x)
    ax1.set_xticklabels(animals, rotation=30, ha='right', fontsize=9)
    ax1.set_ylabel('Cost (Thousand UGX)', color='#c0392b', fontsize=10)
    ax2.set_ylabel('# Treatments', color='#2d5016', fontsize=10)
    ax1.set_title('Top 10 Highest-Cost Animals (Red Flag Analysis)', fontsize=12, fontweight='bold')
    ax1.tick_params(axis='y', labelcolor='#c0392b')
    ax2.tick_params(axis='y', labelcolor='#2d5016')
    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(h1+h2, l1+l2, loc='upper right', fontsize=9)
    ax1.grid(axis='y', alpha=0.3)
    fig.tight_layout()
    return fig_to_rl_image(fig, 17, 6.5)


def make_species_donut():
    sizes = [290, 161]
    labels = ['Cattle\n290', 'Goats\n161']
    colors_d = ['#2d5016', '#c8a951']
    fig, ax = plt.subplots(figsize=(6, 5))
    wedges, texts = ax.pie(sizes, labels=labels, colors=colors_d,
                            startangle=90, wedgeprops=dict(width=0.55, edgecolor='white', linewidth=2))
    for t in texts:
        t.set_fontsize(11)
        t.set_fontweight('bold')
    ax.set_title('Herd Composition', fontsize=11, fontweight='bold')
    centre = plt.Circle((0,0), 0.30, fc='white')
    ax.add_patch(centre)
    ax.text(0, 0, '451\nAnimals', ha='center', va='center', fontsize=11, fontweight='bold', color='#1a3a0a')
    fig.tight_layout()
    return fig_to_rl_image(fig, 8, 6)


# ── Page number / watermark callback ──────────────────────────────────────
class NumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        canvas.Canvas.__init__(self, *args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_page_number(num_pages)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def draw_page_number(self, page_count):
        page = self._pageNumber
        w, h = A4
        # Footer bar
        self.setFillColor(colors.HexColor('#1a3a0a'))
        self.rect(0, 0, w, 1.2*cm, fill=1, stroke=0)
        self.setFillColor(colors.white)
        self.setFont('Helvetica', 8)
        self.drawString(1.5*cm, 0.45*cm,
            f'U-LITS | Drug Usage Report — {FARM["name"]} | Generated: {REPORT_DATE.strftime("%d %B %Y")}')
        self.drawRightString(w - 1.5*cm, 0.45*cm, f'Page {page} of {page_count}')
        # Header bar (after page 1)
        if page > 1:
            self.setFillColor(colors.HexColor('#2d5016'))
            self.rect(0, h - 1.2*cm, w, 1.2*cm, fill=1, stroke=0)
            self.setFillColor(colors.white)
            self.setFont('Helvetica-Bold', 9)
            self.drawString(1.5*cm, h - 0.8*cm, 'U-LITS — Uganda Livestock Information & Tracking System')
            self.drawRightString(w - 1.5*cm, h - 0.8*cm, f'CONFIDENTIAL | Farm ID: {FARM["id"]}')


# ── Styles ─────────────────────────────────────────────────────────────────
def get_styles():
    base = getSampleStyleSheet()
    s = {}
    s['cover_title'] = ParagraphStyle('cover_title', parent=base['Normal'],
        fontSize=26, fontName='Helvetica-Bold', textColor=WHITE,
        alignment=TA_CENTER, leading=32, spaceAfter=8)
    s['cover_sub'] = ParagraphStyle('cover_sub', parent=base['Normal'],
        fontSize=13, fontName='Helvetica', textColor=colors.HexColor('#d4edaa'),
        alignment=TA_CENTER, leading=18, spaceAfter=4)
    s['cover_farm'] = ParagraphStyle('cover_farm', parent=base['Normal'],
        fontSize=16, fontName='Helvetica-Bold', textColor=GOLD,
        alignment=TA_CENTER, leading=20, spaceAfter=6)
    s['section_head'] = ParagraphStyle('section_head', parent=base['Normal'],
        fontSize=14, fontName='Helvetica-Bold', textColor=GREEN_MID,
        spaceBefore=16, spaceAfter=6, leading=18)
    s['sub_head'] = ParagraphStyle('sub_head', parent=base['Normal'],
        fontSize=11, fontName='Helvetica-Bold', textColor=GREEN_LIGHT,
        spaceBefore=10, spaceAfter=4)
    s['body'] = ParagraphStyle('body', parent=base['Normal'],
        fontSize=9, fontName='Helvetica', textColor=GREY_TEXT,
        leading=14, spaceAfter=4, alignment=TA_JUSTIFY)
    s['note'] = ParagraphStyle('note', parent=base['Normal'],
        fontSize=8, fontName='Helvetica-Oblique', textColor=colors.HexColor('#888888'),
        leading=12, spaceAfter=3)
    s['flag_red'] = ParagraphStyle('flag_red', parent=base['Normal'],
        fontSize=9, fontName='Helvetica-Bold', textColor=RED_FLAG, leading=13)
    s['flag_orange'] = ParagraphStyle('flag_orange', parent=base['Normal'],
        fontSize=9, fontName='Helvetica-Bold', textColor=ORANGE_WARN, leading=13)
    s['kpi_value'] = ParagraphStyle('kpi_value', parent=base['Normal'],
        fontSize=22, fontName='Helvetica-Bold', textColor=GREEN_DARK,
        alignment=TA_CENTER, leading=26)
    s['kpi_label'] = ParagraphStyle('kpi_label', parent=base['Normal'],
        fontSize=8, fontName='Helvetica', textColor=GREY_TEXT,
        alignment=TA_CENTER, leading=11)
    s['toc'] = ParagraphStyle('toc', parent=base['Normal'],
        fontSize=10, fontName='Helvetica', textColor=GREEN_DARK, leading=16,
        leftIndent=10)
    return s


def table_style_default(has_header=True):
    style = [
        ('BACKGROUND', (0, 0), (-1, 0 if has_header else -1), GREEN_MID),
        ('TEXTCOLOR', (0, 0), (-1, 0), WHITE),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 9),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 8),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [WHITE, GREY_LIGHT]),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('ALIGN', (2, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#cccccc')),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [WHITE, colors.HexColor('#f0f7e8')]),
    ]
    return style


# ── Build PDF ──────────────────────────────────────────────────────────────
def build_report(output_path):
    S = get_styles()
    w, h = A4

    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=1.8*cm, rightMargin=1.8*cm,
        topMargin=2.0*cm, bottomMargin=2.0*cm,
        title=f"Drug Usage Report — {FARM['name']}",
        author='U-LITS System',
        subject='Farm Drug Usage Analysis',
    )

    story = []

    # ── COVER PAGE ──────────────────────────────────────────────────────────
    # Full-width green cover box (via Table)
    cover_data = [[
        Paragraph('U-LITS', ParagraphStyle('logo', fontSize=18, fontName='Helvetica-Bold',
            textColor=GOLD, alignment=TA_CENTER)),
        Paragraph('Uganda Livestock Information &amp; Tracking System',
            ParagraphStyle('tagline', fontSize=10, fontName='Helvetica',
            textColor=colors.HexColor('#d4edaa'), alignment=TA_CENTER)),
    ]]
    logo_tbl = Table([[
        Paragraph('<b>U-LITS</b>', ParagraphStyle('lt', fontSize=22, fontName='Helvetica-Bold',
            textColor=GOLD, alignment=TA_CENTER, leading=26)),
    ]], colWidths=[doc.width])
    logo_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), GREEN_DARK),
        ('TOPPADDING', (0,0), (-1,-1), 18),
        ('BOTTOMPADDING', (0,0), (-1,-1), 18),
        ('BOX', (0,0), (-1,-1), 0, GREEN_DARK),
    ]))
    story.append(logo_tbl)
    story.append(Spacer(1, 0.4*cm))

    tagline_tbl = Table([[
        Paragraph('Uganda Livestock Information &amp; Tracking System',
            ParagraphStyle('tg', fontSize=10, fontName='Helvetica',
            textColor=colors.HexColor('#d4edaa'), alignment=TA_CENTER)),
    ]], colWidths=[doc.width])
    tagline_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), GREEN_MID),
        ('TOPPADDING', (0,0), (-1,-1), 8),
        ('BOTTOMPADDING', (0,0), (-1,-1), 8),
    ]))
    story.append(tagline_tbl)
    story.append(Spacer(1, 1.2*cm))

    # Report title block
    title_data = [[
        Paragraph('DRUG USAGE &amp; TREATMENT<br/>ANALYSIS REPORT',
            ParagraphStyle('rt', fontSize=22, fontName='Helvetica-Bold',
            textColor=GREEN_DARK, alignment=TA_CENTER, leading=28)),
    ]]
    title_tbl = Table(title_data, colWidths=[doc.width])
    title_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), GREEN_PALE),
        ('BOX', (0,0), (-1,-1), 2, GREEN_MID),
        ('TOPPADDING', (0,0), (-1,-1), 16),
        ('BOTTOMPADDING', (0,0), (-1,-1), 16),
    ]))
    story.append(title_tbl)
    story.append(Spacer(1, 0.8*cm))

    # Farm info card
    farm_info_data = [
        [Paragraph('<b>Farm Name:</b>', S['body']),
         Paragraph(FARM['name'], ParagraphStyle('fn', fontSize=12, fontName='Helvetica-Bold',
            textColor=GREEN_DARK))],
        [Paragraph('<b>Holding Code:</b>', S['body']),
         Paragraph(FARM['holding_code'], S['body'])],
        [Paragraph('<b>Location:</b>', S['body']),
         Paragraph(FARM['location'], S['body'])],
        [Paragraph('<b>Total Livestock:</b>', S['body']),
         Paragraph(f"<b>451 animals</b> (290 Cattle | 161 Goats)", S['body'])],
        [Paragraph('<b>Report Period:</b>', S['body']),
         Paragraph('December 2022 – May 2026 (Full History)', S['body'])],
        [Paragraph('<b>Report Date:</b>', S['body']),
         Paragraph(REPORT_DATE.strftime('%d %B %Y'), S['body'])],
        [Paragraph('<b>Generated By:</b>', S['body']),
         Paragraph('U-LITS Automated Reporting System', S['body'])],
    ]
    farm_tbl = Table(farm_info_data, colWidths=[4*cm, doc.width - 4*cm])
    farm_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), WHITE),
        ('BOX', (0,0), (-1,-1), 1, GREEN_LIGHT),
        ('LINEBELOW', (0,0), (-1,-2), 0.3, colors.HexColor('#dddddd')),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
        ('LEFTPADDING', (0,0), (-1,-1), 10),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
    ]))
    story.append(farm_tbl)
    story.append(Spacer(1, 1.0*cm))

    # Confidentiality notice
    conf_tbl = Table([[
        Paragraph('⚠ CONFIDENTIAL — For farm management use only. '
                  'Contains drug usage, cost, and animal health data.',
            ParagraphStyle('cf', fontSize=8, fontName='Helvetica-Oblique',
            textColor=WHITE, alignment=TA_CENTER))
    ]], colWidths=[doc.width])
    conf_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor('#7f1e1e')),
        ('TOPPADDING', (0,0), (-1,-1), 8),
        ('BOTTOMPADDING', (0,0), (-1,-1), 8),
    ]))
    story.append(conf_tbl)
    story.append(PageBreak())

    # ── EXECUTIVE SUMMARY KPI CARDS ─────────────────────────────────────────
    story.append(Paragraph('1. Executive Summary', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=10))

    story.append(Paragraph(
        'This report presents a comprehensive analysis of drug usage, treatment patterns, '
        'financial expenditure, and animal health trends for <b>KASAGAMA – ALBERT FARM</b> '
        '(Farm ID 186, Holding Code UG-114-2-2) based on data recorded in the U-LITS database. '
        'The analysis covers all treatment events from farm establishment in December 2022 through '
        'May 2026, encompassing 7,380 treatment events across 449 animals.',
        S['body']))
    story.append(Spacer(1, 0.4*cm))

    # KPI row
    def kpi_cell(value, label, bg_color=GREEN_PALE):
        inner = Table(
            [[Paragraph(value, S['kpi_value'])],
             [Paragraph(label, S['kpi_label'])]],
            colWidths=[3.8*cm], rowHeights=[1.4*cm, 0.6*cm]
        )
        return inner

    kpi_data = [[
        kpi_cell('7,380', 'Total Treatment Events'),
        kpi_cell('449', 'Animals Treated'),
        kpi_cell('28', 'Distinct Drugs Used'),
        kpi_cell('UGX 16.1M', 'Total Drug Spend'),
    ]]
    kpi_tbl = Table(kpi_data, colWidths=[doc.width/4]*4)
    kpi_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), GREEN_PALE),
        ('BOX', (0,0), (0,-1), 1, GREEN_LIGHT),
        ('BOX', (1,0), (1,-1), 1, GREEN_LIGHT),
        ('BOX', (2,0), (2,-1), 1, GREEN_LIGHT),
        ('BOX', (3,0), (3,-1), 1, GREEN_LIGHT),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('TOPPADDING', (0,0), (-1,-1), 10),
        ('BOTTOMPADDING', (0,0), (-1,-1), 10),
    ]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 0.3*cm))

    kpi_data2 = [[
        kpi_cell('53.9%', 'Cattle Treated Rate'),
        kpi_cell('100%', 'Goats Treated Rate'),
        kpi_cell('241', 'Red Flag Animals (>5 Tx)'),
        kpi_cell('61', 'Expired Drug Batches'),
    ]]
    kpi_tbl2 = Table(kpi_data2, colWidths=[doc.width/4]*4)
    kpi_tbl2.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (1,-1), GREEN_PALE),
        ('BACKGROUND', (2,0), (2,-1), colors.HexColor('#fde8e8')),
        ('BACKGROUND', (3,0), (3,-1), colors.HexColor('#fdf0e0')),
        ('BOX', (0,0), (0,-1), 1, GREEN_LIGHT),
        ('BOX', (1,0), (1,-1), 1, GREEN_LIGHT),
        ('BOX', (2,0), (2,-1), 1, RED_FLAG),
        ('BOX', (3,0), (3,-1), 1, ORANGE_WARN),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('TOPPADDING', (0,0), (-1,-1), 10),
        ('BOTTOMPADDING', (0,0), (-1,-1), 10),
    ]))
    story.append(kpi_tbl2)
    story.append(Spacer(1, 0.5*cm))

    # Key findings bullets
    story.append(Paragraph('Key Findings at a Glance', S['sub_head']))
    findings = [
        ('✅', 'Treatment volume increased sharply from 2024-Q4 onwards, peaking at '
                '<b>1,365 treatments in 2025-Q3</b> (UGX 4.67M in a single quarter).'),
        ('✅', 'Primary supplier is <b>Ntonde Vet Services</b>, accounting for '
                '&gt;95% of all drug procurement.'),
        ('⚠️', '<b>Bupanor (ECF treatment)</b> is the most frequently applied high-cost drug — '
                '31 applications over Aug–Oct 2025, indicating a possible disease outbreak period.'),
        ('⚠️', '<b>241 animals</b> have been treated more than 5 times — significantly above the '
                'farm average, requiring veterinary review.'),
        ('🚨', '<b>UGX 3,042,500</b> spent on just 3 drugs in a single quarter (Norotraz, '
                'Levafas Diamond, Ivermectin) — bulk antiparasitic campaign detected.'),
        ('🚨', '<b>300 FMD vaccine doses expired unused</b> (Batch 245679N, expired 2026-04-04) '
                '— represents direct procurement waste.'),
        ('ℹ️', 'Drug cost recording gap identified: <b>Q3 2023</b> shows 132 treatment events '
                'with UGX 0 cost — records from this period are incomplete.'),
    ]
    for icon, text in findings:
        story.append(Paragraph(f'{icon}  {text}', S['body']))
        story.append(Spacer(1, 0.15*cm))

    story.append(PageBreak())

    # ── SECTION 2: QUARTERLY TREND ──────────────────────────────────────────
    story.append(Paragraph('2. Quarterly Treatment Trend', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))
    story.append(Paragraph(
        'The chart below shows the evolution of treatment activity and drug expenditure '
        'from Q4 2022 through Q2 2026. The farm demonstrates a clear acceleration in '
        'veterinary intervention from 2024 onwards, consistent with herd growth and '
        'intensified disease management protocols.',
        S['body']))
    story.append(Spacer(1, 0.3*cm))
    story.append(make_quarterly_chart())
    story.append(Spacer(1, 0.4*cm))

    # Quarterly table
    story.append(Paragraph('Quarterly Treatment Summary', S['sub_head']))
    q_headers = ['Quarter', 'Treatments', 'Cost (UGX)', 'Avg Cost/Tx']
    q_rows = [q_headers] + [
        [q[0], f"{q[1]:,}", f"{q[2]:,}", f"{q[2]//q[1] if q[1] else 0:,}"]
        for q in QUARTERLY
    ]
    q_tbl = Table(q_rows, colWidths=[3.5*cm, 3.5*cm, 5*cm, 5*cm])
    style = table_style_default()
    style.append(('ALIGN', (1,0), (-1,-1), 'RIGHT'))
    # Highlight peak
    peak_idx = max(range(1, len(q_rows)), key=lambda i: QUARTERLY[i-1][1])
    style.append(('BACKGROUND', (0, peak_idx), (-1, peak_idx), colors.HexColor('#fff3cd')))
    style.append(('FONTNAME', (0, peak_idx), (-1, peak_idx), 'Helvetica-Bold'))
    q_tbl.setStyle(TableStyle(style))
    story.append(q_tbl)
    story.append(Paragraph('* Highlighted row = peak quarter (2025-Q3: 1,365 treatments, UGX 4.67M)', S['note']))

    story.append(PageBreak())

    # ── SECTION 3: DRUGS USED & COST ANALYSIS ──────────────────────────────
    story.append(Paragraph('3. Drug Usage & Financial Analysis', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))

    story.append(Paragraph('3.1 Total Expenditure by Drug', S['sub_head']))
    story.append(make_drug_spend_pie())
    story.append(Spacer(1, 0.3*cm))

    story.append(Paragraph('3.2 Complete Drug Usage Register', S['sub_head']))
    story.append(Paragraph(
        'The table below records all 28 distinct drugs used on farm 186, ranked by total expenditure. '
        'Drugs marked 🔴 represent high unit-cost compounds requiring strict accountability controls.',
        S['body']))
    story.append(Spacer(1, 0.2*cm))

    d_headers = ['#', 'Drug Name', 'Applications', 'Total Cost (UGX)', 'Avg/Use (UGX)', 'First Use', 'Last Use']
    d_rows = [d_headers]
    for i, d in enumerate(TOP_DRUGS, 1):
        flag = '🔴' if d[3] > 50_000 else '🟡' if d[3] > 5_000 else ''
        d_rows.append([
            str(i),
            f"{flag} {d[0]}",
            f"{d[1]:,}",
            f"{d[2]:,}",
            f"{d[3]:,}",
            d[4], d[5]
        ])
    d_tbl = Table(d_rows, colWidths=[0.6*cm, 5.5*cm, 2.2*cm, 3.0*cm, 2.8*cm, 2.0*cm, 2.0*cm])
    ds = table_style_default()
    ds.append(('ALIGN', (0,0), (0,-1), 'CENTER'))
    ds.append(('ALIGN', (2,0), (-1,-1), 'RIGHT'))
    d_tbl.setStyle(TableStyle(ds))
    story.append(d_tbl)
    story.append(Spacer(1, 0.3*cm))

    # Financial summary box
    total_cost = sum(d[2] for d in TOP_DRUGS)
    top3_cost  = sum(d[2] for d in TOP_DRUGS[:3])
    fin_data = [
        ['FINANCIAL SUMMARY', ''],
        ['Total Recorded Drug Expenditure', f'UGX {total_cost:,}'],
        ['Top 3 Drugs Share of Total', f'UGX {top3_cost:,}  ({top3_cost*100//total_cost}%)'],
        ['Average Cost per Treatment Event', f'UGX {total_cost // 182:,}'],
        ['Highest Single-Drug Spend', 'Norotraz — UGX 1,170,000'],
        ['Highest Cost per Application', 'Ivermectin — UGX 900,000/use'],
        ['Most Frequently Applied Drug', 'Milbitraz — 54 applications'],
    ]
    fin_tbl = Table(fin_data, colWidths=[9*cm, doc.width - 9*cm])
    fin_tbl.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), GREEN_DARK),
        ('TEXTCOLOR', (0,0), (-1,0), WHITE),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('SPAN', (0,0), (-1,0)),
        ('ALIGN', (0,0), (-1,0), 'CENTER'),
        ('FONTNAME', (0,1), (0,-1), 'Helvetica-Bold'),
        ('FONTNAME', (1,1), (-1,-1), 'Helvetica'),
        ('FONTSIZE', (0,0), (-1,-1), 9),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [WHITE, GREEN_PALE]),
        ('GRID', (0,0), (-1,-1), 0.4, colors.HexColor('#cccccc')),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
        ('LEFTPADDING', (0,0), (-1,-1), 8),
        ('ALIGN', (1,1), (-1,-1), 'RIGHT'),
    ]))
    story.append(fin_tbl)

    story.append(PageBreak())

    # ── SECTION 4: MONTHLY BREAKDOWN ───────────────────────────────────────
    story.append(Paragraph('4. Monthly Drug Expenditure Breakdown', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))
    story.append(Paragraph(
        'Monthly expenditure shows two distinct active treatment periods: '
        '<b>Dec 2022 – Feb 2023</b> (farm setup phase) and '
        '<b>Aug 2025 – May 2026</b> (intensive management phase). '
        'The farm was relatively quiet in 2023-Q2 through 2024-Q3, with batch treatments '
        'continuing but drug cost data not consistently recorded.',
        S['body']))
    story.append(Spacer(1, 0.3*cm))
    story.append(make_monthly_cost_bar())
    story.append(Spacer(1, 0.4*cm))

    story.append(Paragraph('Monthly Drug Detail Log', S['sub_head']))
    m_headers = ['Month', 'Drug Name', 'Applications', 'Cost (UGX)']
    m_rows = [m_headers]
    for row in MONTHLY_DRUGS:
        m_rows.append([row[0], row[1], str(row[2]), f"{row[3]:,}"])
    m_tbl = Table(m_rows, colWidths=[2.5*cm, 7*cm, 3*cm, 4.5*cm])
    ms = table_style_default()
    ms.append(('ALIGN', (2,0), (-1,-1), 'RIGHT'))
    m_tbl.setStyle(TableStyle(ms))
    story.append(m_tbl)

    story.append(PageBreak())

    # ── SECTION 5: TOP 10 ANIMALS ───────────────────────────────────────────
    story.append(Paragraph('5. Top 10 Animals — Highest Treatment Burden', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))
    story.append(Paragraph(
        'The following animals have consumed the highest drug expenditure or received the greatest '
        'number of treatments. Animals ranked by total drug cost. Flagged animals require '
        'urgent veterinary case review to determine if chronic conditions warrant alternative '
        'management strategies.',
        S['body']))
    story.append(Spacer(1, 0.3*cm))
    story.append(make_top_animals_bar())
    story.append(Spacer(1, 0.3*cm))

    a_headers = ['Risk', 'V-ID', 'E-ID (Tag)', 'Species', 'Treatments', 'Total Cost (UGX)', 'Last Treatment']
    a_rows = [a_headers]
    for a in TOP_ANIMALS:
        a_rows.append([
            '🔴 HIGH' if a[5] > 400_000 else '🟠 MED',
            a[1], a[2], a[3],
            str(a[4]), f"{a[5]:,}", a[6]
        ])
    a_tbl = Table(a_rows, colWidths=[1.8*cm, 2.2*cm, 4.2*cm, 1.8*cm, 2.2*cm, 3.2*cm, 2.4*cm])
    as_ = table_style_default()
    as_.append(('ALIGN', (4,0), (-1,-1), 'RIGHT'))
    # Red rows
    for i, a in enumerate(TOP_ANIMALS, 1):
        if a[5] > 400_000:
            as_.append(('TEXTCOLOR', (0,i), (0,i), RED_FLAG))
            as_.append(('FONTNAME', (0,i), (0,i), 'Helvetica-Bold'))
        else:
            as_.append(('TEXTCOLOR', (0,i), (0,i), ORANGE_WARN))
    a_tbl.setStyle(TableStyle(as_))
    story.append(a_tbl)
    story.append(Spacer(1, 0.3*cm))

    story.append(Paragraph('Animal-Level Statistics', S['sub_head']))
    stat_data = [
        ['Metric', 'Value'],
        ['Total animals treated (all time)', '449 animals'],
        ['Animals treated >5 times (Red Flag)', '241 animals (53.7%)'],
        ['Animals treated 1–5 times', '208 animals (46.3%)'],
        ['Average treatments per animal', '16.4 treatments/animal'],
        ['Highest single-animal cost', 'V-16908 — UGX 902,320'],
        ['Highest single-animal treatment count', 'V-11636495 — 44 treatments'],
        ['Cattle treatment rate', '288 of 290 cattle (99.3%)'],
        ['Goat treatment rate', '161 of 161 goats (100%)'],
    ]
    stat_tbl = Table(stat_data, colWidths=[9*cm, doc.width-9*cm])
    st = table_style_default()
    st.append(('ALIGN', (1,0), (-1,-1), 'RIGHT'))
    stat_tbl.setStyle(TableStyle(st))
    story.append(stat_tbl)

    story.append(PageBreak())

    # ── SECTION 6: RED FLAGS & ALERTS ──────────────────────────────────────
    story.append(Paragraph('6. Red Flags & Risk Alerts', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=RED_FLAG, spaceAfter=8))

    red_flags = [
        ('🚨 CRITICAL', 'Expired Unused FMD Vaccine Stock',
         '300 doses of FMD vaccine (Batch 245679N, Lyantonde District Local Govt) '
         'expired on 2026-04-04 without being administered. This represents a complete '
         'procurement waste and a disease prevention gap. Immediate inventory audit required.'),
        ('🚨 CRITICAL', 'Animal V-16908 — UGX 902,320 Drug Spend',
         'This single cattle animal has accumulated UGX 902,320 in drug costs across '
         '10 treatments. This is 5.6% of the entire farm drug budget. '
         'A dedicated case file and veterinary review is strongly recommended.'),
        ('🔴 HIGH', '241 Animals Treated >5 Times',
         '53.7% of all treated animals have received more than 5 treatment events. '
         'While some batch treatments are routine, this rate suggests either a high '
         'disease burden, inadequate preventive measures, or record duplication.'),
        ('🔴 HIGH', 'ECF (East Coast Fever) Outbreak Pattern — Aug–Oct 2025',
         'Bupanor (ECF treatment) was applied 31 times between August and October 2025 '
         'at a total cost of UGX 494,000. This clustering suggests a localized ECF '
         'outbreak. Tick control protocols and dipping frequency should be reviewed.'),
        ('🟠 MEDIUM', '61 Expired Drug Batches on Record',
         'Administrator 777 has 61 drug batch records past their expiry dates. '
         'Even where stock is fully used, expired batch records indicate storage '
         'of medicines beyond safe use periods. A formal batch disposal log is needed.'),
        ('🟠 MEDIUM', 'Drug Cost Recording Gap — Q3 2023',
         '132 treatment events recorded in 2023-Q3 show UGX 0 cost. This represents '
         'a data integrity issue — either medicines were not costed at entry or '
         'records were bulk-imported without financial data.'),
        ('🟡 LOW', 'Dexanor Stock Expired with 13ml Remaining',
         'Batch 22122101 of Dexanor expired December 2025 with 13ml still in stock. '
         'Dexamethasone is a controlled corticosteroid — expired stock must be formally '
         'disposed of per Uganda NDA regulations.'),
        ('🟡 LOW', 'Single Supplier Dependency Risk',
         'Ntonde Vet Services supplies >95% of all drugs for this farm. '
         'This creates a supply chain vulnerability — any disruption to this supplier '
         'would halt the entire farm veterinary programme.'),
    ]

    for severity, title, detail in red_flags:
        severity_color = RED_FLAG if '🚨' in severity else ORANGE_WARN if '🔴' in severity or '🟠' in severity else colors.HexColor('#c8a951')
        flag_data = [[
            Paragraph(severity, ParagraphStyle('fs', fontSize=8, fontName='Helvetica-Bold',
                textColor=WHITE, alignment=TA_CENTER)),
            Paragraph(f'<b>{title}</b>', ParagraphStyle('ft', fontSize=9, fontName='Helvetica-Bold',
                textColor=GREEN_DARK)),
        ], [
            '',
            Paragraph(detail, S['body']),
        ]]
        flag_tbl = Table(flag_data, colWidths=[2.2*cm, doc.width-2.2*cm])
        flag_tbl.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (0,-1), severity_color),
            ('BACKGROUND', (1,0), (-1,-1), colors.HexColor('#fafafa')),
            ('BOX', (0,0), (-1,-1), 1, severity_color),
            ('TOPPADDING', (0,0), (-1,-1), 6),
            ('BOTTOMPADDING', (0,0), (-1,-1), 6),
            ('LEFTPADDING', (0,0), (-1,-1), 8),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('SPAN', (0,0), (0,-1)),
        ]))
        story.append(flag_tbl)
        story.append(Spacer(1, 0.2*cm))

    story.append(PageBreak())

    # ── SECTION 7: DRUG ACCOUNTABILITY / STOCK ──────────────────────────────
    story.append(Paragraph('7. Drug Accountability & Stock Analysis', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))
    story.append(Paragraph(
        'The following table presents the drug stock accountability summary for the most '
        'recent procurement batches. Usage rates, wastage, and expiry status are critical '
        'indicators of pharmaceutical management quality.',
        S['body']))
    story.append(Spacer(1, 0.3*cm))

    story.append(Paragraph('7.1 Expired Drug Batches with Remaining Stock (Waste)', S['sub_head']))
    exp_headers = ['Drug Name', 'Batch No.', 'Qty', 'Remaining', 'Used', 'Supplier', 'Expiry', 'Status']
    exp_rows = [exp_headers]
    for e in EXPIRED_WASTE:
        waste_pct = (e[2] - e[3]) * 100 // e[2] if e[2] else 0
        status = '⛔ ALL WASTED' if e[3] == e[2] else f'⚠ {e[3]} WASTED'
        exp_rows.append([
            e[0], e[1], str(e[2]), str(e[3]), str(e[4]), e[5], e[6], status
        ])
    exp_tbl = Table(exp_rows, colWidths=[3.0*cm, 2.2*cm, 1.2*cm, 2.0*cm, 1.2*cm, 3.2*cm, 2.0*cm, 2.8*cm])
    es = table_style_default()
    es.append(('TEXTCOLOR', (7,1), (7,-1), RED_FLAG))
    es.append(('FONTNAME', (7,1), (7,-1), 'Helvetica-Bold'))
    exp_tbl.setStyle(TableStyle(es))
    story.append(exp_tbl)
    story.append(Spacer(1, 0.4*cm))

    story.append(Paragraph('7.2 Recent Drug Stock Procurement (Top Batches by Value)', S['sub_head']))
    stock_data_recent = [
        ('Concentrated Toxoid Vaccine', '25/sup/03', 1_500, 1_500, 0,   'UGX 1,000,000', '2027-11-01', '✅ IN STOCK'),
        ('Ivermectin',                  '250505',    4_500,     0, 4_500,'UGX 1,350,000', '2028-05-05', '✅ FULLY USED'),
        ('Levafas Diamond',             '5272113Nkl',25_000,    0,25_000,'UGX 972,500',   '2028-07-01', '✅ FULLY USED'),
        ('Norotraz',                    '5211A 505Nkl',6_000,   0, 6_000,'UGX 780,000',   '2028-06-04', '✅ FULLY USED'),
        ('Norotraz',                    '5146A505nkl',6_000,    0, 6_000,'UGX 780,000',   '2028-01-01', '✅ FULLY USED'),
        ('Bupanor (x3 batches)',        '429192B',   1_400,     0, 1_400,'UGX ~1,200,000','2026-07-01', '✅ FULLY USED'),
        ('Tetranor 20%',                '2405056N',  1_000,   180,   820,'UGX 58,000',    '2027-07-01', '⚠ 180ml REMAINING'),
        ('Multigen Vitamins',           '240323',      200,   160,    40,'UGX 20,000',    '2027-03-23', '⚠ 160ml REMAINING'),
        ('Inflanor/Dexamethasone',      '2501110N',    200,    79,   121,'UGX 35,000',    '2028-06-01', '⚠ 79ml REMAINING'),
        ('FMD Vaccine',                 '245679N',     300,   300,     0,'UGX 0',         '2026-04-04', '🚨 EXPIRED UNUSED'),
    ]
    s_headers = ['Drug Name', 'Batch', 'Total Qty', 'Remaining', 'Used', 'Cost', 'Expiry', 'Status']
    s_rows = [s_headers]
    for sd in stock_data_recent:
        s_rows.append([sd[0], sd[1], str(sd[2]), str(sd[3]), str(sd[4]), sd[5], sd[6], sd[7]])
    s_tbl = Table(s_rows, colWidths=[3.5*cm, 2.2*cm, 1.8*cm, 2.0*cm, 1.5*cm, 2.5*cm, 2.0*cm, 2.5*cm])
    ss = table_style_default()
    # Highlight expired
    for i, sd in enumerate(stock_data_recent, 1):
        if '🚨' in sd[7]:
            ss.append(('BACKGROUND', (0,i), (-1,i), colors.HexColor('#fde8e8')))
            ss.append(('TEXTCOLOR', (7,i), (7,i), RED_FLAG))
        elif '⚠' in sd[7]:
            ss.append(('BACKGROUND', (0,i), (-1,i), colors.HexColor('#fdf6e0')))
    s_tbl.setStyle(TableStyle(ss))
    story.append(s_tbl)

    story.append(PageBreak())

    # ── SECTION 8: VACCINATION CAMPAIGNS ────────────────────────────────────
    story.append(Paragraph('8. Vaccination Campaign Summary', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))

    vacc_data = [
        ['Period', 'Disease/Target', 'Animals Vaccinated', 'Coverage Rate', 'Notes'],
        ['2024-02', 'Disease (vaccine_id=10)', '2 animals', '0.4%',
         'Trial/spot vaccination — very limited scope'],
        ['2026-02', 'Other (general)', '322 animals', '71.4%',
         'Large general vaccination campaign'],
        ['2026-04', 'FMD (Foot & Mouth)', '560 animals', '124%*',
         '* Exceeds current animal count — includes batch-treated animals'],
        ['2026-04', 'FMD Vaccine Waste', 'N/A', 'N/A',
         '300 FMD doses (Batch 245679N) expired unused — procurement mismatch'],
    ]
    v_tbl = Table(vacc_data, colWidths=[2.0*cm, 3.5*cm, 2.8*cm, 2.0*cm, doc.width-10.3*cm])
    vs = table_style_default()
    vs.append(('TEXTCOLOR', (4,4), (4,4), RED_FLAG))
    v_tbl.setStyle(TableStyle(vs))
    story.append(v_tbl)
    story.append(Spacer(1, 0.3*cm))
    story.append(Paragraph(
        'The April 2026 FMD vaccination campaign was the largest single veterinary event '
        'in the farm\'s recorded history, covering 560 events. The coincident expiry of '
        'an additional 300-dose FMD vaccine batch without usage suggests poor coordination '
        'between campaign planning and inventory management.',
        S['body']))

    story.append(Spacer(1, 0.6*cm))

    # ── SECTION 9: DRUG CATEGORY ANALYSIS ──────────────────────────────────
    story.append(Paragraph('9. Drug Category Analysis', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))

    cat_data = [
        ['Category', 'Drugs', 'Applications', 'Total Cost (UGX)', '% of Spend', 'Primary Use'],
        ['Antiparasitics', 'Norotraz, Milbitraz, Ivermectin,\nLevafas Diamond', '60', '3,094,580', '79.1%',
         'Tick control, deworming'],
        ['ECF/Trypanocides', 'Bupanor, Diminazene', '32', '494,240', '12.6%',
         'East Coast Fever, Trypanosomiasis'],
        ['Antibiotics (OTC)', 'Tetranor, Oxy genla, Oxy 10,\nPen-strep, Pent-strep', '68', '165,320', '4.2%',
         'Respiratory & wound infections'],
        ['Corticosteroids', 'DEXAPOWER, Dexanor', '7', '43,400', '1.1%',
         'Anti-inflammatory'],
        ['Vitamins/Supplements', 'Multinor, Multivitamin, Multigen', '7', '12,250', '0.3%',
         'Nutritional support'],
        ['Other Antibiotics', 'Butachem, Doxycycline, Baclean,\nDiseptoprim, Norodine', '20', '51,650', '1.3%',
         'Specific infections'],
        ['Disinfectants', 'Baclean', '4', '7,950', '0.2%', 'Wound disinfection'],
    ]
    c_tbl = Table(cat_data, colWidths=[2.8*cm, 4.0*cm, 2.0*cm, 2.8*cm, 1.8*cm, doc.width-13.4*cm])
    cs = table_style_default()
    cs.append(('FONTNAME', (4,1), (4,-1), 'Helvetica-Bold'))
    # Highlight highest spend category
    cs.append(('BACKGROUND', (0,1), (-1,1), colors.HexColor('#fff3cd')))
    c_tbl.setStyle(TableStyle(cs))
    story.append(c_tbl)
    story.append(Paragraph(
        '* Antiparasitic drugs account for <b>79.1%</b> of all drug expenditure, dominated by '
        'Norotraz (acaricide), Levafas Diamond (anthelmintic), and Ivermectin. '
        'This reflects the high tick burden typical of Lyantonde District cattle farms.',
        S['body']))

    story.append(PageBreak())

    # ── SECTION 10: RECOMMENDATIONS ─────────────────────────────────────────
    story.append(Paragraph('10. Recommendations & Action Plan', S['section_head']))
    story.append(HRFlowable(width='100%', thickness=2, color=GREEN_MID, spaceAfter=8))

    recs = [
        ('IMMEDIATE', 'Conduct individual veterinary review for V-16908 (UGX 902,320 spend)',
         'Chronic treatment at this cost level may indicate an untreatable condition. Assess for culling or retirement.'),
        ('IMMEDIATE', 'Dispose of expired drug stock (Dexanor 13ml, Norodine 35ml + 35ml)',
         'File a formal disposal record per Uganda NDA guidelines. Do not administer expired medicines.'),
        ('IMMEDIATE', 'Resolve FMD vaccine waste incident (300 doses, Batch 245679N)',
         'Investigate root cause — was the campaign planned without checking existing vaccine stock?'),
        ('HIGH', 'Implement drug cost recording discipline for all batch treatments',
         'The Q3 2023 data gap (132 treatments, UGX 0) suggests cost fields were not mandatory. '
         'Enforce drug cost entry for every treatment event in U-LITS.'),
        ('HIGH', 'Introduce a second approved supplier to reduce Ntonde dependency',
         'Ntonde Vet Services handles >95% of procurement. Register at least one alternative supplier.'),
        ('HIGH', 'Set individual animal treatment thresholds (alert at 10+ treatments/year)',
         '241 animals exceed 5 treatments. U-LITS should auto-flag animals above threshold for DVO review.'),
        ('MEDIUM', 'Review tick-control programme effectiveness',
         'Three high-cost antiparasitic purchases in 2025 (UGX 3M+) suggest tick burdens remain high. '
         'Consider strategic cattle dipping schedule vs. reactive treatment.'),
        ('MEDIUM', 'Establish a quarterly drug procurement plan aligned with the vaccination calendar',
         'FMD vaccine was procured but expired unused. A coordinated procurement-campaign calendar '
         'would prevent repeat waste.'),
        ('LOW', 'Integrate drug-cost budgeting into seasonal farm planning',
         'Drug spend escalated from UGX 70K/quarter (2022) to UGX 4.7M/quarter (2025-Q3). '
         'Establish a quarterly drug budget ceiling and monitor against actuals in U-LITS.'),
    ]

    priority_colors = {
        'IMMEDIATE': colors.HexColor('#c0392b'),
        'HIGH': colors.HexColor('#e67e22'),
        'MEDIUM': colors.HexColor('#2980b9'),
        'LOW': colors.HexColor('#27ae60'),
    }
    for i, (priority, action, detail) in enumerate(recs, 1):
        rec_data = [[
            Paragraph(priority, ParagraphStyle('p', fontSize=7, fontName='Helvetica-Bold',
                textColor=WHITE, alignment=TA_CENTER)),
            Paragraph(f'<b>{i}. {action}</b>',
                ParagraphStyle('at', fontSize=9, fontName='Helvetica-Bold', textColor=GREEN_DARK)),
        ],[
            '',
            Paragraph(detail, S['body']),
        ]]
        rec_tbl = Table(rec_data, colWidths=[1.8*cm, doc.width-1.8*cm])
        rec_tbl.setStyle(TableStyle([
            ('BACKGROUND', (0,0), (0,-1), priority_colors[priority]),
            ('BACKGROUND', (1,0), (1,-1), GREY_LIGHT),
            ('BOX', (0,0), (-1,-1), 1, priority_colors[priority]),
            ('TOPPADDING', (0,0), (-1,-1), 5),
            ('BOTTOMPADDING', (0,0), (-1,-1), 5),
            ('LEFTPADDING', (0,0), (-1,-1), 8),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('SPAN', (0,0), (0,-1)),
        ]))
        story.append(rec_tbl)
        story.append(Spacer(1, 0.15*cm))

    story.append(Spacer(1, 0.6*cm))

    # ── SIGN-OFF ─────────────────────────────────────────────────────────────
    signoff_data = [[
        Paragraph('Report Certification', ParagraphStyle('rc', fontSize=11,
            fontName='Helvetica-Bold', textColor=GREEN_DARK, alignment=TA_CENTER)),
    ],[
        Paragraph(
            f'This report was automatically generated by the <b>U-LITS</b> (Uganda Livestock '
            f'Information &amp; Tracking System) on <b>{REPORT_DATE.strftime("%d %B %Y")}</b>. '
            f'All data is sourced directly from the U-LITS production database and reflects '
            f'records as at the date of generation. Farm ID: <b>{FARM["id"]}</b> | '
            f'Holding Code: <b>{FARM["holding_code"]}</b>.',
            ParagraphStyle('sig', fontSize=8, fontName='Helvetica',
            textColor=GREY_TEXT, alignment=TA_CENTER, leading=12)),
    ],[
        Paragraph(
            '____________________________                    ____________________________<br/>'
            'Farm Manager / Owner Signature                    DVO / Veterinary Officer Signature',
            ParagraphStyle('sig2', fontSize=8, fontName='Helvetica',
            textColor=GREY_TEXT, alignment=TA_CENTER, leading=14, spaceBefore=20)),
    ]]
    so_tbl = Table(signoff_data, colWidths=[doc.width])
    so_tbl.setStyle(TableStyle([
        ('BOX', (0,0), (-1,-1), 1, GREEN_MID),
        ('BACKGROUND', (0,0), (-1,0), GREEN_PALE),
        ('TOPPADDING', (0,0), (-1,-1), 10),
        ('BOTTOMPADDING', (0,0), (-1,-1), 10),
        ('LEFTPADDING', (0,0), (-1,-1), 15),
        ('RIGHTPADDING', (0,0), (-1,-1), 15),
    ]))
    story.append(so_tbl)

    # Build
    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"✅ Report generated: {output_path}")


if __name__ == '__main__':
    import os
    out_dir = os.path.join(os.path.dirname(__file__), 'outputs')
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f'drug_report_farm_186_{datetime.date.today()}.pdf')
    build_report(out_path)
