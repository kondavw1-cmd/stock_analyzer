from __future__ import annotations

import json
import shlex
import subprocess

import pandas as pd
import streamlit as st

from config.universes import REPO_DIR
from src.ui.components import render_page_header_and_kpis
from src.utils.supabase_repo import trigger_github_workflow


def _default_branch() -> str:
    try:
        github_cfg = st.secrets.get("github", {})
        branch = str(github_cfg.get("branch", "main")).strip()
        return branch or "main"
    except Exception:
        return "main"


def page_pipeline_runs() -> None:
    render_page_header_and_kpis(
        pd.DataFrame(),
        pd.DataFrame(),
        "⚙️ Pipeline Runs",
        "Common workflow dispatcher, local pipeline runner, and data cache controls",
        show_kpis=False,
    )

    col_a, col_b = st.columns([2, 1])
    with col_a:
        workflow_file = st.text_input(
            "GitHub Actions Workflow File",
            value="run_pipeline.yml",
            key="common_wf_file",
        )
    with col_b:
        branch_ref = st.text_input(
            "Branch / Ref",
            value=_default_branch(),
            key="common_wf_branch",
        )

    inputs_raw = st.text_area(
        "Workflow Inputs (JSON)",
        value="{}",
        height=90,
        key="common_wf_inputs",
    )

    c1, c2, c3 = st.columns(3)
    with c1:
        if st.button("Dispatch GitHub Workflow", type="primary", key="common_dispatch_wf"):
            try:
                parsed_inputs = json.loads(inputs_raw) if inputs_raw.strip() else {}
                ok, msg = trigger_github_workflow(workflow_file.strip(), parsed_inputs, branch_ref.strip())
                (st.success if ok else st.error)(msg)
            except json.JSONDecodeError as exc:
                st.error(f"Invalid JSON in workflow inputs: {exc}")

    with c2:
        local_cmd = st.text_input(
            "Local Command (optional)",
            placeholder="e.g. python scripts/run_scores.py",
            key="common_local_cmd",
        )
        if st.button("Run Local Command", key="common_run_local"):
            if not local_cmd.strip():
                st.warning("Enter a command first.")
            else:
                try:
                    args = shlex.split(local_cmd.strip(), posix=False)
                    proc = subprocess.run(
                        args,
                        cwd=str(REPO_DIR),
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    output = (proc.stdout or proc.stderr or "").strip()
                    header = f"Exit code: {proc.returncode}"
                    st.code(f"{header}\n{output}" if output else header)
                except Exception as exc:
                    st.error(f"Command failed: {exc}")

    with c3:
        st.write("")
        st.write("")
        if st.button("Clear Cache & Reload Data", key="common_clear_cache"):
            st.cache_data.clear()
            st.rerun()