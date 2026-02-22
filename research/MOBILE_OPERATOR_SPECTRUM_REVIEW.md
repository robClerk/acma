# Mobile Operator Spectrum Review (Australia)

## Scope
This review summarises current Australian mobile spectrum licensing/usage signals and maps them to what can be inferred from the ACMA `spectra_rrl.zip` dataset.

Large operators considered:
- Telstra
- Optus
- TPG Telecom (Vodafone)

## Source Summary (Internet Review)
Primary sources reviewed:
- ACMA Mobile Broadband Strategy: 2024-2029  
  https://www.acma.gov.au/mobile-broadband-strategy-spectrum-outlook-2024-29
- ACMA 3.4 GHz auction summary/results (2018 allocation phase)  
  https://www.acma.gov.au/publications/2018-11/allocation-summary-radiocommunications-spectrum-auction-34-ghz-band
- ACMA 26 GHz auction summary/results (2021)  
  https://www.acma.gov.au/publications/2021-06/allocation-summary-radiocommunications-spectrum-auction-26-ghz-band
- ACMA 850/900 MHz auction outcome (published November 28, 2024)  
  https://www.acma.gov.au/articles/2024-11/900-mhz-band-spectrum-auction-outcome
- ACMA spectrum licences by frequency range (current periods/licensees)  
  https://www.acma.gov.au/radiocommunications-spectrum-licences-frequency-range-current-licence-periods-expiry-dates-and-licensees
- ACMA 3G network closure notice (published November 4, 2024)  
  https://www.acma.gov.au/articles/2024-11/3g-networks-have-been-switched

## Key Review Findings
1. Australian mobile spectrum strategy is now strongly multi-layered:
- Low band for coverage,
- Mid band for capacity (notably 3.4-3.7 GHz),
- High band/mmWave for hotspot-style throughput (26 GHz).

2. Recent ACMA outcomes show major-operator concentration in strategic bands:
- 26 GHz auction included Telstra, Optus, and TPG as successful bidders (2021 outcome summary).
- 850/900 MHz 2024 outcome allocated new rights to Telstra and Optus, with rights commencing July 1, 2025 (as published by ACMA).

3. 3G retirement changes interpretation of apparatus records:
- ACMA advises all Australian 3G networks were switched off by October 2024.
- In dataset interpretation, sub-1 GHz and 2.1 GHz narrow carriers can still appear but may represent legacy records, refarmed spectrum, or non-3G uses.

4. Operator holdings evolve over time:
- ACMA licensee-by-range tables indicate operator participation by band and licence period.
- Any classifier should be probabilistic and context-aware, not purely deterministic by frequency.

## How This Relates to ACMA `spectra_rrl.zip`
The dataset is rich but does not directly expose RAT labels like `LTE` or `NR` on every record.

Most useful fields for mobile inference:
- `device_details.FREQUENCY`
- `device_details.BANDWIDTH`
- `device_details.CLASS_OF_STATION_CODE`
- `device_details.SITE_ID`
- `device_details.LICENCE_NO`
- `licence.LICENCE_TYPE_NAME`
- `licence.LICENCE_CATEGORY_NAME`
- `licence.CLIENT_NO`
- `client.LICENCEE` / `client.TRADING_NAME`

Practical constraints:
- Apparatus records may not cleanly encode technology generation.
- Frequency alone is ambiguous due to refarming and DSS.
- Client identity and station class significantly improve confidence.

## Classifier Expansion Implemented
The app classifier now adds mobile-specific inference fields per device row:
- `mobile_operator_guess`
- `mobile_band_label`
- `mobile_generation_guess`
- `mobile_layer_profile`
- `mobile_duplex_mode`
- `mobile_tech_confidence`
- `mobile_tech_rationale`

Logic combines:
- Frequency + bandwidth normalization and band mapping.
- Licence type/category context.
- Station class context (`FB`, `FC`, `ML`, etc.).
- Inferred client/operator identity.
- Equipment text hints (`LTE`, `NR`, `5G`).

Generation inference behavior:
- Strong 5G indicators for `n78`/`n258` style ranges and high-bandwidth mid/high-band carriers.
- `4G_LTE_or_5G_DSS` style output for overlapping low/mid bands where DSS/refarm ambiguity is expected.
- `3G_UMTS_or_legacy` output only in limited narrowband + legacy-range contexts.

## New Mobile Tab Implemented
A new `Mobile` tab is added to the GUI with per-site, per-operator aggregation:
- Site/operator row model.
- Band mix, tech mix, carrier count, sector count.
- NR/LTE/legacy carrier counts.
- Max bandwidth and site coordinates.
- RHS detail pane with sector-level breakdown:
  - Sector azimuth buckets,
  - Sector band mix,
  - Sector technology mix,
  - Sector carrier counts.

Filters include:
- Operator,
- Technology (`5G`/`4G`/`3G`/`Unknown`),
- State,
- Client,
- Band text,
- Site/name text.

## Recommended Next Improvements
1. Add a time-aware ruleset keyed by licence commencement/expiry windows to better reflect refarming periods.
2. Add optional operator-specific spectrum plans as external config to tune generation confidence.
3. Add map overlay mode for mobile sectors (site-sector fan plots by azimuth/band/tech).
