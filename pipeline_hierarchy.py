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


def _load_table_rows(supabase_client: Any, table_name: str) -> list[dict[str, Any]]:
    all_rows: list[dict[str, Any]] = []
    batch_size = 1000
    offset = 0

    while True:
        response = (
            supabase_client.table(table_name)
            .select("Instrument, Macro Economic Sector, Sector, Industry, Basic Industry")
            .range(offset, offset + batch_size - 1)
            .execute()
        )
        rows = response.data or []
        all_rows.extend(rows)
        if len(rows) < batch_size:
            break
        offset += batch_size

    return all_rows


def fetch_classification_map(
    supabase_client: Any,
    table_names: list[str] | tuple[str, ...] = (
        "nifty_4level_classification",
    ),
) -> dict[str, dict[str, str]]:
    """Loads 4-level hierarchy mappings from Supabase keyed by normalized Instrument.
    Later tables in `table_names` override earlier ones if a symbol appears in both.
    """
    classification_map: dict[str, dict[str, str]] = {}

    for table_name in table_names:
        try:
            rows = _load_table_rows(supabase_client, table_name)
        except Exception:
            # Skip optional secondary table if it hasn't been created yet
            continue

        for row in rows:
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