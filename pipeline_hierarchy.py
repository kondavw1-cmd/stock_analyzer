from __future__ import annotations

from typing import Any
import pandas as pd

HIERARCHY_COLUMNS = [
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
]

HIERARCHY_DEFAULTS = {
    "Macro Economic Sector": "MISCELLANEOUS",
    "Sector": "MISCELLANEOUS",
    "Industry": "MISCELLANEOUS",
    "Basic Industry": "MISCELLANEOUS",
}


def normalize_instrument(instrument: str | None) -> str:
    if not instrument:
        return ""
    clean = str(instrument).strip().upper()
    if clean.endswith(".NS"):
        clean = clean[:-3]
    return clean.strip()


def normalize_hierarchy_label(value: Any, fallback: str) -> str:
    if value is None:
        return fallback
    cleaned = str(value).strip()
    if not cleaned:
        return fallback
    return cleaned.upper().replace(" ", "_")


def fetch_classification_map(supabase_client: Any) -> dict[str, dict[str, str]]:
    """Loads nifty750_4level_classification from Supabase keyed by normalized Instrument."""
    all_rows: list[dict[str, Any]] = []
    batch_size = 1000
    offset = 0

    while True:
        response = (
            supabase_client.table("nifty750_4level_classification")
            .select("Instrument, Macro Economic Sector, Sector, Industry, Basic Industry")
            .range(offset, offset + batch_size - 1)
            .execute()
        )        

        rows = response.data or []
        all_rows.extend(rows)
        if len(rows) < batch_size:
            break
        offset += batch_size

    classification_map: dict[str, dict[str, str]] = {}
    for row in all_rows:
        sym = normalize_instrument(row.get("Instrument"))
        if not sym:
            continue
        classification_map[sym] = {
            "Macro Economic Sector": (row.get("Macro Economic Sector") or "").strip(),
            "Sector": (row.get("Sector") or "").strip(),
            "Industry": (row.get("Industry") or "").strip(),
            "Basic Industry": (row.get("Basic Industry") or "").strip(),
        }

    return classification_map


def resolve_4level_hierarchy(
    instrument: str,
    classification_map: dict[str, dict[str, str]],
) -> dict[str, str]:
    """Resolves the 4 hierarchy columns in top-down order."""
    sym = normalize_instrument(instrument)
    entry = classification_map.get(sym, {})

    return {
        "Macro Economic Sector": normalize_hierarchy_label(
            entry.get("Macro Economic Sector"),
            HIERARCHY_DEFAULTS["Macro Economic Sector"],
        ),
        "Sector": normalize_hierarchy_label(
            entry.get("Sector"),
            HIERARCHY_DEFAULTS["Sector"],
        ),
        "Industry": normalize_hierarchy_label(
            entry.get("Industry"),
            HIERARCHY_DEFAULTS["Industry"],
        ),
        "Basic Industry": normalize_hierarchy_label(
            entry.get("Basic Industry"),
            HIERARCHY_DEFAULTS["Basic Industry"],
        ),
    }


def attach_4level_hierarchy_to_df(
    df: pd.DataFrame,
    classification_map: dict[str, dict[str, str]],
    instrument_col: str = "Instrument",
) -> pd.DataFrame:
    """Populates Macro Economic Sector, Sector, Industry, and Basic Industry on df."""
    if df.empty or instrument_col not in df.columns:
        return df

    out = df.copy()
    resolved = [
        resolve_4level_hierarchy(inst, classification_map)
        for inst in out[instrument_col]
    ]
    hierarchy_df = pd.DataFrame(resolved, index=out.index)

    for col in HIERARCHY_COLUMNS:
        out[col] = hierarchy_df[col]

    return out
