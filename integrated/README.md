# ReTechFusion — Energy Intelligence Dashboard
## Full Pipeline Integration: Phase A → B → C → D

---

## 🏗 Architecture

```
reteqfusion/
├── pipeline/               ← Data processing (Track A + B integrated)
│   ├── phase_a_adapter.py  ← Phase A JSON → JSONL converter
│   ├── constants.py        ← Physical constants (from Track B, verbatim)
│   ├── units.py            ← Unit normalization (Track B, single source of truth)
│   ├── emissions.py        ← CO₂ estimation (Track B, single source of truth)
│   ├── mock_data.py        ← Mock data generator (Track B compatible)
│   ├── main.py             ← Pipeline orchestrator + Track A adapter
│   └── requirements.txt
├── dashboard/              ← Streamlit dashboard (Track C)
│   ├── app.py
│   ├── components/
│   │   ├── kpi_section.py  ← KPI cards (uses Track B output only)
│   │   ├── time_series.py  ← Energy + CO₂ time series charts
│   │   ├── zone_breakdown.py ← Zone energy/CO₂ breakdown
│   │   ├── data_table.py   ← Filterable data table
│   │   ├── doc_upload.py   ← Document upload + extraction demo
│   │   └── whatif.py       ← What-if simulator (imports constants from Track B)
│   ├── utils/
│   │   ├── data_loader.py  ← Uses Track B modules (no duplicate logic)
│   │   └── anomaly.py      ← Z-score anomaly detection
│   └── requirements.txt
├── server/                 ← IoT API server
├── data/                   ← Shared CSV/JSON between pipeline and dashboard
└── docker-compose.yml
```

---

## 🔗 Data Flow

```
Phase A (Excel parsing + Claude document extraction)
    ↓ gemini_extraction_output.json
phase_a_adapter.py (converts to pipeline JSONL)
    ↓ track_a_output.jsonl
main.py → adapt_track_a() (maps energy_type → carrier/supplier)
    ↓
units.py → normalize_dataframe() (all units → kWh, with traceability)
    ↓
emissions.py → add_co2_column() (carrier+supplier → CO₂, anti-double-count)
    ↓
anomaly detection + forecast
    ↓ normalized.csv + kpis.json
Dashboard (reads CSV only, NO unit conversion, NO CO₂ logic)
```

---

## 🚀 Running the Project

### With Docker (recommended)

```bash
cd reteqfusion
docker compose up
```

- **Dashboard:** http://localhost:8501
- **IoT API:**   http://localhost:8001

The pipeline runs once on startup. If no extracted Phase A data is available,
it intentionally generates 60 days of realistic mock data so the analytics,
anomaly detection, forecasting, CO2 model, and what-if dashboard can be
evaluated end-to-end.

### With real Phase A data

Option 1 — Drop Phase A extraction JSON:
```bash
# Copy extraction output into data volume
cp gemini_extraction_output.json data/
docker compose run pipeline
docker compose up dashboard
```

Option 2 — Drop pre-converted JSONL:
```bash
cp track_a_output.jsonl data/
docker compose run pipeline
docker compose up dashboard
```

Option 3 — Convert manually:
```bash
python pipeline/phase_a_adapter.py \
  --input path/to/gemini_extraction_output.json \
  --output data/track_a_output.jsonl
python pipeline/main.py --input data/track_a_output.jsonl
```

### Local development (no Docker)

```bash
# Pipeline
cd pipeline
pip install -r requirements.txt
python main.py

# Dashboard (separate terminal)
cd dashboard
pip install -r requirements.txt
streamlit run app.py
```

---

## 🔄 Integration Summary

### Single Source of Truth (Rule 1)

| Function | Module | Used by |
|----------|--------|---------|
| Unit conversion (→ kWh) | `pipeline/units.py` | pipeline, dashboard |
| CO₂ estimation | `pipeline/emissions.py` | pipeline, dashboard |
| Physical constants | `pipeline/constants.py` | units.py, emissions.py, whatif.py |

**No other file performs unit conversion or CO₂ calculation.**

### Strict Interface A → B (Rule 2)

Phase A output is converted via `phase_a_adapter.py` into:
```json
{
  "timestamp": "2025-01-31T00:00:00",
  "value": 1607003.0,
  "unit": "th",
  "energy_type": "natural_gas",
  "site": "Alpha"
}
```

Known adapter corrections:
- BTU → th (when evidence text confirms thermies)
- `gas` → `natural_gas`
- Low-confidence records (< 0.5) are dropped
- Missing timestamps synthesized from date fields

### Dashboard Only Consumes Phase B Output (Rule 3)

- All dashboard charts use `energy_kwh` and `co2_kg` from the pipeline CSV
- No raw values are converted in the frontend
- `whatif.py` imports emission factors from `constants.py`
- Fallback mock data (when CSV not found) uses full Track B pipeline
- Uploaded document extractions are saved as normalized rows and merged by
  `data_loader.py`, so extracted data appears in the same tables/KPI flow as
  pipeline or mock data

### Mock Data Policy

Mock data is included intentionally to demonstrate the analytic side of the
product even when the evaluator does not provide private factory documents.
It exercises the same Track B normalization, emissions, anomaly, forecast, KPI,
and dashboard components as real data. When Phase A extraction output or a
dashboard document upload is present, those extracted records are persisted,
normalized, and displayed alongside the mock or pipeline records instead of
being treated as a separate demo-only path.

### Docker Runs Full Pipeline (Rule 4)

```bash
docker compose up
```
Starts: IoT server → Pipeline (mock or real data) → Dashboard

---

## 📐 Track B CO₂ Model

| Carrier | Supplier | Factor | Source |
|---------|----------|--------|--------|
| electricity | STEG | 0.499 kg CO₂/kWh | IEA Emissions Factors 2024, Tunisia |
| electricity | self_trigen | **0** kg CO₂/kWh | Anti-double-count (gas row carries it) |
| natural_gas | any | 0.202 kg CO₂/kWh | IPCC 2006 GL Vol.2 Table 1.4 |
| heat / cooling | — | 0 kg CO₂/kWh | Upstream in gas input row |

---

## ⚠️ Phase A Notes

In this integrated codebase, Phase A uses:
1. **Direct Excel parsing** via `openpyxl` for tri-generation reports
2. **Claude API** for PDF/image invoice extraction

There are no live Mistral OCR or Gemini API calls in this repository. The
`gemini_extraction_output.json` filename is kept only for compatibility with
the earlier Phase A adapter contract.

When Phase A output is ready:
1. Place `gemini_extraction_output.json` in the `data/` directory
2. The pipeline auto-detects and converts it via `phase_a_adapter.py`
3. If the output includes `energy_type`, the `adapt_track_a()` function
   auto-maps to `energy_carrier` + `supplier` (no manual changes needed)

Document uploads from the dashboard are also persisted:
- Raw upload extraction JSONL: `data/uploaded_extractions.jsonl`
- Normalized dashboard rows: `data/uploaded_normalized.csv`
- `dashboard/utils/data_loader.py` merges uploaded rows with `normalized.csv`
  so they appear next to pipeline or mock data in the Data Table.
