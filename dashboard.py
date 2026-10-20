import json
import logging

import pandas as pd
import streamlit as st

from sentinel.analysis import AnalysisError, analyze
from sentinel.config import settings
from sentinel.sources import read_postgres, read_upload
from sentinel.storage import get_scan, initialize_storage, list_scans, save_scan

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("data_sentinel.dashboard")

st.set_page_config(page_title="Data Sentinel", layout="wide")
st.markdown("""
<style>
html, body, [class*="css"] { font-family: Inter, ui-sans-serif, system-ui, sans-serif; }
.block-container { max-width: 1220px; padding-top: 2rem; }
.brand { display:flex; align-items:center; gap:12px; margin-bottom:1.5rem; }
.brand svg { width:38px; height:38px; }
.brand-title { font-size:1.4rem; font-weight:700; color:#182230; }
.brand-subtitle { color:#667085; font-size:.88rem; margin-top:2px; }
.metric-card { background:#fff; border:1px solid #e4e7ec; border-radius:12px; padding:18px 20px; }
.metric-label { color:#667085; font-size:.82rem; font-weight:500; }
.metric-value { color:#182230; font-size:1.7rem; font-weight:700; margin-top:6px; }
</style>
<div class="brand">
  <svg viewBox="0 0 40 40" role="img" aria-label="Data Sentinel mark"><rect width="40" height="40" rx="11" fill="#175CD3"/><path d="M20 7 31 11v8c0 7.1-4.7 11.5-11 14-6.3-2.5-11-6.9-11-14v-8l11-4Z" fill="none" stroke="white" stroke-width="2.2"/><path d="m14.5 20 3.7 3.7 7.5-8" fill="none" stroke="white" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>
  <div><div class="brand-title">Data Sentinel</div><div class="brand-subtitle">Data quality monitoring and anomaly detection</div></div>
</div>
""", unsafe_allow_html=True)

try:
    initialize_storage()
except Exception as exc:
    logger.error("Storage initialization failed (%s)", exc.__class__.__name__)
    st.error("Scan storage is unavailable. Check DATABASE_URL and restart the application.")
    st.stop()

if "result" not in st.session_state:
    st.session_state.result = None

with st.sidebar:
    st.header("New scan")
    source_mode = st.radio("Data source", ("File", "PostgreSQL"), label_visibility="collapsed")
    use_ml = st.toggle("Multivariate detection", value=True,
                       help="Uses Isolation Forest when at least 50 rows and two numeric columns are available.")
    st.divider()
    st.caption("Database credentials are not saved. Add sensitive field names to REDACTED_COLUMNS before scanning to suppress their values in reports and history.")

col_scan, col_history = st.columns([1.35, 1], gap="large")
with col_scan:
    st.subheader("Analyze a dataset")
    if source_mode == "File":
        uploaded = st.file_uploader("Choose a CSV or Excel file", type=["csv", "xlsx", "xlsm"])
        sheet = 0
        preview_frame = None
        if uploaded and uploaded.name.lower().endswith((".xlsx", ".xlsm")):
            try:
                sheets = pd.ExcelFile(uploaded).sheet_names
                sheet_name = st.selectbox("Worksheet", sheets)
                sheet = sheet_name
            except Exception as exc:
                st.error(f"Could not read workbook sheets: {exc}")
        if uploaded:
            try:
                preview_frame = read_upload(uploaded.name, uploaded.getvalue(), sheet)
            except AnalysisError as exc:
                st.error(str(exc))
        required_columns, unique_columns = [], []
        if preview_frame is not None:
            with st.expander("Scan rules", expanded=False):
                required_columns = st.multiselect("Required columns", list(preview_frame.columns.astype(str)))
                unique_columns = st.multiselect("Columns that must be unique", list(preview_frame.columns.astype(str)))
        if st.button("Run data quality scan", type="primary", disabled=uploaded is None, use_container_width=True):
            try:
                if uploaded.size > settings.max_upload_mb * 1024 * 1024:
                    raise AnalysisError(f"File exceeds the {settings.max_upload_mb} MB upload limit.")
                with st.spinner("Profiling and checking the dataset…"):
                    frame = preview_frame if preview_frame is not None else read_upload(uploaded.name, uploaded.getvalue(), sheet)
                    result = analyze(frame, uploaded.name, use_ml=use_ml,
                                     required_columns=required_columns, unique_columns=unique_columns)
                    save_scan(result)
                    st.session_state.result = result
            except AnalysisError as exc:
                st.error(str(exc))
            except Exception as exc:
                logger.error("File scan failed (%s)", exc.__class__.__name__)
                st.error(f"Scan failed. Check the file format and storage configuration. ({exc.__class__.__name__})")
    else:
        with st.form("postgres_form"):
            database_url = st.text_input("PostgreSQL connection URL", type="password",
                help="For example: postgresql+psycopg://user:password@host:5432/database")
            schema = st.text_input("Schema", value="public")
            table_name = st.text_input("Table")
            submitted = st.form_submit_button("Run database scan", type="primary", use_container_width=True)
        if submitted:
            try:
                with st.spinner("Reading and analyzing the table…"):
                    frame = read_postgres(database_url, table_name, schema or None)
                    result = analyze(frame, f"PostgreSQL: {schema + '.' if schema else ''}{table_name}", use_ml=use_ml)
                    save_scan(result)
                    st.session_state.result = result
            except AnalysisError as exc:
                st.error(str(exc))
            except Exception as exc:
                logger.error("Database scan failed (%s)", exc.__class__.__name__)
                st.error(f"Scan failed. Check the connection and permissions. ({exc.__class__.__name__})")

with col_history:
    st.subheader("Recent scans")
    try:
        history = list_scans(10)
        if history:
            for item in history:
                label = f"{item['source']} · {item['quality_score']:.0f}/100"
                if st.button(label, key=f"scan-{item['scan_id']}", use_container_width=True):
                    st.session_state.result = get_scan(item["scan_id"])
        else:
            st.caption("Completed scans will appear here.")
    except Exception:
        logger.error("Could not load scan history")
        st.warning("Scan history could not be loaded.")

result = st.session_state.result
if result:
    st.divider()
    st.subheader("Scan results")
    st.caption(f"{result['source']} · {result['created_at'][:19].replace('T', ' ')} UTC · Scan {result['scan_id'][:8]}")
    metrics = st.columns(4)
    values = [("Quality score", f"{result['quality_score']:.0f} / 100"),
              ("Rows analyzed", f"{result['row_count']:,}"), ("Columns", str(result['column_count'])),
              ("Findings", str(len(result['findings'])))]
    for column, (label, value) in zip(metrics, values):
        column.markdown(f'<div class="metric-card"><div class="metric-label">{label}</div><div class="metric-value">{value}</div></div>', unsafe_allow_html=True)
    st.progress(result["quality_score"] / 100, text=f"{result['quality_score']:.1f}% quality score · {result['score_formula']}")

    profile_tab, findings_tab, report_tab = st.tabs(["Column profile", "Findings", "Report"])
    with profile_tab:
        st.dataframe(pd.DataFrame(result["columns"]), use_container_width=True, hide_index=True)
    with findings_tab:
        findings = result["findings"]
        if findings:
            severity = st.multiselect("Severity", ["critical", "high", "medium", "low", "info"],
                                      default=["critical", "high", "medium", "low", "info"])
            visible = [finding for finding in findings if finding["severity"] in severity]
            display = [{"Severity": f["severity"].title(), "Category": f["category"].title(),
                        "Check": f["check_id"], "Finding": f["message"], "Affected": f["count"],
                        "Columns": ", ".join(f["columns"])} for f in visible]
            st.dataframe(pd.DataFrame(display), use_container_width=True, hide_index=True)
            with st.expander("Finding evidence"):
                for finding in visible:
                    st.markdown(f"**{finding['severity'].title()} · {finding['check_id']}** — {finding['message']}")
                    st.json({"metric": finding["metric"], "sample_rows_or_values": finding["samples"]}, expanded=False)
        else:
            st.success("No quality issues were detected in the checks that ran.")
    with report_tab:
        st.write("Download the complete, machine-readable scan report.")
        st.download_button("Download JSON report", json.dumps(result, indent=2, default=str),
                           file_name=f"data-sentinel-{result['scan_id'][:8]}.json", mime="application/json")
        profile_csv = pd.DataFrame(result["columns"]).to_csv(index=False)
        st.download_button("Download column profile CSV", profile_csv,
                           file_name=f"data-sentinel-profile-{result['scan_id'][:8]}.csv", mime="text/csv")
        findings_csv = pd.DataFrame([{"check_id": f["check_id"], "category": f["category"],
            "severity": f["severity"], "message": f["message"], "count": f["count"],
            "columns": ", ".join(f["columns"]), "metric": json.dumps(f["metric"]),
            "samples": json.dumps(f["samples"])} for f in result["findings"]]).to_csv(index=False)
        st.download_button("Download findings CSV", findings_csv,
                           file_name=f"data-sentinel-findings-{result['scan_id'][:8]}.csv", mime="text/csv")
