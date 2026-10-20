# Data Sentinel — Project Development Plan

## 1. Project summary

Build a Python application that profiles tabular data, detects common quality issues and unusual values, assigns an explainable quality score, and presents findings through a dashboard, downloadable report, and API.

**Primary users:** data analysts, data engineers, and teams that receive or prepare CSV, Excel, or database extracts.

**Core user outcome:** a user can provide a dataset and quickly understand what looks wrong, where it occurs, how serious it is, and what to investigate next.

## 2. Product goals and boundaries

### Initial goals

- Accept CSV and Excel uploads; support PostgreSQL as the first database source.
- Profile columns, types, null rates, distinct counts, distributions, and basic statistics.
- Identify missing values, duplicate rows, schema/type inconsistencies, invalid values, and statistical outliers.
- Show an overall quality score and per-check results with evidence and affected rows/columns.
- Let users download a report and query scan results through an API.
- Keep analysis reproducible, safe for untrusted files, and useful without machine learning.

### Defer until the core workflow is reliable

- Broad connector support for many databases and cloud warehouses.
- Automatic correction or mutation of source data.
- Complex time-series, multivariate, or deep-learning anomaly models.
- User management, multi-tenant hosting, and enterprise governance features.

## 3. Product decisions to make early

1. **Deployment:** local/self-hosted tool first is the simplest MVP; design configuration so a hosted deployment can follow.
2. **Data retention:** default to processing uploaded files in memory or temporary storage and deleting them after a scan; persist scan metadata and findings only when configured.
3. **Quality score:** expose the formula and individual checks. A single score must never hide the underlying failures.
4. **Anomaly meaning:** distinguish rule-based quality failures from unusual-but-possibly-valid observations. Label findings with severity, confidence, and rationale.
5. **Scale target:** set a clear maximum upload size and row count for the MVP; use chunked reads or database-side sampling for larger sources.

## 4. Proposed architecture

```text
CSV / Excel / PostgreSQL
          │
          ▼
Source adapters ──► canonical table + schema metadata
          │
          ▼
Profiler ──► deterministic quality checks ──► anomaly detectors
          │                                      │
          └──────────── findings + metrics ◄────┘
                             │
                 scoring + report serialization
                     ┌───────┴────────┐
                     ▼                ▼
              FastAPI service    Streamlit dashboard
                     │                │
                     └───────┬────────┘
                             ▼
                    PostgreSQL metadata store
```

**Recommended stack:** Python, Pandas (or Polars if benchmarks justify it), SQLAlchemy, Pydantic, FastAPI, Streamlit, PostgreSQL, scikit-learn for optional detectors, pytest for verification, and Docker for repeatable deployment.

Keep analysis logic independent of the dashboard and API. Both interfaces should call the same scan services and consume the same versioned result schema.

## 5. Functional requirements

### Input and profiling

- Upload CSV and Excel; select a sheet for workbooks.
- Configure delimiter, encoding, header row, and optional date parsing when automatic detection fails.
- Connect to PostgreSQL using secrets supplied through environment variables or a secrets manager, never stored in source code.
- Record source name, scan time, row/column counts, inferred schema, and analysis configuration.

### Checks and detections

- **Completeness:** null/blank counts and rates by column; optional required-column rules.
- **Uniqueness:** exact duplicate rows; duplicate values for columns declared unique or chosen as candidate keys.
- **Validity:** type coercion failures, configured ranges, regex/pattern rules, and allowed-value checks.
- **Consistency:** schema/type drift relative to a saved baseline; inconsistent formats within a column.
- **Outliers:** robust univariate checks such as IQR or median absolute deviation, with method and threshold visible.
- **Pattern anomalies:** optional Isolation Forest or similar detector for numeric feature combinations, behind an explicit opt-in and minimum-data safeguards.
- **Explainability:** each finding includes a check ID, severity, metric, threshold or baseline, affected columns, sample row identifiers, and human-readable explanation.

### Results and reporting

- Summary score plus category scores and counts by severity.
- Findings table with filters, column-level profile, and representative examples.
- Downloadable CSV/JSON report in MVP; PDF can follow if users need it.
- API endpoints to create a scan, retrieve scan status/results, and fetch report data.
- Dashboard scan history when metadata persistence is enabled.

## 6. Data model (initial)

- **Scan:** ID, source type/name, timestamps, status, row count, schema fingerprint, config, result version.
- **ColumnProfile:** scan ID, column name, inferred type, null count/rate, distinct count, summary statistics, optional distribution summary.
- **Finding:** scan ID, check ID, category, severity, score impact, column(s), metric, expected/threshold/baseline, count, sample references, explanation.
- **Rule/Baseline (later MVP increment):** dataset key, version, schema, required columns, uniqueness/range/pattern rules, created/updated timestamps.

Avoid storing full uploaded rows by default. Store small, configurable samples of offending values only when appropriate, with redaction controls for sensitive fields.

## 7. Quality score and severity approach

Start with transparent rule aggregation. For each applicable check, compute a normalized pass rate or penalty. Aggregate category results using documented weights, then map to a 0–100 score. Exclude checks that do not apply rather than treating them as passes. Show coverage (how many checks ran) beside the score.

Suggested severity levels: **critical**, **high**, **medium**, **low**, and **info**. Severity reflects likely impact; anomaly status alone should not imply an error. Allow users to tune thresholds later, while preserving defaults in the scan record.

## 8. Delivery phases and milestones

### Phase 0 — Requirements and design (1 week)

- Confirm target users, local versus hosted deployment, data retention, expected dataset sizes, and first database target.
- Write example user journeys and acceptance criteria.
- Define result JSON schema, severity definitions, scoring rules, and threat model for file/database inputs.
- **Exit:** scope and MVP acceptance criteria approved; representative sample datasets identified.

### Phase 1 — Analysis core (1–2 weeks)

- Create package structure, typed configuration, canonical table abstraction, and source adapter interface.
- Implement CSV/Excel loading, schema inference, profiling, null checks, duplicate checks, type issues, and basic outlier checks.
- Serialize stable scan results and generate a simple JSON/CSV report.
- **Exit:** a command-line scan produces repeatable results for clean and deliberately corrupted sample datasets.

### Phase 2 — API and persistence (1–2 weeks)

- Build FastAPI endpoints for scan creation, status, result retrieval, and report export.
- Add PostgreSQL metadata persistence through migrations; add PostgreSQL source adapter with read-only credentials and query safeguards.
- Add request validation, size limits, authentication decision, structured logs, and API documentation.
- **Exit:** scans can be submitted and retrieved through the API, with metadata persistence and documented limits.

### Phase 3 — Dashboard (1–2 weeks)

- Build Streamlit upload/connect flow, scan progress, score summary, profile views, findings filters, and download buttons.
- Add useful empty/error states and show why a finding was triggered.
- **Exit:** a non-technical analyst can scan a file and interpret/download findings without using the API directly.

### Phase 4 — Baselines and learned patterns (1–2 weeks)

- Save schema and metric baselines by dataset identity; detect drift between scans.
- Add optional Isolation Forest on selected numeric columns, with minimum sample requirements and clear explanation that results need review.
- Evaluate detector precision and false-positive rates against labeled/curated examples.
- **Exit:** baseline drift is reproducible; learned detector is opt-in and measured against a validation set.

### Phase 5 — Hardening and release (1 week)

- Package with Docker Compose, environment-based configuration, database migrations, health checks, and deployment documentation.
- Add operational metrics, log redaction, retention cleanup, backup guidance, and resource limits.
- Run acceptance checks, security review of upload/database paths, and usability review with sample datasets.
- **Exit:** documented deployment can be installed from a clean environment and completes the acceptance workflow.

**Indicative MVP duration:** 6–9 weeks for one experienced developer, depending on database integration, UX polish, and deployment requirements. Validate this estimate after Phase 0.

## 9. Suggested repository structure

```text
data-sentinel/
├── app/
│   ├── api/              # FastAPI routes and request/response models
│   ├── dashboard/        # Streamlit UI
│   ├── sources/          # CSV, Excel, PostgreSQL adapters
│   ├── profiling/        # Metrics and schema inference
│   ├── checks/            # Deterministic rules and anomaly detectors
│   ├── scoring/           # Quality score calculation
│   ├── reports/           # JSON/CSV export
│   ├── storage/           # Repositories and database models
│   └── config.py
├── migrations/
├── examples/              # Synthetic clean and flawed datasets
├── docs/
├── Dockerfile
├── compose.yaml
├── pyproject.toml
└── README.md
```

## 10. Acceptance criteria for the first usable release

- A user can upload a CSV or Excel file and complete a scan within the configured size limits.
- The scan reports rows/columns, inferred types, null rates, duplicate rows, type/validity problems, and univariate outliers.
- Every finding includes evidence and a plain-language explanation; users can inspect examples without exposing the full dataset.
- The score is deterministic for the same data and configuration, and category results remain visible.
- The user can download a machine-readable report and access equivalent results through the API.
- Malformed, oversized, or unsupported inputs fail with actionable messages and do not crash the service.
- PostgreSQL credentials are not logged or committed; database scans use least-privilege read-only access.

## 11. Key risks and mitigations

| Risk | Mitigation |
|---|---|
| False positives from outlier detection | Separate unusual values from confirmed data errors; show thresholds and examples; tune using user feedback. |
| Scores mislead users | Publish score formula, applicability/coverage, category breakdown, and individual findings. |
| Large files exhaust memory | Set explicit limits; use chunked profiling and sampling where suitable; benchmark before raising limits. |
| Sensitive values appear in reports/logs | Redact configured columns, limit samples, avoid logging row contents, define retention defaults. |
| Database connection/query risk | Read-only credentials, table allowlists or validated identifiers, query timeouts, TLS, and secrets management. |
| Schema drift has no meaningful baseline | Require dataset identity and baseline selection; show first scan as baseline creation, not drift. |
| Learned detector is hard to explain | Keep it optional; report features and method; validate false positives; never silently label anomalies as invalid data. |

## 12. Product metrics

- Time from upload to actionable first result.
- Scan completion rate and failure rate by source type.
- Share of findings users mark useful versus false positive.
- Time to identify a known injected quality issue in a validation dataset.
- API latency and memory use at agreed dataset sizes.
- Repeat scan coverage and baseline drift findings reviewed.

## 13. Immediate next steps

1. Confirm the MVP deployment target and approximate largest dataset (rows and file size).
2. Gather 3–5 representative datasets, including synthetic examples with known defects; do not use sensitive production data without an approved handling plan.
3. Define the initial quality score rubric and severity mapping with sample findings.
4. Implement the analysis core and result schema before building the dashboard.
5. Review the MVP acceptance criteria after the first working scan and adjust scope based on real usage.
