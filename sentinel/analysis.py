from __future__ import annotations

import math
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from sentinel.config import settings


class AnalysisError(ValueError):
    """Raised when a dataset cannot be safely analyzed."""


def _json_value(value: Any) -> Any:
    if value is None or value is pd.NA:
        return None
    try:
        missing = pd.isna(value)
        if isinstance(missing, (bool, np.bool_)) and missing:
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value) if math.isfinite(float(value)) else None
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat()
    return value if isinstance(value, (str, int, float, bool)) else str(value)


def _validate_pattern(pattern: str, column: str) -> None:
    if len(pattern) > 256:
        raise AnalysisError(f"Regular expression for '{column}' exceeds 256 characters.")
    in_class = escaped = False
    unbounded, optional, total = 0, 0, 0
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if escaped:
            if char.isdigit():
                raise AnalysisError(f"Backreferences are not allowed in the pattern for '{column}'.")
            escaped = False
        elif char == "\\":
            escaped = True
        elif in_class:
            if char == "]":
                in_class = False
        elif char == "[":
            in_class = True
        elif char in "()|":
            raise AnalysisError(f"Groups and alternation are not allowed in the pattern for '{column}'.")
        elif char in "*+?":
            total += 1
            unbounded += char in "*+"
            optional += char == "?"
        elif char == "{":
            end = pattern.find("}", index + 1)
            if end < 0:
                raise AnalysisError(f"Invalid repetition count in the pattern for '{column}'.")
            counts = pattern[index + 1:end].split(",")
            if not counts[0].isdigit() or (len(counts) == 2 and counts[1] and not counts[1].isdigit()):
                raise AnalysisError(f"Invalid repetition count in the pattern for '{column}'.")
            upper = int(counts[-1]) if len(counts) == 2 and counts[-1] else int(counts[0])
            if upper > 1000:
                raise AnalysisError(f"Repetition counts for '{column}' cannot exceed 1000.")
            if len(counts) == 2 and not counts[-1]:
                unbounded += 1
            total += 1
            index = end
        index += 1
    if in_class or escaped or unbounded > 1 or optional > 8 or total > 24:
        raise AnalysisError(f"Pattern for '{column}' is too complex to run safely.")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise AnalysisError(f"Invalid regular expression for '{column}'.") from exc


def analyze(frame: pd.DataFrame, source: str, *, use_ml: bool = True,
            required_columns: list[str] | None = None, unique_columns: list[str] | None = None,
            numeric_ranges: dict[str, tuple[float | None, float | None]] | None = None,
            allowed_values: dict[str, list[Any]] | None = None,
            regex_patterns: dict[str, str] | None = None,
            baseline_schema: dict[str, str] | None = None) -> dict:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise AnalysisError("The dataset has no rows to analyze.")
    if frame.shape[0] > settings.max_rows or frame.shape[1] > settings.max_columns:
        raise AnalysisError(f"Dataset exceeds limits ({settings.max_rows:,} rows, {settings.max_columns} columns).")
    if frame.columns.has_duplicates:
        raise AnalysisError("Column names must be unique. Rename duplicate columns and scan again.")
    if len(frame.columns) == 0:
        raise AnalysisError("The dataset has no columns to analyze.")

    findings: list[dict] = []
    profiles: list[dict] = []
    redacted_columns = {name.strip() for name in settings.redacted_columns.split(",") if name.strip()}
    missing_cells = int(frame.isna().sum().sum())
    try:
        normalized = frame.map(_json_value)
        duplicate_rows = int(normalized.duplicated().sum())
    except (TypeError, ValueError) as exc:
        raise AnalysisError("Dataset contains values that cannot be compared safely.") from exc

    def add(check: str, category: str, severity: str, message: str, count: int,
            columns: list[str], metric: dict, samples: list | None = None,
            sample_values: bool = False) -> None:
        if sample_values and redacted_columns.intersection(columns):
            samples = ["[redacted]"]
        findings.append({"check_id": check, "category": category, "severity": severity,
                         "message": message, "count": int(count), "columns": columns,
                         "metric": metric, "samples": samples or []})

    if duplicate_rows:
        add("duplicate_rows", "uniqueness", "high", "Exact duplicate rows were found.",
            duplicate_rows, list(map(str, frame.columns)), {"rate": duplicate_rows / len(frame)},
            frame.index[normalized.duplicated(keep=False)].astype(str).tolist()[:5])

    required = set(required_columns or [])
    unique = set(unique_columns or [])
    numeric_ranges = numeric_ranges or {}
    allowed_values = allowed_values or {}
    regex_patterns = regex_patterns or {}
    missing_names = required.difference(map(str, frame.columns))
    configured_names = unique | set(numeric_ranges) | set(allowed_values) | set(regex_patterns)
    unknown_names = configured_names.difference(map(str, frame.columns))
    if unknown_names:
        raise AnalysisError(f"Rules reference unknown columns: {', '.join(sorted(unknown_names))}.")
    for name, bounds in numeric_ranges.items():
        if len(bounds) != 2 or (bounds[0] is not None and bounds[1] is not None and bounds[0] > bounds[1]):
            raise AnalysisError(f"Invalid numeric range configured for '{name}'.")
    for name in sorted(missing_names):
        add("required_column_missing", "validity", "critical", f"Required column '{name}' is missing.",
            1, [name], {"required": True})

    for column in frame.columns:
        series = frame[column]
        name = str(column)
        null_count = int(series.isna().sum())
        blank_count = int(series.astype("string").str.strip().eq("").fillna(False).sum())
        missing_count = null_count + blank_count
        profile = {"name": name, "dtype": str(series.dtype), "missing_count": missing_count,
                   "missing_rate": round(missing_count / len(frame), 6), "redacted": name in redacted_columns}
        if name in redacted_columns:
            pass
        elif pd.api.types.is_numeric_dtype(series):
            profile["distinct_count"] = int(normalized[column].nunique(dropna=True))
            clean = pd.to_numeric(series, errors="coerce").dropna()
            profile["statistics"] = {key: _json_value(clean.quantile(q)) for key, q in
                                      (("min", 0), ("q1", .25), ("median", .5), ("q3", .75), ("max", 1))}
            profile["statistics"]["mean"] = _json_value(clean.mean())
        else:
            profile["distinct_count"] = int(normalized[column].nunique(dropna=True))
            profile["top_values"] = [{"value": _json_value(v), "count": int(n)}
                                     for v, n in normalized[column].value_counts(dropna=True).head(5).items()]
        profiles.append(profile)
        if missing_count:
            add("missing_values", "completeness", "high" if name in required else "medium",
                f"Missing or blank values were found in '{name}'.", missing_count, [name],
                {"rate": missing_count / len(frame)}, frame.index[series.isna() | series.astype("string").str.strip().eq("").fillna(False)].astype(str).tolist()[:5])
        normalized_series = normalized[column]
        if name in unique and normalized_series.duplicated().any():
            count = int(normalized_series.duplicated(keep=False).sum())
            add("duplicate_key", "uniqueness", "high", f"Duplicate values were found in unique column '{name}'.",
                count, [name], {"unique_required": True}, frame.index[normalized_series.duplicated(keep=False)].astype(str).tolist()[:5])

        if name in numeric_ranges:
            lower, upper = numeric_ranges[name]
            values = pd.to_numeric(series, errors="coerce")
            invalid = values.isna() & series.notna()
            if lower is not None:
                invalid |= values < lower
            if upper is not None:
                invalid |= values > upper
            count = int(invalid.sum())
            if count:
                add("numeric_range", "validity", "high", f"Values in '{name}' fall outside the configured range.",
                    count, [name], {"minimum": lower, "maximum": upper},
                    frame.loc[invalid, name].head(5).map(_json_value).tolist(), sample_values=True)

        if name in allowed_values:
            invalid = series.notna() & ~series.isin(allowed_values[name])
            count = int(invalid.sum())
            if count:
                add("allowed_values", "validity", "high", f"Values in '{name}' are outside the allowed set.",
                    count, [name], ({"allowed_value_count": len(allowed_values[name]), "redacted": True}
                                     if name in redacted_columns else {"allowed_values": allowed_values[name]}),
                    frame.loc[invalid, name].head(5).map(_json_value).tolist(), sample_values=True)

        if name in regex_patterns:
            _validate_pattern(regex_patterns[name], name)
            text_values = series.astype("string")
            too_long = text_values.str.len() > 4096
            invalid = series.notna() & (too_long | ~text_values.where(~too_long).str.fullmatch(regex_patterns[name], na=False))
            count = int(invalid.sum())
            if count:
                add("regex_pattern", "validity", "high", f"Values in '{name}' do not match the configured pattern.",
                    count, [name], {"pattern": regex_patterns[name]},
                    frame.loc[invalid, name].head(5).map(_json_value).tolist(), sample_values=True)

        if pd.api.types.is_numeric_dtype(series):
            values = pd.to_numeric(series, errors="coerce")
            q1, q3 = values.quantile([.25, .75])
            spread = q3 - q1
            if pd.notna(spread) and spread > 0:
                mask = (values < q1 - 1.5 * spread) | (values > q3 + 1.5 * spread)
                count = int(mask.sum())
                if count:
                    add("iqr_outlier", "anomaly", "low" if count / len(frame) < .01 else "medium",
                        f"Unusual values were found in '{name}' using the 1.5×IQR rule.", count, [name],
                        ({"method": "IQR", "redacted": True} if name in redacted_columns else
                         {"method": "IQR", "lower_bound": float(q1 - 1.5 * spread), "upper_bound": float(q3 + 1.5 * spread)}),
                        frame.loc[mask, name].head(5).map(_json_value).tolist(), sample_values=True)

    if baseline_schema:
        current = {p["name"]: p["dtype"] for p in profiles}
        for col in sorted(set(baseline_schema) | set(current)):
            if baseline_schema.get(col) != current.get(col):
                add("schema_drift", "consistency", "high", f"Schema changed for '{col}'.", 1, [col],
                    {"expected": baseline_schema.get(col), "actual": current.get(col)})

    ml_findings = []
    numeric = frame.select_dtypes(include="number")
    if use_ml and len(numeric.columns) >= 2 and len(frame) >= 50:
        try:
            prepared = numeric.replace([np.inf, -np.inf], np.nan)
            medians = prepared.median().fillna(0)
            matrix = prepared.fillna(medians)
            if matrix.nunique().gt(1).sum() >= 2:
                model = IsolationForest(contamination="auto", random_state=42, n_estimators=100)
                labels = model.fit_predict(matrix)
                anomaly_positions = np.flatnonzero(labels == -1)
                if len(anomaly_positions):
                    ml_findings.append({"check_id": "isolation_forest", "category": "anomaly",
                        "severity": "info", "message": "Potential multivariate anomalies need review.",
                        "count": int(len(anomaly_positions)), "columns": list(numeric.columns.astype(str)),
                        "metric": {"method": "Isolation Forest", "contamination": "automatic",
                                   "features": list(numeric.columns.astype(str))},
                        "samples": [str(frame.index[i]) for i in anomaly_positions[:5]]})
        except (ValueError, FloatingPointError, TypeError, OverflowError) as exc:
            ml_findings.append({"check_id": "isolation_forest_skipped", "category": "anomaly",
                "severity": "info", "message": f"Multivariate detection was skipped: {exc}",
                "count": 0, "columns": list(numeric.columns.astype(str)), "metric": {}, "samples": []})
    findings.extend(ml_findings)

    weights = {"critical": 20, "high": 8, "medium": 3, "low": 1, "info": 0}
    penalty = sum(weights[f["severity"]] * (1 if f["check_id"] == "required_column_missing"
                  else min(f["count"] / max(len(frame), 1), 1)) for f in findings)
    score = round(max(0.0, 100 - penalty), 1)
    summary = {level: sum(f["severity"] == level for f in findings)
               for level in ("critical", "high", "medium", "low", "info")}
    return {"schema_version": "1.0", "scan_id": str(uuid.uuid4()),
            "created_at": datetime.now(timezone.utc).isoformat(), "source": str(source)[:255],
            "row_count": len(frame), "column_count": len(frame.columns),
            "analysis_config": {"use_ml": use_ml, "required_columns": sorted(required),
                "unique_columns": sorted(unique), "numeric_ranges": numeric_ranges,
                "allowed_values": allowed_values, "regex_patterns": regex_patterns,
                "baseline_schema": baseline_schema, "redacted_columns": sorted(redacted_columns)},
            "quality_score": score, "score_formula": "100 minus severity-weighted affected-row rates; missing required columns receive a full critical penalty; bounded at zero",
            "coverage": {"columns_profiled": len(profiles),
                         "missing_cells": sum(p["missing_count"] for p in profiles), "duplicate_rows": duplicate_rows,
                         "learned_detection": bool(use_ml and len(numeric.columns) >= 2 and len(frame) >= 50)},
            "summary": summary, "columns": profiles, "findings": findings}
