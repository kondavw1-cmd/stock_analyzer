from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

_MISSING_TEXT_TOKENS = {"", "none", "nan", "null", "n/a", "na", "-"}


def is_missing_scalar(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, (bool, np.bool_)):
        return False
    try:
        res = pd.isna(val)
        if isinstance(res, (bool, np.bool_)):
            return bool(res)
    except (TypeError, ValueError):
        pass
    return False


def normalize_nullable_text(val: Any) -> str | None:
    if is_missing_scalar(val):
        return None
    text = str(val).strip()
    if text.lower() in _MISSING_TEXT_TOKENS:
        return None
    return text


def normalize_symbol(val: Any) -> str:
    """Normalizes NSE/BSE tickers by uppercasing, trimming, and stripping .NS/.BO."""
    text = normalize_nullable_text(val)
    if not text:
        return ""
    sym = text.upper()
    for suffix in (".NS", ".BO"):
        if sym.endswith(suffix):
            sym = sym[: -len(suffix)]
    return sym.strip()


def normalize_group_label(val: Any) -> str | None:
    text = normalize_nullable_text(val)
    return text.upper() if text else None


def parse_numeric_series(series: pd.Series) -> pd.Series:
    """Converts numeric or currency/percent-formatted Series values into float64."""
    if series is None or series.empty:
        return pd.Series(dtype=float)
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce").astype(float)
    cleaned = (
        series.astype(str)
        .str.replace("%", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.replace("₹", "", regex=False)
        .str.strip()
        .replace(
            {
                "": np.nan,
                "-": np.nan,
                "None": np.nan,
                "nan": np.nan,
                "NAN": np.nan,
                "null": np.nan,
                "NULL": np.nan,
            }
        )
    )
    return pd.to_numeric(cleaned, errors="coerce").astype(float)


def to_finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, (bool, np.bool_)) or is_missing_scalar(val):
        return None
    if isinstance(val, (int, float, np.integer, np.floating)):
        num = float(val)
    elif isinstance(val, str):
        cleaned = val.replace(",", "").replace("%", "").replace("₹", "").strip()
        if not cleaned or cleaned.lower() in {"-", "total", "none", "nan", "null"}:
            return None
        try:
            num = float(cleaned)
        except ValueError:
            return None
    else:
        return None
    return None if (math.isnan(num) or math.isinf(num)) else num


def to_yahoo_ticker(raw_val: Any, default_suffix: str = ".NS") -> str:
    """Converts a symbol into a Yahoo Finance ticker while preserving index carets."""
    text = normalize_nullable_text(raw_val)
    if not text:
        return ""
    sym = text.upper()
    if sym.startswith("^"):
        return sym
    if sym.endswith((".NS", ".BO")):
        return sym
    return f"{sym}{default_suffix}"