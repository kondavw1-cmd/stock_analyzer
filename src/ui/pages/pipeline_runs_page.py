from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from config.settings import REPO_DIR
from src.db.supabase_repo import trigger_github_workflow
from src.ui.components import render_page_header_and_kpis

BUILTIN_DEFAULT_HOLIDAYS = (
    "2026-12-25,2027-01-26,2027-03-10,2027-03-22,2027-03-26,"
    "2027-04-14,2027-04-15,2027-04-19,2027-05-17,2027-06-16,2027-10-29"
)
HOLIDAYS_OVERRIDE_FILE = Path(REPO_DIR) / "config" / "nse_holidays_override.json"


def _load_default_holidays() -> str:
    try:
        if HOLIDAYS_OVERRIDE_FILE.exists():
            data = json.loads(HOLIDAYS_OVERRIDE_FILE.read_text(encoding="utf-8"))
            holidays = str(data.get("holidays", "")).strip()
            if holidays:
                return holidays
    except Exception:
        pass
    return BUILTIN_DEFAULT_HOLIDAYS


def _save_default_holidays(holidays: str) -> tuple[bool, str]:
    cleaned = ",".join(part.strip() for part in holidays.split(",") if part.strip())
    if not cleaned:
        return False, "Holidays list cannot be empty."
    try:
        HOLIDAYS_OVERRIDE_FILE.parent.mkdir(parents=True, exist_ok=True)
        HOLIDAYS_OVERRIDE_FILE.write_text(
            json.dumps({"holidays": cleaned}, indent=2),
            encoding="utf-8",
        )
        return (
            True,
            f"Saved default holidays to {HOLIDAYS_OVERRIDE_FILE.relative_to(REPO_DIR)} "
            "(Note: ephemeral on Streamlit Cloud restarts).",
        )
    except Exception as exc:
        return False, f"Failed to persist holidays override: {exc}"


def _clear_saved_holidays() -> tuple[bool, str]:
    try:
        if HOLIDAYS_OVERRIDE_FILE.exists():
            HOLIDAYS_OVERRIDE_FILE.unlink()
        return True, "Reset holidays override back to built-in defaults."
    except Exception as exc:
        return False, f"Failed to remove override file: {exc}"


def _on_save_default_holidays() -> None:
    raw = str(st.session_state.get("daily_holidays", ""))
    ok, msg = _save_default_holidays(raw)
    if ok:
        cleaned = ",".join(p.strip() for p in raw.split(",") if p.strip())
        st.session_state["default_holidays_override"] = cleaned
        st.session_state["pipeline_holidays"] = cleaned
        st.session_state["daily_holidays"] = cleaned
        st.session_state["holidays_feedback"] = ("success", msg)
    else:
        st.session_state["holidays_feedback"] = ("error", msg)


def _on_reset_default_holidays() -> None:
    ok, msg = _clear_saved_holidays()
    if ok:
        st.session_state["default_holidays_override"] = BUILTIN_DEFAULT_HOLIDAYS
        st.session_state["pipeline_holidays"] = BUILTIN_DEFAULT_HOLIDAYS
        st.session_state["daily_holidays"] = BUILTIN_DEFAULT_HOLIDAYS
        st.session_state["holidays_feedback"] = ("success", msg)
    else:
        st.session_state["holidays_feedback"] = ("error", msg)


@dataclass(frozen=True)
class PipelinePreset:
    key: str
    label: str
    workflow_file: str
    description: str


PIPELINE_PRESETS: dict[str, PipelinePreset] = {
    "daily_monitor": PipelinePreset(
        key="daily_monitor",
        label="Daily Price Monitor Pipeline",
        workflow_file="daily_monitor_pipeline.yml",
        description="Mon-Fri NSE-holiday-aware ATH/EMA/SL monitor (--alerts, --holidays, --run-date).",
    ),
    "main_pipeline": PipelinePreset(
        key="main_pipeline",
        label="Main Pipeline (EOD / Scores)",
        workflow_file="main_pipeline.yml",
        description="Full EOD & scoring pipeline (--universe, --run-date).",
    ),
}


def _default_branch() -> str:
    try:
        github_cfg = st.secrets.get("github", {})
        branch = str(github_cfg.get("branch", "main")).strip() if hasattr(github_cfg, "get") else "main"
        return branch or "main"
    except Exception:
        return "main"


def _build_workflow_inputs(
    preset_key: str,
    run_date: date | None,
    alerts: str = "all",
    holidays: str = "",
    universe: str = "all",
) -> dict[str, str]:
    payload: dict[str, str] = {}
    if run_date is not None:
        payload["run_date"] = run_date.isoformat()

    if preset_key == "daily_monitor":
        payload["alerts"] = alerts
        if holidays.strip():
            payload["holidays"] = holidays.strip()
    elif preset_key == "main_pipeline":
        payload["universe"] = universe
    return payload


def page_pipeline_runs() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "⚙️ Pipeline Runs",
        "Dispatch Daily Price Monitor & Main Pipeline via GitHub Actions",
        show_kpis=False,
    )

    if "default_holidays_override" not in st.session_state:
        st.session_state["default_holidays_override"] = _load_default_holidays()
    if "pipeline_holidays" not in st.session_state:
        st.session_state["pipeline_holidays"] = st.session_state["default_holidays_override"]

    preset_labels = [p.label for p in PIPELINE_PRESETS.values()]
    selected_label = st.selectbox("Pipeline Preset", options=preset_labels, key="pipeline_preset_select")
    preset = next(p for p in PIPELINE_PRESETS.values() if p.label == selected_label)
    st.caption(preset.description)

    preset_changed = st.session_state.get("active_pipeline_key") != preset.key
    if preset_changed:
        st.session_state["active_pipeline_key"] = preset.key
        st.session_state["common_wf_file"] = preset.workflow_file
        # Sync widget state BEFORE rendering widgets to avoid post-instantiation mutation errors
        st.session_state["daily_holidays"] = st.session_state["pipeline_holidays"]

    col_a, col_b = st.columns([2, 1])
    with col_a:
        workflow_file = st.text_input("GitHub Actions Workflow File", key="common_wf_file")
    with col_b:
        branch_ref = st.text_input("Branch / Ref", value=_default_branch(), key="common_wf_branch")

    run_date: date | None = None
    alerts = "all"
    holidays = st.session_state["pipeline_holidays"]
    universe = "all"

    with st.expander("Pipeline Run Parameters", expanded=True):
        if preset.key == "daily_monitor":
            d1, d2 = st.columns([1, 2])
            with d1:
                run_date = st.date_input(
                    "--run-date (optional)",
                    value=None,
                    format="YYYY-MM-DD",
                    key="daily_run_date",
                )
                alerts = st.selectbox(
                    "--alerts",
                    options=["all", "sl", "ema", "ath"],
                    index=0,
                    key="daily_alerts",
                )
            with d2:
                if "daily_holidays" not in st.session_state:
                    st.session_state["daily_holidays"] = st.session_state["pipeline_holidays"]

                holidays = st.text_area(
                    "--holidays (comma-separated, overrides default)",
                    height=78,
                    key="daily_holidays",
                )
                # Track latest value in a separate non-widget key
                st.session_state["pipeline_holidays"] = holidays

            h_col1, h_col2, h_col3 = st.columns([2, 1, 1])
            with h_col1:
                active_source = "file override" if HOLIDAYS_OVERRIDE_FILE.exists() else "built-in default"
                st.caption(
                    f"Active default holidays source: `{active_source}` "
                    "(local file overrides reset on Streamlit Cloud redeploys)"
                )
            with h_col2:
                st.button(
                    "Save Default Holidays",
                    key="save_default_holidays",
                    on_click=_on_save_default_holidays,
                )
            with h_col3:
                st.button(
                    "Reset Holidays",
                    key="reset_default_holidays",
                    on_click=_on_reset_default_holidays,
                )

            feedback = st.session_state.pop("holidays_feedback", None)
            if feedback:
                level, text = feedback
                (st.success if level == "success" else st.error)(text)
        else:
            m1, m2 = st.columns(2)
            with m1:
                run_date = st.date_input(
                    "--run-date (optional)",
                    value=None,
                    format="YYYY-MM-DD",
                    key="main_run_date",
                )
            with m2:
                universe = st.selectbox(
                    "--universe",
                    options=["all", "nifty_750", "nifty_1000_ex_750"],
                    index=0,
                    key="main_universe",
                )

    computed_inputs = _build_workflow_inputs(
        preset_key=preset.key,
        run_date=run_date,
        alerts=alerts,
        holidays=holidays,
        universe=universe,
    )
    computed_json = json.dumps(computed_inputs, indent=2)

    # Seed JSON box only on first load or preset change so manual JSON edits aren't overwritten
    if "common_wf_inputs" not in st.session_state or preset_changed:
        st.session_state["common_wf_inputs"] = computed_json

    j_col1, j_col2 = st.columns([3, 1])
    with j_col1:
        st.caption(f"Target workflow: `.github/workflows/{workflow_file.strip()}` on ref `{branch_ref.strip()}`")
    with j_col2:
        if st.button("Sync JSON from Parameters", key="sync_wf_inputs_json"):
            st.session_state["common_wf_inputs"] = computed_json
            st.rerun()

    inputs_raw = st.text_area(
        "Workflow Inputs (JSON — overrides active parameters)",
        height=120,
        key="common_wf_inputs",
    )

    if st.button("Dispatch GitHub Workflow", type="primary", key="common_dispatch_wf"):
        try:
            parsed_inputs: dict[str, Any] = json.loads(inputs_raw) if inputs_raw.strip() else {}
            normalized_inputs = {
                str(k): (",".join(str(x) for x in v) if isinstance(v, list) else str(v))
                for k, v in parsed_inputs.items()
                if v not in (None, "")
            }
            ok, msg = trigger_github_workflow(workflow_file.strip(), normalized_inputs, branch_ref.strip())
            (st.success if ok else st.error)(msg)
        except json.JSONDecodeError as exc:
            st.error(f"Invalid JSON in workflow inputs: {exc}")
        except Exception as exc:
            st.error(f"Workflow dispatch failed: {exc}")