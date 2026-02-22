# Microwave (>5 GHz) Spectrum Review (AU) + ACMA Dataset Characteristics

## Scope
This document mirrors the mobile review, but for fixed microwave links above 5 GHz, with focus on:
- ACMA licensing/coordination framework,
- practical band usage characteristics,
- what can be inferred from the ACMA RRL dataset used by this app.

## Internet Review Sources
Primary references (official ACMA pages/publications):
- Fixed links overview  
  https://www.acma.gov.au/fixed-links
- Fixed links: licence options and assignment  
  https://www.acma.gov.au/fixed-links-how-to-get-licence
- RALI FX framework (fixed services assignment)  
  https://www.acma.gov.au/rali
- RALI FX 3 (includes 6 GHz point-to-point requirements context)  
  https://www.acma.gov.au/publications/2021-10/radiocommunications-assignment-and-licensing-instruction-fixed-services-frequency-assignment-requirements-part-b-2-ghz-point-point-links-rali-fx-3
- RALI FX 17 (17.7 GHz links)  
  https://www.acma.gov.au/publications/2022-09/radiocommunications-assignment-and-licensing-instruction-fixed-services-frequency-assignment-requirements-part-b-177-ghz-point-point-links-rali-fx-17
- RALI FX 19 (21.2 GHz links)  
  https://www.acma.gov.au/publications/2022-09/radiocommunications-assignment-and-licensing-instruction-fixed-services-frequency-assignment-requirements-part-b-212-ghz-point-point-links-rali-fx-19
- RALI FX 24 (31 GHz links)  
  https://www.acma.gov.au/publications/2022-09/radiocommunications-assignment-and-licensing-instruction-fixed-services-frequency-assignment-requirements-part-b-31-ghz-point-point-links-rali-fx-24

## Regulatory/Technical Characteristics (Above 5 GHz)
1. ACMA treats fixed links as coordinated assignments under RALI FX guidance, with band-specific requirements and planning assumptions.
2. Above 5 GHz, usage tends to segment by path economics and rain-fade tolerance:
- ~6-8 GHz: longer-path, more robust propagation.
- ~10-15 GHz: high-volume mainstream backhaul.
- ~18-23 GHz: higher-capacity, shorter to medium paths.
- ~26/32/38 GHz: dense urban/short-haul capacity.
- ~71-86 GHz (E-band): very high capacity, typically short links with stricter propagation constraints.
3. Practical planning dimensions in this range are not just frequency:
- channel bandwidth,
- polarisation reuse,
- antenna gain/beamwidth,
- path length/climate margin,
- interference coordination.

## ACMA Dataset Characteristics (This App Context)
Dataset snapshot context:
- ACMA source ZIP last-modified: **February 21, 2026** (from local metadata in `acma_subset/raw/metadata.json`).
- App subset state: `TAS`.

Observed >5 GHz fixed-device characteristics (from local SQLite analysis):
1. Dominant buckets by row volume are:
- `10-15 GHz`,
- `6-8 GHz`,
- `18-23 GHz`.
2. `71-86 GHz` appears but at much lower volume.
3. In this subset, large/operator-like entities in >5 GHz fixed records include:
- Telstra-labelled transport entries,
- Vodafone/TPG-labelled entries,
- Optus-labelled entries,
plus utility/government/network operators (e.g., TasNetworks, TasGRN, councils, NBN-related entities).

Implication for inference:
- Client identity strongly helps operator profiling, but naming varies (`LICENCEE`, `TRADING_NAME`, special-purpose legal entities).
- Frequency alone does not encode service intent; pairing with licence type/category and link geometry improves confidence.

## Classification Expansion Implemented
The app now classifies link-level microwave bands in `ops_link_fact` and `ops_link_licence`:
- `mw_above_5ghz`
- `mw_band_nominal_ghz`
- `mw_band_class`
- `mw_band_profile`
- `mw_classification_confidence`

Band classes used:
- `6_8ghz_long_haul`
- `10_15ghz_mid_band`
- `18_23ghz_high_capacity`
- `26ghz_dense_capacity`
- `32_38ghz_short_haul`
- `70_80ghz_eband`
- fallback classes for non/other ranges

## New Microwave Tab Implemented
A dedicated `Microwave` tab was added for >5 GHz link operations:
- Data source: `ops_link_fact` + `ops_link_licence`.
- Filters:
  - site text,
  - client text,
  - state text (endpoint states),
  - microwave band class,
  - renewal risk,
  - mapping status,
  - minimum frequency (GHz).
- Selection behavior:
  - selecting a link shows detailed link characteristics on the RHS,
  - **all associated licences for that link** are shown in an associated-licence table.

This gives a direct operational view of multi-licence paths and their renewal/mapping context.
