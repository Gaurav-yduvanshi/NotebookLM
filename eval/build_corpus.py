"""Deterministic builder for Day 21 PDF, PPTX, and CorpusManifest fixtures.

Generates the complex English PDF (including bordered tables and a 90-degree
rotated landscape page) and the Q4 executive PPTX (with tables and speaker
notes), then measures exact word/token counts and SHA-256 digests across all
6 corpus documents into ``eval/dataset/corpus_manifest.json``.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf
from pptx import Presentation
from pptx.util import Inches, Pt

# Allow running as `python -m eval.build_corpus` or direct script
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval.dataset_loader import (
    build_canonical_text,
    extract_document_blocks,
    sha256_file,
)
from eval.schema import CorpusManifest, DocumentSourceSpec
from worker.ingestion.tokens import count_tokens

DATASET_DIR = Path(__file__).resolve().parent / "dataset"
DOCS_DIR = DATASET_DIR / "documents"


def _draw_bordered_table(
    page: pymupdf.Page,
    *,
    x0: float,
    y0: float,
    col_widths: list[float],
    row_height: float,
    rows: list[list[str]],
    header_fill: tuple[float, float, float] = (0.88, 0.92, 0.96),
) -> float:
    """Draw a vector-bordered table so pdfplumber reliably extracts GFM tables."""
    total_w = sum(col_widths)
    for r_idx, row in enumerate(rows):
        ry0 = y0 + r_idx * row_height
        ry1 = ry0 + row_height
        if r_idx == 0:
            page.draw_rect(
                pymupdf.Rect(x0, ry0, x0 + total_w, ry1),
                color=(0.2, 0.25, 0.3),
                fill=header_fill,
                width=0.8,
            )
        cx = x0
        for c_idx, cell in enumerate(row):
            cw = col_widths[c_idx]
            rect = pymupdf.Rect(cx, ry0, cx + cw, ry1)
            page.draw_rect(rect, color=(0.25, 0.25, 0.25), width=0.6)
            fontname = "helv"
            fontsize = 8.2 if r_idx > 0 else 8.5
            page.insert_textbox(
                pymupdf.Rect(cx + 4, ry0 + 4, cx + cw - 4, ry1 - 2),
                cell,
                fontname=fontname,
                fontsize=fontsize,
                color=(0.05, 0.05, 0.05),
            )
            cx += cw
    return y0 + len(rows) * row_height


def build_hydrology_pdf(out_path: Path) -> int:
    """Create 5-page Coastal Aquifer & Desalination Telemetry Report PDF."""
    doc = pymupdf.open()

    # ── Page 1: Executive Overview & Hydrogeological Equations ────────────────
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text(
        (50, 56),
        "Coastal Aquifer Salinization & Desalination Telemetry Report 2025",
        fontname="hebo",
        fontsize=17,
    )
    p1.insert_text(
        (50, 92),
        "1. Executive Overview & Ghyben-Herzberg Dynamics",
        fontname="hebo",
        fontsize=13.5,
    )
    p1_paragraphs = [
        (
            "Between 2015 and 2025, continuous piezometric monitoring across 84 observation wells "
            "along the Saurashtra and Kachchh coastline recorded an 18.4% expansion in brackish "
            "intrusion zones extending up to 6.8 km inland. Accelerated groundwater extraction for "
            "coastal agriculture lowered static water heads by 0.42 m per year on average."
        ),
        (
            "According to the Ghyben-Herzberg hydrostatic relation z = (rho_f / (rho_s - rho_f)) * h, "
            "using freshwater density rho_f = 1000 kg/m3 and Arabian Sea coastal seawater density "
            "rho_s = 1025 kg/m3, every 1.0 meter decline in freshwater head raises the underlying "
            "saline interface by 40.0 meters. Consequently, a 2.5 meter head drawdown elevates the "
            "fresh-saline interface by 100.0 meters toward shallow production screens."
        ),
        (
            "To safeguard municipal supply without over-drawing coastal aquifers, the Western "
            "Maritime Water Authority commissioned three modular Reverse Osmosis (RO) desalination "
            "plants equipped with PX-Isobaric pressure exchangers and automated telemetry."
        ),
    ]
    y = 118.0
    for para in p1_paragraphs:
        rect = pymupdf.Rect(50, y, 545, y + 125)
        p1.insert_textbox(rect, para, fontname="helv", fontsize=10.2)
        y += 118.0

    # ── Page 2: Well Telemetry Table ──────────────────────────────────────────
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text(
        (50, 56),
        "2. Multi-Year Coastal Observation Well Telemetry",
        fontname="hebo",
        fontsize=13.5,
    )
    p2.insert_textbox(
        pymupdf.Rect(50, 76, 545, 130),
        (
            "Table 2.1 summarizes 2025 dry-season hydrochemical telemetry from the four sentinel "
            "monitoring stations. Total Dissolved Solids (TDS) and Chloride concentrations are "
            "measured every 30 minutes via downhole CTD probes calibrated quarterly."
        ),
        fontname="helv",
        fontsize=10.0,
    )
    well_rows = [
        ["Station ID", "District", "TDS (mg/L)", "Chloride (mg/L)", "Head Drop (m/yr)", "Alert Tier"],
        ["Mandvi-W04", "Kachchh", "3,420", "1,680", "0.58", "Tier-1 Critical"],
        ["Mundra-W11", "Kachchh", "2,890", "1,310", "0.49", "Tier-1 Critical"],
        ["Veraval-W09", "Gir Somnath", "1,840", "790", "0.31", "Tier-2 Watch"],
        ["Porbandar-W02", "Porbandar", "1,410", "540", "0.24", "Normal"],
    ]
    y_after = _draw_bordered_table(
        p2,
        x0=50,
        y0=145,
        col_widths=[95, 85, 72, 85, 85, 78],
        row_height=30,
        rows=well_rows,
    )
    p2.insert_textbox(
        pymupdf.Rect(50, y_after + 18, 545, y_after + 130),
        (
            "Mandvi-W04 exhibited the highest salinity intrusion at 3,420 mg/L TDS and 1,680 mg/L "
            "chloride, accompanied by an annual water-table drawdown of 0.58 m/yr. Porbandar-W02 "
            "remained within Normal status at 1,410 mg/L TDS due to check-dam managed aquifer "
            "recharge capturing 4.6 MCM of monsoon runoff."
        ),
        fontname="helv",
        fontsize=10.0,
    )

    # ── Page 3: Landscape Desalination Economics Table ────────────────────────
    p3 = doc.new_page(width=842, height=595)
    p3.insert_text(
        (50, 50),
        "3. Reverse Osmosis Desalination Plant Telemetry & Economics",
        fontname="hebo",
        fontsize=13.5,
    )
    p3.insert_textbox(
        pymupdf.Rect(50, 72, 790, 122),
        (
            "Table 3.1 captures 2025 steady-state plant performance across all three coastal SWRO "
            "facilities. Feedwater salinity averages 36,400 mg/L TDS at 28.5 degrees Celsius."
        ),
        fontname="helv",
        fontsize=10.0,
    )
    plant_rows = [
        ["Plant ID", "Capacity (MLD)", "SEC (kWh/m3)", "Recovery (%)", "CAPEX ($M)", "OPEX ($/m3)", "Power Source"],
        ["Mandvi-RO-1", "25.0", "3.12", "46.5%", "31.4", "0.68", "Solar + LFP Grid"],
        ["Jamnagar-RO-2", "40.0", "3.28", "45.0%", "48.0", "0.72", "Wind + Substation"],
        ["Okha-RO-3", "15.0", "3.45", "43.8%", "20.2", "0.79", "Hybrid Feeder"],
    ]
    y_after3 = _draw_bordered_table(
        p3,
        x0=50,
        y0=132,
        col_widths=[105, 88, 88, 84, 82, 84, 150],
        row_height=32,
        rows=plant_rows,
    )
    p3.insert_textbox(
        pymupdf.Rect(50, y_after3 + 18, 790, y_after3 + 110),
        (
            "Mandvi-RO-1 achieves the fleet-best specific energy consumption (SEC) of 3.12 kWh/m3 "
            "and lowest OPEX of $0.68/m3 by pairing dual-stage PX-Isobaric pressure exchangers with "
            "a 46.5% permeate recovery rate. Combined fleet capacity totals 80.0 MLD."
        ),
        fontname="helv",
        fontsize=10.0,
    )

    # ── Page 4: Rotated 90-deg Energy Recovery, Membrane Fouling & Brine ──────
    p4 = doc.new_page(width=595, height=842)
    p4.insert_text(
        (50, 56),
        "4. Energy Recovery, Cleaning Triggers & Brine Outfall",
        fontname="hebo",
        fontsize=13.5,
    )
    p4_paragraphs = [
        (
            "Retrofitting Mandvi-RO-1 with PX-Isobaric Energy Recovery Devices (ERDs) rated at "
            "96.4% mechanical transfer efficiency reduced net high-pressure pump energy demand from "
            "4.85 kWh/m3 (legacy Pelton wheel baseline) down to 3.12 kWh/m3, saving 35.7% electrical "
            "energy per cubic meter of potable permeate."
        ),
        (
            "Clean-In-Place (CIP) chemical maintenance is mandated immediately whenever normalized "
            "transmembrane pressure (TMP) rises by >= 15% above baseline or normalized permeate flux "
            "declines by >= 12%. During dry-season intake conditions (<= 8 NTU turbidity), standard "
            "CIP cycles occur once every 42 days using citric acid followed by alkaline detergent."
        ),
        (
            "Concentrated reject brine (68,100 mg/L TDS) discharges through a multi-port submarine "
            "diffuser positioned 950 meters offshore at 14 meters depth. Environmental permits "
            "require a minimum near-field dilution ratio of 1:18 and mandate that benthic salinity "
            "delta at the 150-meter mixing zone boundary never exceed 1.2 PSU above ambient seawater."
        ),
    ]
    y4 = 88.0
    for para in p4_paragraphs:
        p4.insert_textbox(pymupdf.Rect(50, y4, 545, y4 + 135), para, fontname="helv", fontsize=10.2)
        y4 += 132.0
    p4.set_rotation(90)

    # ── Page 5: Drinking Water Compliance & Governance SLAs ───────────────────
    p5 = doc.new_page(width=595, height=842)
    p5.insert_text(
        (50, 56),
        "5. Regulatory Compliance & Operational SLAs",
        fontname="hebo",
        fontsize=13.5,
    )
    p5_paragraphs = [
        (
            "Treated RO permeate is remineralized with hydrated lime and CO2 before entering municipal "
            "distribution so finished water meets both WHO Guidelines and BIS IS 10500:2012. Target "
            "potable limits specify TDS <= 500 mg/L acceptable (2,000 mg/L maximum permissible), "
            "Chloride <= 250 mg/L acceptable (1,000 mg/L permissible), and Boron <= 0.5 mg/L to "
            "protect irrigated horticulture."
        ),
        (
            "Telemetry governance defines strict escalation response windows: Tier-1 Critical events "
            "(permeate TDS > 500 mg/L, residual chlorine < 0.2 mg/L, or diffuser pressure fault) "
            "require automated valve isolation and operator acknowledgement within 15 minutes. Tier-2 "
            "Advisory alerts (such as intake turbidity > 25 NTU or minor booster vibration) must be "
            "inspected within 4 hours."
        ),
    ]
    y5 = 88.0
    for para in p5_paragraphs:
        p5.insert_textbox(pymupdf.Rect(50, y5, 545, y5 + 140), para, fontname="helv", fontsize=10.2)
        y5 += 138.0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    page_count = len(doc)
    doc.close()
    return page_count


def build_climate_pptx(out_path: Path) -> int:
    """Create 5-slide Q4 Climate Resilience & Grid Micro-Storage Briefing PPTX."""
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank_layout = prs.slide_layouts[6]

    # ── Slide 1: Executive Title & Portfolio Scope ────────────────────────────
    s1 = prs.slides.add_slide(blank_layout)
    tb1 = s1.shapes.add_textbox(Inches(0.8), Inches(1.2), Inches(11.5), Inches(1.2))
    tb1.text_frame.text = "Q4 Climate Resilience & Grid Micro-Storage Executive Briefing"
    tb1.text_frame.paragraphs[0].font.size = Pt(30)
    sub1 = s1.shapes.add_textbox(Inches(0.8), Inches(2.6), Inches(11.5), Inches(2.0))
    tf1 = sub1.text_frame
    tf1.text = "Western Coastal Microgrid Consortium — FY2025 Q4 Board Review"
    p = tf1.add_paragraph()
    p.text = "Zero-curtailment storage architecture supporting desalination and coastal feeders"
    s1.notes_slide.notes_text_frame.text = (
        "Speaker Notes: The Western Coastal Microgrid Consortium manages a total committed "
        "storage portfolio of 145 MWh across four coastal substations: Mandvi, Jamnagar, Okha, "
        "and Veraval. FY2025 capital deployment remains 4.2% under original budget."
    )

    # ── Slide 2: Peak Shaving & Feeder Resilience ─────────────────────────────
    s2 = prs.slides.add_slide(blank_layout)
    s2.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(11.5), Inches(0.8)).text_frame.text = (
        "Coastal Peak Shaving & Feeder Resilience"
    )
    b2 = s2.shapes.add_textbox(Inches(0.8), Inches(1.6), Inches(11.5), Inches(4.5)).text_frame
    b2.text = "Primary Feeder Dispatch Priorities"
    for line in [
        "Evening peak-shaving dispatch window runs 18:00 to 22:00 IST with 48 MW aggregate inverter rating",
        "Grid-forming inverters provide synthetic inertia and black-start capability for coastal pumps",
        "Mandvi microgrid maintains N-1 spinning reserve for 25 MLD RO high-pressure feed pumps",
    ]:
        para = b2.add_paragraph()
        para.text = line
        para.level = 1
    s2.notes_slide.notes_text_frame.text = (
        "Speaker Notes: During Q3 field trials, battery peak shaving displaced 68% of legacy "
        "diesel backup runtime across the four coastal substations and kept evening voltage sag "
        "within +/- 1.5% of 33 kV nominal."
    )

    # ── Slide 3: Battery Chemistry Benchmark Table ────────────────────────────
    s3 = prs.slides.add_slide(blank_layout)
    s3.shapes.add_textbox(Inches(0.8), Inches(0.5), Inches(11.5), Inches(0.8)).text_frame.text = (
        "Battery Chemistry Benchmark Matrix"
    )
    table_data = [
        ["Chemistry", "Round-Trip Eff.", "Cycle Life", "Thermal Limit", "LCOS ($/MWh)", "Primary Role"],
        ["LFP (LiFePO4)", "91.4%", "6,500 cycles", "60 C (derate >45 C)", "$118/MWh", "RO Spinning Reserve"],
        ["Sodium-Ion (Na-ion)", "88.0%", "4,200 cycles", "65 C (no derate 52 C)", "$104/MWh", "High-Heat Buffer"],
        ["Vanadium Flow (VRFB)", "76.5%", "18,000 cycles", "50 C electrolyte", "$146/MWh", "Long-Duration 8h"],
    ]
    tbl_shape = s3.shapes.add_table(
        len(table_data),
        len(table_data[0]),
        Inches(0.8),
        Inches(1.5),
        Inches(11.6),
        Inches(3.2),
    )
    for r_idx, row in enumerate(table_data):
        for c_idx, val in enumerate(row):
            tbl_shape.table.cell(r_idx, c_idx).text = val
    s3.notes_slide.notes_text_frame.text = (
        "Speaker Notes: Although Vanadium Flow offers 18,000 cycles, its lower 76.5% round-trip "
        "efficiency and large footprint prevented coastal substation adoption. Mandvi desalination "
        "microgrid selected LFP (91.4% RTE, 6,500 cycles) for primary spinning reserve and "
        "Sodium-ion racks (88.0% RTE, 4,200 cycles, LCOS $104/MWh) for high-ambient outdoor buffers."
    )

    # ── Slide 4: Carbon Offset & Automated Islanding Targets ──────────────────
    s4 = prs.slides.add_slide(blank_layout)
    s4.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(11.5), Inches(0.8)).text_frame.text = (
        "Curtailment Recovery & Decarbonization Impact"
    )
    b4 = s4.shapes.add_textbox(Inches(0.8), Inches(1.6), Inches(11.5), Inches(4.5)).text_frame
    b4.text = "Verified FY2025 Impact Metrics"
    for line in [
        "Solar curtailment dropped from 19.3% in FY2024 to 3.8% after BESS commissioning",
        "Static transfer switch islanding SLA is strictly < 18 milliseconds (measured 14 ms at Mandvi)",
        "Annualized avoided emissions reached 42,800 tCO2e across coastal industrial feeders",
    ]:
        para = b4.add_paragraph()
        para.text = line
        para.level = 1
    s4.notes_slide.notes_text_frame.text = (
        "Speaker Notes: Avoided emissions of 42,800 tCO2e per year were independently audited "
        "against Western Grid marginal emission factor 0.79 tCO2/MWh."
    )

    # ── Slide 5: Q1-Q2 Supply Chain Risks & Marine Hardening ──────────────────
    s5 = prs.slides.add_slide(blank_layout)
    s5.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(11.5), Inches(0.8)).text_frame.text = (
        "Deployment Risks & Marine Corrosion Controls"
    )
    b5 = s5.shapes.add_textbox(Inches(0.8), Inches(1.6), Inches(11.5), Inches(4.5)).text_frame
    b5.text = "Engineering Mitigations for Coastal Humidity"
    for line in [
        "All coastal battery containers mandate IP66 ingress protection and ISO 12944 C5-M marine coating",
        "Transformer harmonic filter procurement carries a 14-week vendor lead time for Q1 expansions",
        "Quarterly thermographic busbar inspections detect loose lugs prior to monsoon peak loads",
    ]:
        para = b5.add_paragraph()
        para.text = line
        para.level = 1
    s5.notes_slide.notes_text_frame.text = (
        "Speaker Notes: To absorb the 14-week harmonic filter lead time, procurement orders for "
        "Okha and Veraval Phase-2 expansions must be released before December 15."
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out_path))
    return len(prs.slides)


def build_all() -> CorpusManifest:
    """Build deterministic binary fixtures and write ``corpus_manifest.json``."""
    pdf_path = DOCS_DIR / "coastal_aquifer_telemetry_2025.pdf"
    pptx_path = DOCS_DIR / "climate_microgrid_q4_briefing.pptx"
    pdf_pages = build_hydrology_pdf(pdf_path)
    pptx_slides = build_climate_pptx(pptx_path)

    specs_input = [
        {
            "doc_id": "doc_hydrology_en",
            "title": "Coastal Aquifer Salinization & Desalination Telemetry Report 2025",
            "source_type": "pdf",
            "relative_path": "documents/coastal_aquifer_telemetry_2025.pdf",
            "language": "en",
            "domain": "Coastal Hydrogeology & Desalination",
            "notebook_group": "coastal_water_and_grid",
            "unit_count": pdf_pages,
            "complexity_features": [
                "pdf_bordered_tables",
                "rotated_90_deg_page",
                "hydrogeological_formula",
                "multi_page_numerical_metrics",
            ],
        },
        {
            "doc_id": "doc_rag_architecture_en",
            "title": "Distributed Retrieval, Hybrid Search & Verification Architecture Spec v3.2",
            "source_type": "html",
            "relative_path": "documents/distributed_rag_spec_v3_2.html",
            "language": "en",
            "domain": "Enterprise RAG Systems Architecture",
            "notebook_group": "ai_infra_systems",
            "unit_count": 4,
            "complexity_features": [
                "html_trafilatura_extraction",
                "architecture_parameter_table",
                "escaped_xml_prompt_quarantine",
                "latency_and_audio_slas",
            ],
        },
        {
            "doc_id": "doc_jal_jeevan_hi",
            "title": "ग्रामीण पेयजल गुणवत्ता एवं स्मार्ट सेंसर निगरानी मिशन प्रतिवेदन 2025",
            "source_type": "markdown",
            "relative_path": "documents/jal_jeevan_mission_hi_2025.md",
            "language": "hi",
            "domain": "Rural Water Quality & Smart Telemetry (Hindi)",
            "notebook_group": "coastal_water_and_grid",
            "unit_count": 5,
            "complexity_features": [
                "pure_devanagari_prose",
                "hindi_gfm_tables",
                "indian_budget_units_crore",
                "bis_water_quality_limits",
            ],
        },
        {
            "doc_id": "doc_agri_advisory_mixed",
            "title": "Kharif-Rabi Smart Irrigation & Soil Telemetry Playbook (Bilingual Edition)",
            "source_type": "markdown",
            "relative_path": "documents/kharif_rabi_smart_irrigation_mixed.md",
            "language": "mixed",
            "domain": "Smart Agriculture & Drip Telemetry (Bilingual)",
            "notebook_group": "bharat_agri_iot",
            "unit_count": 4,
            "complexity_features": [
                "code_switched_hinglish_devanagari",
                "bilingual_crop_schedule_table",
                "pressure_drop_sop",
                "policy_subsidy_ratios",
            ],
        },
        {
            "doc_id": "doc_climate_board_pptx",
            "title": "Q4 Climate Resilience & Grid Micro-Storage Executive Briefing",
            "source_type": "pptx",
            "relative_path": "documents/climate_microgrid_q4_briefing.pptx",
            "language": "en",
            "domain": "Grid Micro-Storage & Battery Economics",
            "notebook_group": "coastal_water_and_grid",
            "unit_count": pptx_slides,
            "complexity_features": [
                "pptx_slide_locators",
                "embedded_slide_table",
                "critical_speaker_notes",
                "marine_hardening_specs",
            ],
        },
        {
            "doc_id": "doc_field_podcast_transcript",
            "title": "Monsoon Grid & Coastal Desalination Operations Review (Audio Transcript)",
            "source_type": "transcript",
            "relative_path": "documents/monsoon_grid_ops_transcript.json",
            "language": "mixed",
            "domain": "Operations Audio Transcript (EN + Hinglish)",
            "notebook_group": "coastal_water_and_grid",
            "unit_count": 7,
            "complexity_features": [
                "timestamped_audio_segments",
                "multi_speaker_dialogue",
                "code_switched_hinglish_transcript",
                "cross_system_incident_log",
            ],
        },
    ]

    documents: list[DocumentSourceSpec] = []
    for item in specs_input:
        file_path = DATASET_DIR / item["relative_path"]
        spec_stub = DocumentSourceSpec(
            **item,
            word_count=1,
            token_count=1,
            sha256=sha256_file(file_path),
        )
        blocks = extract_document_blocks(spec_stub, DATASET_DIR)
        canonical = build_canonical_text(blocks)
        documents.append(
            DocumentSourceSpec(
                **item,
                word_count=len(canonical.split()),
                token_count=count_tokens(canonical),
                sha256=sha256_file(file_path),
            )
        )

    manifest = CorpusManifest(
        version="1.0.0",
        description=(
            "Day 21 multi-format, multilingual evaluation corpus spanning PDF (with rotated page & "
            "tables), HTML, Devanagari Hindi Markdown, code-switched Hinglish/Devanagari Markdown, "
            "PPTX with speaker notes, and timestamped mixed-language audio transcript."
        ),
        documents=documents,
    )
    manifest_path = DATASET_DIR / "corpus_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest.model_dump(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    m = build_all()
    print(f"Built corpus manifest v{m.version} with {len(m.documents)} documents:")
    for d in m.documents:
        print(
            f"  - {d.doc_id} ({d.source_type}, lang={d.language}): "
            f"{d.unit_count} units, {d.word_count} words, {d.token_count} tokens"
        )
