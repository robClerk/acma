# ACMA Extract Manager

## What This App Is
`ACMA Extract Manager` is a local-first Qt application for importing, enriching, classifying, and reviewing ACMA radiocommunications data with a focus on practical network operations workflows.

It is designed for users who need to:
- Run controlled, manual imports of ACMA data.
- Filter ACMA data to an operational region (state-first, default `TAS`).
- Build and review inferred relationships between sites, clients, licences, devices, and links.
- Inspect link-level engineering context and microwave risk signals.
- Analyse radio usage classifications and cross-table relationships in one place.

The app runs fully on local SQLite and does not require a remote database.

## Documentation Map
- Product direction and success criteria: `NORTHSTAR.md`
- ACMA ZIP linkage and join strategy: `research/ACMA_ZIP_DATA_LINKAGE.md`
- Mobile operator review and classifier context: `research/MOBILE_OPERATOR_SPECTRUM_REVIEW.md`
- Microwave >5 GHz review and band classes: `research/MICROWAVE_ABOVE_5GHZ_REVIEW.md`

## Code Structure
- `main.py`: launcher entrypoint (`python main.py`).
- `acma_gui.py`: main Qt window and startup orchestration.
- `acma_gui_process.py`: import/process tab and worker-thread orchestration.
- `acma_gui_data_tabs.py`: data tabs (`Sites`, `Clients`, `Licences`, `Devices`, `Classification`, `Mobile`, `Links`, `Microwave`, `Reconciliation`).
- `acma_gui_map.py`: local map tab and rendering/filter controls.
- `qt_compat.py`: Qt compatibility layer.
- `acma_backend.py`: import pipeline, SQLite persistence, enrichment, and ops-table builds.
- `acma_radio_classifier.py`: heuristic radio usage classifier and mobile technology profiling.
- `acma_constants.py`: shared constants and table names.

## Current Scope (Delivered)
- GUI-only workflow (command-line processing path removed).
- User-initiated manual import process.
- Local SQLite persistence of raw filtered ACMA tables and enriched `ops_*` tables.
- Compatibility metadata persisted in DB (`ops_app_meta`) for app/data/classifier version checks.
- State-based filtering with default `TAS`.
- TAS startup clipping behavior to remove far-south outliers during initial import.
- Automatic load of existing SQLite DB on startup (if present).
- SQLite integrity check on startup with warning dialog on detected issues.
- Startup compatibility gate that blocks non-`Process` tabs when DB metadata is stale/missing.
- In-process interaction gate that blocks non-`Process` tabs while an import/enrichment run is active.
- Classification-aware workflows with class/family/subclass outputs.
- Case-insensitive SQLite column-collision handling in device classification outputs.
- Local map tab with no required web JS framework dependency.
- Prefix-isolated SQLite table targeting for cleanup/table-selection operations.

## Startup Behavior
The app now prioritizes user feedback during startup:
- Splash screen appears immediately with live startup messages.
- Existing-DB warmup shows a progress dialog while views are refreshed.
- Each refresh step is logged in `Process` tab logs (sites, clients, licences, devices, classification, mobile, links, microwave, reconciliation, map).
- If DB compatibility metadata/version does not match this app build, non-`Process` tabs are disabled until you rerun import/classification.
- Compatibility checks include data compatibility version and classifier version alignment.

This does not always reduce total startup time, but it removes the "app appears frozen" experience.

## Installation
Create and activate a virtual environment, then install dependencies:

```bash
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Optional geospatial tooling for higher-quality map assets:

```bash
pip install -r requirements-geo.txt
```

## Run
```bash
python main.py
```

## Core Workflow
1. Open `Process` tab.
2. Set ZIP directory (ACMA ZIP cache/download location).
3. Set SQLite directory.
4. Confirm state filter (default `TAS`).
5. Optionally provide internal site/link reference CSVs.
6. Run `Download + Filter + Save to DB`.
7. Review import stats and spectra file metadata.
8. Move through operational tabs for analysis and export.

During step 6, non-`Process` tabs are intentionally disabled until the run finishes (success or failure).

## Tabs Overview
### Process
- Controls ACMA download/filter/save operations.
- Shows import statistics (table row counts and metadata).
- Performs freshness checks (`ETag`/`Last-Modified` + local metadata) to avoid unnecessary re-downloads.
- Process log lines are timestamped and tagged with level/source for debugging.
- A rolling program log is written to `acma_program.log` in the selected SQLite directory.

### Sites
- Raw site view filtered by site id/name/state/postcode.
- RHS panel shows inferred site intelligence from `ops_site_intel`.

### Clients
- Raw client table view plus inferred client intelligence on RHS.
- Aggregates inferred site/link/licence/device counts and risk counters.

### Licences
- Licence status view with mapping and expiry filters.
- RHS panel highlights inferred client linkage and expiry context.

### Devices
- Device status view with filters for:
  - licence
  - site
  - client
  - usage class
  - usage family
  - usage subclass
- Usage options are dynamically populated from loaded data.
- RHS panel shows selected-device inferred detail fields.

### Classification
- New relationship-centric view over `ops_radio_classification` and related tables.
- Grouped rows by site/client/classification.
- RHS shows:
  - selected row classification summary
  - related licences table
  - related links table
- Enables faster triage of classification outputs against operational entities.

### Mobile
- Mobile-focused site/operator aggregation and filtering.
- Shows inferred operator group, band mix, generation/layer hints, and sector indicators.

### Links
- Inferred link candidates (`ops_link_inferred`) with mapping confidence and status filters.
- RHS details help understand mapping quality and ambiguity.

### Microwave
- >5 GHz link operations view (`ops_link_fact` + `ops_link_licence`).
- Filters for site/client/state/band-class/risk/mapping/min frequency.
- Selecting a link displays all associated licences.

### Reconciliation
- Queue view for unresolved/ambiguous inference issues.
- Intended to support mapping lifecycle and data-quality workflows.

### Map
- Local Qt-rendered map workflow.
- Supports pan/zoom/fit-all, filters, and overlay toggles.
- Footer displays live stats (zoom, center/cursor coordinates, LOD status).

## Data Model Summary
The app maintains separation between raw imported tables and enriched operational tables.

### Raw Tables (`acma_*`)
Common imported tables include:
- `acma_site`
- `acma_device_details`
- `acma_licence`
- `acma_clients`
- `acma_site_clients` (derived linkage table)

### Enriched Tables (`ops_*`)
- `ops_site_ref`
- `ops_link_ref`
- `ops_site_reconcile`
- `ops_link_inferred`
- `ops_licence_status`
- `ops_device_status`
- `ops_radio_classification`
- `ops_link_fact`
- `ops_link_licence`
- `ops_site_intel`
- `ops_unresolved_queue`
- `ops_app_meta` (app/data/classifier compatibility metadata)

`ops_app_meta` stores version keys used by startup gating:
- `app_version`
- `data_compat_version`
- `classifier_version`
- `table_prefix`
- `updated_at_utc`

## Classification Model (Current)
The classifier is heuristic and explainable. It combines:
- frequency
- bandwidth
- emission designator
- station class
- licence type/category
- service/subservice IDs
- satellite indicators
- client/operator context

### Usage Classes
- `microwave_link`
- `p2p_low_capacity_data`
- `point_to_multipoint_data`
- `mobile_3g_4g_5g`
- `broadcast_service`
- `satellite_space`
- `other_or_unknown`

### Higher-Level Outputs
Each classified row also carries:
- `radio_usage_family` (for example `fixed`, `mobile`, `broadcast`, `satellite`, `other`)
- `radio_usage_subclass` (for example `fixed_point_to_point`, `public_mobile_ran`, `satellite_earth_or_space`)

### Bandwidth/Emission Normalization
Bandwidth normalization now uses emission context when available.
This handles mixed-unit rows (for example values that are effectively kHz-coded while emission indicates MHz-scale carriers).
Diagnostic columns are persisted:
- `bandwidth_norm_source`
- `emission_bandwidth_mhz`
- `bandwidth_emission_relative_error`

## Link Engineering and Risk Enrichment
`ops_link_fact` and `ops_link_licence` store engineering summaries and risk indicators, including:
- path length and bearings
- endpoint elevations/height delta
- tx/rx/channel counts
- frequency and bandwidth sets
- polarization summary
- estimated FSPL and margin flags (where inputs are present)
- microwave band class/profile above 5 GHz
- mapping confidence and renewal risk

## Import and Freshness Mechanics
The import pipeline supports:
- reuse of existing ZIP when current
- remote freshness checks using headers and metadata
- forced refresh when requested
- metadata persistence for reproducibility and audit

No intermediate filtered CSV export is produced for import output; filtered data goes directly to SQLite.

## Local Map Assets (Optional)
### High-Resolution Vector Outline LODs
Build/update:

```bash
python scripts/build_outline_lods.py
```

Output:
- `data/australia_outline_lods.json`

### Styled Bitmap LOD Backgrounds
Build:

```bash
python scripts/build_bitmap_tiles.py
```

Output:
- `data/local_map_bitmap_lods/lod_low.png`
- `data/local_map_bitmap_lods/lod_medium.png`
- `data/local_map_bitmap_lods/lod_high.png`
- `data/local_map_bitmap_lods/metadata.json`

Offline fallback mode:

```bash
python scripts/build_bitmap_tiles.py --skip-optional-layers
```

Relief/terrain shading:

```bash
python scripts/build_bitmap_tiles.py --enable-relief --relief-strength 0.32
```

## Testing
Run full test suite in the project venv:

```bash
venv\Scripts\python.exe -m unittest discover -s tests
```

Current suite covers:
- backend enrichment flows
- classifier normalization and class decisions
- context propagation (service/subservice to classifier)
- outline/map data helpers
- prefix-isolation behavior for SQLite table cleanup and device-table selection

## Troubleshooting
### App appears slow on startup
- Startup now shows a splash screen and warmup progress dialog.
- Large SQLite files and first-time tab population can still take time.

### `ModuleNotFoundError: requests`
- You are likely using a Python interpreter outside the project venv.
- Use `venv\Scripts\python.exe`.

### Large map bitmaps fail to load
- Reduce bitmap generation scale (`--resolution-scale 1.0`).
- Keep high LOD assets within your machine/GPU limits.

### Data looks stale
- Re-run import with force download enabled.
- Verify spectra metadata in `Process` tab logs and stats.
- Review `acma_program.log` in the configured SQLite directory for timestamped startup/load traces.

### Tabs are disabled after startup
- This indicates the DB compatibility gate is active.
- Re-run `Download + Filter + Save to DB` from the `Process` tab to rebuild `ops_*` tables and `ops_app_meta`.
- Check `Process` logs for `DB COMPAT ERROR` entries (including classifier/data version mismatch).

### Tabs are disabled while processing
- This is expected behavior while a run is active.
- Non-`Process` tabs are re-enabled automatically when the run completes or fails.

### `duplicate column name: nature_of_service_id`
- This was caused by case-variant source columns colliding in SQLite (`NATURE_OF_SERVICE_ID` vs `nature_of_service_id`).
- The pipeline now normalizes/removes case-variant duplicates during device classification.
- If you still see this, run a fresh import using the current app build and share the log excerpt.

## Operational Guardrails
- Manual import remains the user control point.
- No hidden background ingestion.
- No remote DB dependency.
- Raw and enriched schemas remain logically separated (`acma_*` vs `ops_*`).

## Non-Goals
- Postgres or other remote DB backends.
- Automatic scheduled imports.
- ACMA import output as intermediate filtered CSV artifacts.
