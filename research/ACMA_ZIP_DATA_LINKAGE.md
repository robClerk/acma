# ACMA ZIP Data Linkage Guide

## Scope
This document describes how data links across CSV files in `spectra_rrl.zip`, based on:
- The observed CSV schemas in your current ACMA ZIP.
- The linking logic implemented in `acma_backend.py`.

## CSV Inventory (Current ZIP)
Observed files:
- `site.csv`
- `device_details.csv`
- `licence.csv`
- `client.csv`
- `antenna.csv`
- `antenna_pattern.csv`
- `antenna_polarity.csv`
- `class_of_station.csv`
- `licence_service.csv`
- `licence_subservice.csv`
- `licence_status.csv`
- `licensing_area.csv`
- `access_area.csv`
- `auth_spectrum_area.csv`
- `auth_spectrum_freq.csv`
- `nature_of_service.csv`
- `satellite.csv`
- `client_type.csv`
- `fee_status.csv`
- `industry_cat.csv`
- `bsl.csv`
- `bsl_area.csv`
- `applic_text_block.csv`
- `reports_text_block.csv`

## Core Link Keys
The most important keys for network analysis are:
- `SITE_ID`
- `LICENCE_NO`
- `CLIENT_NO`
- `ANTENNA_ID`
- `SV_ID` / `SS_ID`
- `CLASS_OF_STATION_CODE`
- `LICENSING_AREA_ID`

## Practical Join Map
Primary operational joins:

| From | To | Join | Notes |
|---|---|---|---|
| `device_details` | `site` | `device_details.SITE_ID = site.SITE_ID` | Core site/equipment join. |
| `device_details` | `licence` | `device_details.LICENCE_NO = licence.LICENCE_NO` | Core equipment/licence join. |
| `licence` | `client` | `licence.CLIENT_NO = client.CLIENT_NO` | Licence owner/licensee lookup. |
| `device_details` | `antenna` | `device_details.ANTENNA_ID = antenna.ANTENNA_ID` | Antenna engineering properties. |
| `antenna_pattern` | `antenna` | `antenna_pattern.ANTENNA_ID = antenna.ANTENNA_ID` | Pattern points per antenna. |
| `device_details` | `licence_service` | `device_details.SV_ID = licence_service.SV_ID` | Service grouping. |
| `device_details` | `licence_subservice` | `device_details.SS_ID = licence_subservice.SS_ID` | Subservice grouping. |
| `licence` | `licence_service` | `licence.SV_ID = licence_service.SV_ID` | Service by licence. |
| `licence` | `licence_subservice` | `licence.SS_ID = licence_subservice.SS_ID` | Subservice by licence. |
| `device_details` | `class_of_station` | `device_details.CLASS_OF_STATION_CODE = class_of_station.CODE` | Station class meaning. |
| `site` | `licensing_area` | `site.LICENSING_AREA_ID = licensing_area.LICENSING_AREA_ID` | Site regulatory area. |
| `licence` | `licence_status` | `licence.STATUS = licence_status.STATUS` | Status text normalization. |
| `client` | `client_type` | `client.CLIENT_TYPE_ID = client_type.TYPE_ID` | Client type metadata. |
| `client` | `fee_status` | `client.FEE_STATUS_ID = fee_status.FEE_STATUS_ID` | Fee status metadata. |
| `client` | `industry_cat` | `client.CAT_ID = industry_cat.CAT_ID` | Industry categorization. |
| `licence` | `bsl` | `licence.BSL_NO = bsl.BSL_NO` | Broadcasting/service links where relevant. |

Spectrum-area and other optional joins:
- `auth_spectrum_area.LICENCE_NO = licence.LICENCE_NO`
- `auth_spectrum_freq.LICENCE_NO = licence.LICENCE_NO`
- `auth_spectrum_area.AREA_CODE = bsl_area.AREA_CODE`
- `auth_spectrum_freq.AREA_CODE = bsl_area.AREA_CODE`
- `device_details.SA_ID = satellite.SA_ID`
- `device_details.NATURE_OF_SERVICE_ID = nature_of_service.CODE`

## Mermaid ER Diagram
```mermaid
erDiagram
    SITE ||--o{ DEVICE_DETAILS : "SITE_ID"
    LICENCE ||--o{ DEVICE_DETAILS : "LICENCE_NO"
    CLIENT ||--o{ LICENCE : "CLIENT_NO"

    ANTENNA ||--o{ DEVICE_DETAILS : "ANTENNA_ID"
    ANTENNA ||--o{ ANTENNA_PATTERN : "ANTENNA_ID"
    ANTENNA_POLARITY ||--o{ DEVICE_DETAILS : "POLARISATION"

    LICENCE_SERVICE ||--o{ LICENCE : "SV_ID"
    LICENCE_SUBSERVICE ||--o{ LICENCE : "SS_ID"
    LICENCE_SERVICE ||--o{ DEVICE_DETAILS : "SV_ID"
    LICENCE_SUBSERVICE ||--o{ DEVICE_DETAILS : "SS_ID"

    CLASS_OF_STATION ||--o{ DEVICE_DETAILS : "CLASS_OF_STATION_CODE"
    LICENSING_AREA ||--o{ SITE : "LICENSING_AREA_ID"
    LICENCE_STATUS ||--o{ LICENCE : "STATUS"

    CLIENT_TYPE ||--o{ CLIENT : "CLIENT_TYPE_ID"
    FEE_STATUS ||--o{ CLIENT : "FEE_STATUS_ID"
    INDUSTRY_CAT ||--o{ CLIENT : "CAT_ID"

    LICENCE ||--o{ AUTH_SPECTRUM_AREA : "LICENCE_NO"
    LICENCE ||--o{ AUTH_SPECTRUM_FREQ : "LICENCE_NO"
    BSL_AREA ||--o{ AUTH_SPECTRUM_AREA : "AREA_CODE"
    BSL_AREA ||--o{ AUTH_SPECTRUM_FREQ : "AREA_CODE"

    SATELLITE ||--o{ DEVICE_DETAILS : "SA_ID"
    NATURE_OF_SERVICE ||--o{ DEVICE_DETAILS : "NATURE_OF_SERVICE_ID"
```

## How This Project Derives Site-Client and Link Relationships
ACMA data does not provide a canonical physical path table. In this app, links are inferred.

### Step 1: Derive site/licence pairs from devices
- From `device_details`, take `(SITE_ID, LICENCE_NO)` for filtered sites.

### Step 2: Attach client from licence
- Join those licence numbers into `licence` to get `CLIENT_NO`.
- This produces derived table `site_clients` with:
  - `SITE_ID`
  - `LICENCE_NO`
  - `CLIENT_NO`

### Step 3: Infer physical link candidates
- Group `site_clients` by `LICENCE_NO`.
- If exactly two unique sites exist for a licence, infer candidate A-B link.
- If fewer or more than two sites, mark ambiguous/unresolved.

### Mermaid Dataflow (Implemented Pipeline)
```mermaid
flowchart TD
    A[device_details.csv] -->|SITE_ID, LICENCE_NO| B[site_licence pairs]
    C[licence.csv] -->|LICENCE_NO -> CLIENT_NO| D[licence-client lookup]
    B --> E[site_clients derived]
    D --> E
    E --> F[group by LICENCE_NO]
    F --> G{unique sites per licence}
    G -->|2| H[inferred link A-B]
    G -->|<2 or >2| I[ambiguous/unresolved]
    H --> J[ops_link_inferred]
    I --> K[ops_unresolved_queue]
```

## Import Behavior Important to Linkage
In this project, raw CSV filtering is site-centric:
- A CSV is only directly filtered/written if it has a detectable `SITE_ID` column.
- `licence.csv` and `client.csv` are then backfilled via derived relationships from `device_details`.
- This is why `site -> device_details -> licence -> client` is the primary reliable chain for this app.

## Join Reliability Notes
- `LICENCE_NO` and `SITE_ID` are typically robust for operational joins.
- `CLIENT_NO` can represent legal owner, not always operational network operator.
- `LICENCE_NO` may span:
  - one site (incomplete for path inference),
  - exactly two sites (clean PTP inference),
  - many sites (requires ambiguity handling).
- Some IDs in `device_details` are optional/specialized (`SA_ID`, `NATURE_OF_SERVICE_ID`, `AREA_AREA_ID`, `AP_ID`) and depend on licence/service type.

## Recommended SQL Join Starting Point
For operational network analysis:
```sql
SELECT
  d.SDD_ID,
  d.SITE_ID,
  s.NAME AS site_name,
  d.LICENCE_NO,
  l.LICENCE_TYPE_NAME,
  l.LICENCE_CATEGORY_NAME,
  l.CLIENT_NO,
  c.LICENCEE,
  d.FREQUENCY,
  d.BANDWIDTH,
  d.CLASS_OF_STATION_CODE
FROM device_details d
LEFT JOIN site s ON s.SITE_ID = d.SITE_ID
LEFT JOIN licence l ON l.LICENCE_NO = d.LICENCE_NO
LEFT JOIN client c ON c.CLIENT_NO = l.CLIENT_NO;
```
