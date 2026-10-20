# Data Sentinel

Data Sentinel profiles tabular data, finds common quality issues, and flags unusual records with evidence. It includes a Streamlit dashboard, FastAPI service, PostgreSQL scan source, PostgreSQL scan history, downloadable reports, and an optional multivariate anomaly detector.

## Capabilities

- Scan CSV and Excel (`.xlsx`, `.xlsm`) files, or read a PostgreSQL table with a read-only database account.
- Profile data types, missing and blank values, distinct counts, numeric distributions, and common values.
- Flag exact duplicate rows, selected unique-key duplicates, missing required columns, schema drift, and numeric outliers using the documented 1.5×IQR rule.
- Optionally run Isolation Forest on numeric columns when there are at least 50 rows and two usable numeric features. These findings are review candidates, not assertions that data is invalid.
- Calculate a repeatable 0–100 quality score and show severity counts, metrics, and sample evidence.
- Browse scan history, download JSON, profile CSV, and findings CSV reports, and use the REST API.

## Run with Docker Compose

1. Copy `.env.example` to `.env`, then set unique `POSTGRES_PASSWORD` and `API_KEY` values. Use a URL-safe database password (hex characters work); `API_KEY` must contain at least 32 characters. Set `POSTGRES_ALLOWED_HOSTS` to the comma-separated hostnames permitted for PostgreSQL source scans.
2. From this directory, run `docker compose up --build`.
3. Open the dashboard at [http://localhost:8501](http://localhost:8501). The API documentation is at [http://localhost:8000/docs](http://localhost:8000/docs).

The Compose stack starts PostgreSQL, the API, and the dashboard. Scan history is stored in PostgreSQL. The web ports bind to localhost by default. The default Compose password is for local development only; replace it before use beyond localhost.

## Run locally

Requires Python 3.11 or later and a PostgreSQL server for durable shared scan history. A local SQLite file is used if `DATABASE_URL` is not set.

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -e .
Copy-Item .env.example .env
```

Set `DATABASE_URL` in `.env` to the scan-history database, then start the services in separate terminals:

```powershell
uvicorn sentinel.api:app --reload
streamlit run dashboard.py
```

The dashboard is served at port 8501 and API at port 8000. Protected API requests always require the `X-API-Key` header; set `API_KEY` to at least 32 characters. `POSTGRES_ALLOWED_HOSTS` is required for source-table scans and limits server connections to explicitly approved hostnames.

## Deploy the dashboard to Streamlit Community Cloud

1. Push this repository to GitHub. In Streamlit Community Cloud, create an app from the repository root and set the entrypoint to `dashboard.py`.
2. Select Python 3.12 in Advanced settings (the default is also 3.12).
3. Add the following values in the app's Secrets settings. Use a persistent PostgreSQL database for scan history; Community Cloud does not guarantee local-file persistence.

```toml
DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@HOST:5432/DATABASE?sslmode=require"
MAX_UPLOAD_MB = 50
MAX_DATABASE_SCAN_MB = 50
MAX_ROWS = 250000
MAX_COLUMNS = 500
POSTGRES_ALLOWED_HOSTS = "HOST"
REDACTED_COLUMNS = "email,phone"
RETENTION_DAYS = 30
```

Replace `USER`, `PASSWORD`, `HOST`, and `DATABASE` with the values from your database provider. URL-encode special characters in the username or password. `POSTGRES_ALLOWED_HOSTS` is only needed if you plan to scan source tables; it must contain the exact PostgreSQL hostnames allowed for scans. Use a read-only source database user. Do not add `.streamlit/secrets.toml` or `.env` to GitHub.

Streamlit Community Cloud runs the dashboard only. The FastAPI service and `/docs` API are not hosted by this deployment; deploy the API separately if you need it. The database URL is required for durable history. Without it, the app falls back to local SQLite, whose data may be removed by the hosting platform.

## Tests

Run the automated analysis, API, and source-adapter checks from the project directory:

```powershell
python -m unittest discover -s tests -v
```

The tests use a temporary SQLite database and do not require a running PostgreSQL server.

## API

| Method and path | Purpose |
|---|---|
| `GET /health` | Service health |
| `POST /scans/upload` | Multipart CSV or Excel scan (`file`, optional `sheet`, optional `use_ml`) |
| `POST /scans/database` | Scan a PostgreSQL table |
| `GET /scans?limit=50` | Recent scan summaries |
| `GET /scans/{scan_id}` | Complete scan report |

Example database request body:

```json
{
  "database_url": "postgresql+psycopg://readonly:password@db.example.com:5432/warehouse",
  "schema": "public",
  "table_name": "orders",
  "use_ml": true
}
```

Optional `rules` may be included to enforce dataset-specific expectations:

```json
{
  "required_columns": ["order_id", "amount"],
  "unique_columns": ["order_id"],
  "numeric_ranges": {"amount": [0, 100000]},
  "allowed_values": {"status": ["open", "paid", "cancelled"]},
  "regex_patterns": {"postal_code": "[0-9]{5}"},
  "baseline_schema": {"order_id": "int64", "amount": "float64"}
}
```

The same `rules` object can be submitted as a JSON string in the upload form field. Baseline schema values should use the type names returned in each scan's `columns` profile.

Use a read-only database role and restrict network access to known database hosts. The server rejects database hosts absent from `POSTGRES_ALLOWED_HOSTS`, helping prevent server-side request forgery. Do not put credentials in source code or command history. API keys protect service endpoints but do not replace network controls, HTTPS, or database permissions.

## Result model and score

Responses are versioned (`schema_version`) and include scan metadata, column profiles, findings, severity summaries, and detector coverage. Each finding includes its check ID, category, severity, explanation, affected count, metrics, columns, and a small sample. The score starts at 100 and subtracts severity-weighted affected-row rates (critical 20, high 8, medium 3, low 1, informational 0); a missing required column receives a full critical penalty. The score is bounded at zero. Multiple findings can affect the same rows, so the score is a prioritization aid; use the findings and coverage to understand the dataset.

## Configuration

| Variable | Default | Purpose |
|---|---:|---|
| `DATABASE_URL` | `sqlite:///./data_sentinel.db` | Scan metadata/history database |
| `MAX_UPLOAD_MB` | `50` | Maximum uploaded file size |
| `MAX_DATABASE_SCAN_MB` | `50` | Approximate maximum in-memory database batch size |
| `MAX_ROWS` | `250000` | Maximum analyzed table rows |
| `MAX_COLUMNS` | `500` | Maximum analyzed columns |
| `API_KEY` | empty | Required for protected API endpoints (minimum 32 characters) |
| `POSTGRES_ALLOWED_HOSTS` | empty | Comma-separated PostgreSQL source host allowlist |
| `REDACTED_COLUMNS` | empty | Comma-separated column names whose values and distribution summaries are omitted from stored results |
| `RETENTION_DAYS` | `30` | Delete scan history older than this many days during service startup |

Old scan records are removed at service startup based on `RETENTION_DAYS`. Raw uploaded rows are not saved; finding samples and profiles are saved with scan results, so configure `REDACTED_COLUMNS` for sensitive fields. Upload and JSON request bodies have configured size limits. PostgreSQL scans use a row cap, column cap, approximate memory cap, and 30-second statement timeout. Regex rules intentionally disallow groups, alternation, backreferences, multiple unbounded quantifiers, and complex repetition; values longer than 4096 characters fail that rule.

## Project layout

```text
sentinel/       Analysis engine, sources, API, settings, scan persistence
dashboard.py    Streamlit application
assets/         SVG brand mark
compose.yaml    PostgreSQL, API, and dashboard services
```
