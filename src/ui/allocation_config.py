from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from src.ui.auth import get_current_role, has_permission
from src.ui.common import normalize_universe_key

DEFAULT_TOTAL_CAPITAL = 150_000.0
DEFAULT_NUM_STOCKS = 15
DEFAULT_ALLOCATION_PCT = 0.065  # 6.5%
DEFAULT_ALLOWED_RISK_PCT = 0.01  # 1.0%

DEFAULT_UNIVERSE_ALLOCATIONS: dict[str, dict[str, float | int]] = {
    "nifty_750": {
        "total_capital": DEFAULT_TOTAL_CAPITAL,
        "num_stocks": DEFAULT_NUM_STOCKS,
        "allocation_pct": DEFAULT_ALLOCATION_PCT,
        "allowed_risk_pct": DEFAULT_ALLOWED_RISK_PCT,
    },
    "nifty_1000_ex_750": {
        "total_capital": DEFAULT_TOTAL_CAPITAL,
        "num_stocks": DEFAULT_NUM_STOCKS,
        "allocation_pct": DEFAULT_ALLOCATION_PCT,
        "allowed_risk_pct": DEFAULT_ALLOWED_RISK_PCT,
    },
}


def get_allocation_config_path() -> Path:
    custom = os.getenv("UNIVERSE_ALLOCATIONS_PATH")
    if custom:
        return Path(custom)
    project_root = Path(__file__).resolve().parents[2]
    return project_root / "data" / "universe_allocations.json"


def _normalize_fraction(val: Any, fallback: float) -> float:
    try:
        pct = float(val)
    except (TypeError, ValueError):
        pct = fallback
    if pct < 0:
        return 0.0
    if pct > 1.0:
        return pct / 100.0
    return pct


def _sanitize_entry(raw: Any, fallback_key: str) -> dict[str, float | int]:
    defaults = DEFAULT_UNIVERSE_ALLOCATIONS.get(
        fallback_key,
        {
            "total_capital": DEFAULT_TOTAL_CAPITAL,
            "num_stocks": DEFAULT_NUM_STOCKS,
            "allocation_pct": DEFAULT_ALLOCATION_PCT,
            "allowed_risk_pct": DEFAULT_ALLOWED_RISK_PCT,
        },
    )
    if not isinstance(raw, dict):
        return dict(defaults)

    try:
        cap = float(raw.get("total_capital", defaults["total_capital"]))
    except (TypeError, ValueError):
        cap = float(defaults["total_capital"])
    if cap < 0:
        cap = 0.0

    try:
        num_stocks = int(raw.get("num_stocks", defaults["num_stocks"]))
    except (TypeError, ValueError):
        num_stocks = int(defaults["num_stocks"])
    if num_stocks < 1:
        num_stocks = 1

    pct = _normalize_fraction(
        raw.get("allocation_pct", defaults["allocation_pct"]),
        float(defaults["allocation_pct"]),
    )
    risk_pct = _normalize_fraction(
        raw.get("allowed_risk_pct", defaults["allowed_risk_pct"]),
        float(defaults["allowed_risk_pct"]),
    )

    return {
        "total_capital": cap,
        "num_stocks": num_stocks,
        "allocation_pct": pct,
        "allowed_risk_pct": risk_pct,
    }


def load_universe_allocations() -> dict[str, dict[str, float | int]]:
    merged = {k: dict(v) for k, v in DEFAULT_UNIVERSE_ALLOCATIONS.items()}
    path = get_allocation_config_path()
    if not path.exists():
        return merged

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return merged

    if not isinstance(payload, dict):
        return merged

    for raw_key, raw_val in payload.items():
        norm_key = normalize_universe_key(universe=str(raw_key), group_name=str(raw_key))
        merged[norm_key] = _sanitize_entry(raw_val, norm_key)

    return merged


def _assert_can_manage_allocations() -> None:
    role = str(get_current_role() or "").strip().lower()
    if role == "admin":
        return
    for perm in ("manage_allocations", "edit_allocations", "admin_access"):
        try:
            if has_permission(perm):
                return
        except Exception:
            pass
    raise PermissionError("Only admin users can modify universe position sizing.")


def save_universe_allocation(
    universe_key: str,
    total_capital: float,
    allocation_pct: float,
    num_stocks: int = DEFAULT_NUM_STOCKS,
    allowed_risk_pct: float = DEFAULT_ALLOWED_RISK_PCT,
) -> dict[str, float | int]:
    _assert_can_manage_allocations()
    norm_key = normalize_universe_key(universe=universe_key, group_name=universe_key)
    all_cfg = load_universe_allocations()
    entry = _sanitize_entry(
        {
            "total_capital": total_capital,
            "num_stocks": num_stocks,
            "allocation_pct": allocation_pct,
            "allowed_risk_pct": allowed_risk_pct,
        },
        norm_key,
    )
    all_cfg[norm_key] = entry

    path = get_allocation_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(all_cfg, indent=2, sort_keys=True), encoding="utf-8")
    tmp_path.replace(path)
    return entry


def reset_universe_allocation(universe_key: str) -> dict[str, float | int]:
    _assert_can_manage_allocations()
    norm_key = normalize_universe_key(universe=universe_key, group_name=universe_key)
    defaults = DEFAULT_UNIVERSE_ALLOCATIONS.get(
        norm_key,
        {
            "total_capital": DEFAULT_TOTAL_CAPITAL,
            "num_stocks": DEFAULT_NUM_STOCKS,
            "allocation_pct": DEFAULT_ALLOCATION_PCT,
            "allowed_risk_pct": DEFAULT_ALLOWED_RISK_PCT,
        },
    )
    return save_universe_allocation(
        norm_key,
        total_capital=float(defaults["total_capital"]),
        allocation_pct=float(defaults["allocation_pct"]),
        num_stocks=int(defaults["num_stocks"]),
        allowed_risk_pct=float(defaults["allowed_risk_pct"]),
    )


def get_universe_sizing_config(universe_key: str) -> dict[str, float | int]:
    norm_key = normalize_universe_key(universe=universe_key, group_name=universe_key)
    all_cfg = load_universe_allocations()
    return _sanitize_entry(all_cfg.get(norm_key), norm_key)


def get_universe_allocation(universe_key: str) -> tuple[float, float]:
    entry = get_universe_sizing_config(universe_key)
    return float(entry["total_capital"]), float(entry["allocation_pct"])