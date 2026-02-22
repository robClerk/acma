# ACMA Extract Manager North Star

## Mission
Deliver a trusted, local-first telecommunications operations console that turns ACMA licensing records into actionable engineering intelligence for microwave, mobile, fixed, broadcast, and satellite decision-making.

The system must let an operator:
1. Run a controlled import.
2. Understand what the data means.
3. Resolve ambiguity.
4. Prioritize risk.
5. Export operational actions.

## Why This Product Exists
Raw ACMA datasets are authoritative but operationally fragmented. Critical workflows usually require joining multiple files and manually interpreting context. This creates delays, inconsistency, and hidden risk.

The product exists to bridge that gap by combining:
- deterministic ingest and filtering,
- explainable inference and classification,
- relationship-centric analysis,
- map and table workflows,
- reproducible local storage.

## Product Positioning
This is not a generic BI dashboard and not a replacement for full RF planning platforms. It is an operational intelligence layer focused on ACMA-backed evidence and practical workflow speed.

## Guiding Principles
1. Local-first reliability.
2. Manual, user-controlled imports.
3. Explainable inference over opaque scoring.
4. Relationship-first UX (site-client-licence-device-link).
5. Risk visibility over raw volume.
6. Traceability for every important derived field.
7. Telecom-domain correctness ahead of cosmetic complexity.

## Core Users and Primary Jobs
### Telecom Operations Engineer
- Verify what is deployed at a site.
- Understand link characteristics and risk.
- Prepare renewal and remediation actions.

### Spectrum/Compliance Analyst
- Track expiry windows and ownership linkage.
- Resolve mapping uncertainty.
- Produce auditable extracts.

### Network Planning Engineer
- Review topology and site criticality.
- Correlate classification outputs with network intent.
- Identify congestion/co-channel patterns.

### Program/Asset Manager
- Convert technical risk into prioritised action lists.
- Track backlog and data quality trends.

## Jobs-To-Be-Done Outcomes
1. "When I import, I can trust freshness and integrity checks."
2. "When I select a row, I can explain why it is classified that way."
3. "When I inspect a site/link, I can see its operational context in one place."
4. "When risk is high, I can immediately see the affected objects and export actions."
5. "When data is ambiguous, I can find and resolve it quickly."

## Current Baseline (Delivered)
1. GUI-only local application with SQLite backend.
2. Manual ACMA import and state-based filtering (default TAS).
3. Startup existing-DB load plus integrity warning path.
4. Startup splash/progress feedback to avoid "frozen" appearance.
5. Enriched `ops_*` pipeline and core inference model.
6. Classification outputs including class/family/subclass.
7. Local map, table tabs, and right-hand inferred detail panes.
8. Dedicated classification relationships tab for cross-entity drilldown.
9. Processing gate that keeps operators on `Process` tab while import/enrichment is running.

## Capability Model
## A. Import and Data Foundation
### Required Capability
1. Deterministic import run with metadata and reproducibility.
2. Freshness and cache reuse strategy with override.
3. Domain integrity checks (file-level + semantic checks).
4. Clear run diagnostics visible to operators.
5. Versioned DB compatibility controls to prevent stale-schema/stale-classifier browsing.

### Target State
- Every import has a run identity.
- Every derived table can be traced to source run and classifier version.
- Startup can enforce a compatibility gate (non-process tabs locked) until the current enrichment/classification build has been applied.
- During a running import/enrichment job, non-process tabs remain locked to prevent partial-state browsing.

## B. Relationship Intelligence
### Required Capability
1. Reliable joins from site to licence to client to device.
2. Robust inferred link model with confidence and status.
3. Explicit unresolved queue for ambiguous mappings.

### Target State
- Operators can navigate from any selected entity to all related entities in one interaction.

## C. Classification Intelligence
### Required Capability
1. Explainable, context-aware classifier.
2. Mixed-unit normalization support.
3. Service/subservice aware class decisions.
4. Family/subclass abstraction for workflow-level filtering.

### Target State
- Classification supports fixed (PtP/PtMP), mobile, broadcast, satellite, and unknown pathways with rationale fields.

## D. Link Intelligence
### Required Capability
1. Canonical per-path fact model.
2. Link-level engineering aggregates.
3. Renewal and mapping risk indicators.
4. Microwave >5 GHz band classes and filtering.

### Target State
- One-click path summary with linked licences and risk context.

## E. Site and Client Intelligence
### Required Capability
1. Site aggregate metrics (`ops_site_intel`) for topology and congestion context.
2. Client-level inferred summaries and risk counters.
3. Fast inferred ownership resolution at load time.

### Target State
- Site and client tabs support direct operational prioritisation, not only record browsing.

## F. UX and Interaction Model
### Required Capability
1. Fast filter/inspect loop for table workflows.
2. Relationship-centric drilldowns.
3. Visible startup/import progress for large local datasets.
4. Local map with practical controls and live status feedback.

### Target State
- An operator can move from import to risk-ranked action candidates without leaving the app.

## Classification Strategy (North Star)
### Design Constraints
1. Must be deterministic and inspectable.
2. Must tolerate ACMA schema variation.
3. Must account for Australian service context.
4. Must avoid overconfidence where signals conflict.

### Inputs of Record
- Frequency, bandwidth, emission designator.
- Licence type/category.
- Service ID / Subservice ID.
- Station class.
- Satellite indicators.
- Client/operator context.

### Output Contract
- `radio_usage_class`
- `radio_usage_family`
- `radio_usage_subclass`
- `radio_usage_confidence`
- rationale and rule-hit fields
- classifier source/version

### Quality Objective
- Maximise practical precision for operational classes while preserving explicit unknown paths when evidence is insufficient.

## Data Quality and Governance
1. Preserve separation between imported raw tables and enriched ops tables.
2. Preserve auditable metadata and rule/version identifiers.
3. Persist app/data/classifier compatibility metadata (`ops_app_meta`) with each successful enrichment run.
4. Build domain-quality checks for:
   - invalid geometry,
   - missing endpoint pairs,
   - impossible path metrics,
   - contradictory ownership mappings.
5. Keep unresolved/ambiguous records visible and queryable.
6. Defend against case-insensitive column collisions when writing to SQLite (for example source/derived field name variants).

## Performance Objectives
1. Startup should provide immediate feedback (splash + progress).
2. Core tab filtering should feel interactive on TAS-scale data.
3. Relationship drilldowns should not require recomputation-heavy operations on every click.
4. Heavier enrichment is acceptable during import; browsing should be optimized for read speed.

## UX Outcome Targets
1. Fewer context switches between tabs for relationship analysis.
2. Clear visibility of classification rationale and confidence.
3. Direct access to related licences/links from classification views.
4. Consistent RHS inferred detail pattern across operational tabs.

## Success Metrics
1. Time from app open to user confidence that startup is healthy.
2. Time from import completion to first usable action list.
3. Percentage of mapped vs ambiguous link relationships.
4. Share of records with explainable classification outputs.
5. Trend of high-risk unresolved queue age.
6. Interaction latency for common filter/query paths.

## Delivery Priorities
## Priority 1: Data Trust and Explainability
1. Extend integrity checks and run metadata visibility.
2. Strengthen relationship evidence display in UI.
3. Improve classifier conflict handling and rationale coverage.

## Priority 2: Operational Actionability
1. Composite risk scoring view combining expiry, mapping, and topology factors.
2. Better reconciliation lifecycle controls (resolve/approve/reopen).
3. Strong export presets for operations/compliance workflows.

## Priority 3: Domain Depth
1. Endpoint-level link model and richer radio-side attributes.
2. Deeper mobile and satellite specialization where evidence supports it.
3. Expanded network health overlays (congestion/interference indicators).

## Priority 4: Historical Intelligence
1. Import snapshot tracking and delta reporting.
2. Trend reporting on mapping confidence and risk movement.
3. Release-over-release KPI visibility for data quality.

## Scope Guardrails
1. Keep manual import as explicit operator action.
2. Keep local SQLite as default persistence model.
3. Avoid hidden background ingestion.
4. Preserve explainability as a hard requirement.

## Non-Goals
1. Replacing full RF design tools.
2. Building a cloud-native telemetry platform in this product line.
3. Automating regulatory decisions without operator review.
4. Prioritizing visual complexity over operational clarity.

## Risks to North Star Delivery
1. ACMA schema drift and inconsistent field quality.
2. Performance regressions from growing local datasets.
3. Overfitting classification to narrow operator patterns.
4. UI complexity expansion without interaction discipline.
5. Silent drift between app code and persisted enriched schema/classifier outputs.

## Risk Mitigations
1. Schema-tolerant ingestion and classifier input normalization.
2. Focused indexing and precomputed ops tables for hot paths.
3. Test-driven classifier changes with regression fixtures.
4. Task-centric tab design and progressive disclosure in detail panes.
5. Compatibility gate backed by `ops_app_meta` checks before tab access.
6. Prefix-isolated table targeting for SQLite maintenance operations (avoid cross-prefix table selection/deletion).

## Test and Quality Strategy
1. Keep classifier and backend tests as first-class release gates.
2. Add targeted regression tests for real-world mixed-unit and context-propagation cases.
3. Validate new features with deterministic in-memory SQLite fixtures.
4. Track test coverage around classification and relationship joins as critical domains.
5. Maintain regression tests for DB compatibility checks and case-variant column collision handling.
6. Maintain regression tests for DB table-prefix isolation in table-selection and table-drop logic.

## 12-Month Outcome Vision
By the end of the next cycle, the product should reliably deliver:
1. Trusted import and explainable enrichment.
2. Fast relationship-centric analysis across core entities.
3. Risk-ranked, exportable operational action lists.
4. Clear evidence trail from each action back to ACMA source context.

## Document Links
- Operator and implementation reference: `README.md`
- ACMA ZIP relationship model: `research/ACMA_ZIP_DATA_LINKAGE.md`
- Mobile context review: `research/MOBILE_OPERATOR_SPECTRUM_REVIEW.md`
- Microwave >5 GHz context review: `research/MICROWAVE_ABOVE_5GHZ_REVIEW.md`
