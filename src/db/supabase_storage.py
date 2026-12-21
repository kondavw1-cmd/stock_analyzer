from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from src.db.supabase_client import get_supabase_client

logger = logging.getLogger(__name__)

BUCKET_NAME = "stock-reports"
FOLDER_NAME = "daily-reports"


def _normalize_universe_slug(universe: str | None) -> str:
    raw = (universe or "default").strip().lower()
    return raw.replace("–", "-").replace("—", "-").replace("-", "_").replace(" ", "_")


def upload_report_and_prune(
    local_file_path: str,
    universe: str | None = None,
    client: Any = None,
) -> bool:
    """Uploads the universe-scoped Excel report to Supabase Storage and prunes files older than 5 days."""
    if not os.path.exists(local_file_path):
        logger.error("Local report not found at %s", local_file_path)
        return False

    sb = client or get_supabase_client()
    today_utc_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    slug = _normalize_universe_slug(universe)
    file_name = f"stock_report_{slug}_{today_utc_str}.xlsx"
    storage_path = f"{FOLDER_NAME}/{file_name}"

    try:
        logger.info("Uploading %s to Supabase Storage (%s)...", file_name, BUCKET_NAME)
        with open(local_file_path, "rb") as f:
            sb.storage.from_(BUCKET_NAME).upload(
                path=storage_path,
                file=f,
                file_options={
                    "upsert": "true",
                    "content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                },
            )

        files = sb.storage.from_(BUCKET_NAME).list(FOLDER_NAME) or []
        cutoff_utc = datetime.now(timezone.utc) - timedelta(days=5)
        files_to_delete: list[str] = []

        prefix = f"stock_report_{slug}_"
        for file in files:
            created_at_str = file.get("created_at")
            name = file.get("name")
            if not created_at_str or not name or not str(name).startswith(prefix):
                continue
            created_at = datetime.fromisoformat(str(created_at_str).replace("Z", "+00:00"))
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            if created_at < cutoff_utc:
                files_to_delete.append(f"{FOLDER_NAME}/{name}")

        if files_to_delete:
            sb.storage.from_(BUCKET_NAME).remove(files_to_delete)
            logger.info("Purged %d outdated report(s): %s", len(files_to_delete), files_to_delete)

        logger.info("Supabase Storage operation succeeded for %s", local_file_path)
        return True
    except Exception as exc:
        logger.error("Supabase Storage operation failed: %s", exc)
        return False


def export_and_upload_report_and_prune(
    df_scored_results: pd.DataFrame,
    universe_750_df: pd.DataFrame,
    open_journal_df: pd.DataFrame | None = None,
    closed_journal_df: pd.DataFrame | None = None,
    universe: str | None = None,
    local_dir: str = "data",
    client: Any = None,
) -> bool:
    """Exports the Excel report locally, uploads to Supabase Storage, and cleans up on success."""
    from src.reporting.excel_generator import export_to_excel_direct

    os.makedirs(local_dir, exist_ok=True)
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    slug = _normalize_universe_slug(universe)
    filename = f"Portfolio_Analyzer_{slug}_{date_str}.xlsx"
    local_filepath = os.path.join(local_dir, filename)

    try:
        export_to_excel_direct(
            output_path=local_filepath,
            df_scored_results=df_scored_results,
            universe_750_df=universe_750_df,
            open_journal_df=open_journal_df,
            closed_journal_df=closed_journal_df,
        )

        uploaded = upload_report_and_prune(local_filepath, universe=slug, client=client)
        if uploaded:
            if os.path.exists(local_filepath):
                os.remove(local_filepath)
            return True

        logger.error("Upload to Supabase Storage failed; retaining local report at %s", local_filepath)
        return False
    except Exception as exc:
        logger.error("Error during export and upload workflow: %s", exc)
        return False