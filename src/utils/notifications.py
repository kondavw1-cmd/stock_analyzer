import email.message
import logging
import os
import smtplib
from typing import Any

import pandas as pd
import requests
from tabulate import tabulate

logger = logging.getLogger(__name__)

MAX_EMBED_DESC_LEN = 3900


def _get_webhook_url() -> str:
    return (os.getenv("DISCORD_WEBHOOK_URL") or "").strip()


import re

def _format_multiline_ema_cell(val: object) -> str:
    """Joins multiple EMA levels with newlines inside a single row cell."""
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return "-"
    if isinstance(val, (list, tuple)):
        parts = [str(x).strip() for x in val if str(x).strip()]
    else:
        text = str(val).strip()
        if not text:
            return "-"
        parts = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
    return "\n".join(parts) if parts else "-"


def _normalize_numeric_col(series: pd.Series, decimals: int = 2) -> list[str]:
    """Converts numeric values to fixed 2-decimal strings."""
    cleaned_series = (
        series.astype(str)
        .str.replace("₹", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.strip()
    )
    nums = pd.to_numeric(cleaned_series, errors="coerce")
    return [f"{v:.{decimals}f}" if pd.notna(v) else "-" for v in nums]


def _align_column_in_rendered_table(table_str: str, col_index: int = 1) -> str:
    """
    Right-aligns values inside a specific column of a tabulate double_outline table
    so decimal points and digits line up vertically.
    """
    lines = table_str.splitlines()
    # Identify data/header rows separated by '║'
    row_positions: list[tuple[int, list[str]]] = []
    max_val_len = 0

    for idx, line in enumerate(lines):
        if "║" not in line:
            continue
        parts = line.split("║")
        # parts[0] is left border, parts[1:-1] are columns, parts[-1] is right border
        inner_cols = parts[1:-1]
        if len(inner_cols) <= col_index:
            continue
        cell_text = inner_cols[col_index].strip()
        # Skip header row so 'LTP' stays as header
        if idx > 0 and cell_text and cell_text != "LTP":
            max_val_len = max(max_val_len, len(cell_text))
        row_positions.append((idx, parts))

    if max_val_len == 0:
        return table_str

    for idx, parts in row_positions:
        inner_cols = parts[1:-1]
        raw_cell = inner_cols[col_index]
        stripped = raw_cell.strip()
        if idx > 0 and stripped and stripped != "LTP":
            # Preserve 1 space padding on left and right inside the column box
            padded = f" {stripped.rjust(max_val_len)} "
            # Match original cell width if possible
            if len(padded) < len(raw_cell):
                padded = padded + (" " * (len(raw_cell) - len(padded)))
            inner_cols[col_index] = padded
            lines[idx] = "║".join(parts)

    return "\n".join(lines)


def _sort_by_revision_score(df: pd.DataFrame) -> pd.DataFrame:
    """Sorts rows by REVISION SCORE descending when present."""
    rev_col = next(
        (c for c in ("REVISION SCORE", "Revision Score", "revision_score") if c in df.columns),
        None,
    )
    if rev_col is None or df.empty:
        return df.copy()

    work = df.copy()
    cleaned = (
        work[rev_col]
        .astype(str)
        .str.replace("%", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.strip()
    )
    work["_rev_sort_key"] = pd.to_numeric(cleaned, errors="coerce")

    sort_cols = ["_rev_sort_key"]
    ascending = [False]

    sym_col = next((c for c in ("Instrument", "Ticker", "Symbol") if c in work.columns), None)
    if sym_col:
        sort_cols.append(sym_col)
        ascending.append(True)

    return (
        work.sort_values(by=sort_cols, ascending=ascending, na_position="last", kind="mergesort")
        .drop(columns=["_rev_sort_key"])
        .reset_index(drop=True)
    )


def _format_clean_table(df: pd.DataFrame, sort_by_revision: bool = False) -> str:
    """Renders double_outline table with stacked EMAs, aligned numbers, and optional revision sort."""
    work = _sort_by_revision_score(df) if sort_by_revision else df.copy()

    numeric_cols = [
        c for c in work.columns
        if c.strip().lower() in {"ltp", "price", "sl", "stop_loss", "target", "tgt", "qty", "pnl"}
        or pd.api.types.is_numeric_dtype(work[c])
    ]

    for col in numeric_cols:
        work[col] = _normalize_numeric_col(work[col], decimals=2)

    for ema_col in ("Breached EMAs", "Breached EMA", "breached_emas"):
        if ema_col in work.columns:
            work[ema_col] = work[ema_col].map(_format_multiline_ema_cell)

    rendered = tabulate(work, headers="keys", tablefmt="simple_outline", showindex=False)

    col_names = list(work.columns)
    for target_name in ("LTP", "ltp", "Price", "SL", "Target"):
        if target_name in col_names:
            rendered = _align_column_in_rendered_table(rendered, col_index=col_names.index(target_name))

    return rendered


def _truncate_table_for_discord(
    df: pd.DataFrame,
    max_len: int | None = None,
    sort_by_revision: bool = False,
) -> str:
    """Renders a code-block table safely under Discord's embed length limit."""
    limit = max_len if max_len is not None else MAX_EMBED_DESC_LEN
    if df is None or df.empty:
        return ""

    ordered_df = _sort_by_revision_score(df) if sort_by_revision else df.copy()
    work = ordered_df.copy()
    while len(work) > 0:
        table_str = _format_clean_table(work, sort_by_revision=False)
        block = f"```\n{table_str}\n```"
        if len(block) <= limit:
            if len(work) < len(ordered_df):
                omitted = len(ordered_df) - len(work)
                note = f"\n*Showing top {len(work)} of {len(ordered_df)} rows ({omitted} omitted).*"
                if len(block) + len(note) <= limit:
                    return block + note
            return block
        if len(work) == 1:
            break
        work = work.iloc[: max(1, len(work) // 2)]

    single_str = _format_clean_table(ordered_df.head(1), sort_by_revision=False)
    return f"```\n{single_str[: max(100, limit - 12)]}\n```"

def send_discord_embed(title: str, dataframe: pd.DataFrame, color_int: int, sort_by_revision: bool = False) -> None:
    """Sends a DataFrame formatted as a compact table inside a Discord embed."""
    webhook_url = _get_webhook_url()
    if dataframe is None or dataframe.empty or not webhook_url:
        return

    description = _truncate_table_for_discord(dataframe, sort_by_revision=sort_by_revision)
    payload = {
        "embeds": [
            {
                "title": str(title)[:256],
                "description": description,
                "color": color_int,
            }
        ]
    }

    try:
        response = requests.post(webhook_url, json=payload, timeout=10)
        response.raise_for_status()
        logger.info("[DISCORD ALERT SUCCESS] %s", title)
    except Exception as e:
        logger.error("Failed to send Discord embed '%s': %s", title, e, exc_info=True)


from collections.abc import Iterable
import pandas as pd


def _normalize_symbol(val: object) -> str:
    if val is None:
        return ""
    s = str(val).strip().upper()
    if s.endswith(".NS"):
        s = s[:-3]
    return s.strip()


def _filter_df_by_symbols(
    df: pd.DataFrame | None,
    allowed_symbols: Iterable[str] | None,
    symbol_col: str = "Instrument",
) -> pd.DataFrame | None:
    if df is None or allowed_symbols is None:
        return df
    if df.empty or symbol_col not in df.columns:
        return df

    allowed_set = {
        _normalize_symbol(sym) for sym in allowed_symbols if _normalize_symbol(sym)
    }
    if not allowed_set:
        return df.iloc[0:0].copy()

    mask = df[symbol_col].map(_normalize_symbol).isin(allowed_set)
    return df.loc[mask].copy()


def send_filtered_table_notifications(
    open_df: pd.DataFrame | None,
    closed_df: pd.DataFrame | None,
    universe_df: pd.DataFrame | None,
    universe: str | None = None,
    allowed_symbols: Iterable[str] | None = None,
) -> None:
    """Sends universe-scoped filtered alert embeds for open/partial, closed, and universe tables."""
    if (
        allowed_symbols is None
        and universe_df is not None
        and not universe_df.empty
        and "Instrument" in universe_df.columns
    ):
        allowed_symbols = universe_df["Instrument"].dropna().astype(str).tolist()

    open_scoped = _filter_df_by_symbols(open_df, allowed_symbols)
    closed_scoped = _filter_df_by_symbols(closed_df, allowed_symbols)
    universe_scoped = _filter_df_by_symbols(universe_df, allowed_symbols)

    universe_suffix = f" [{universe}]" if universe else ""

    if open_scoped is not None and not open_scoped.empty and "ACTION" in open_scoped.columns:
        filtered_open = open_scoped[open_scoped["ACTION"] != "+ADD"].drop_duplicates(
            subset=["Instrument"]
        )
        if not filtered_open.empty:
            cols = [
                c
                for c in ["Instrument", "REVISION SCORE", "ACTION"]
                if c in filtered_open.columns
            ]
            send_discord_embed(
                f"⚠️ Open / Partial Journal (Action != +ADD){universe_suffix}",
                filtered_open[cols].copy(),
                color_int=16753920,
                sort_by_revision=True,
            )

    if (
        closed_scoped is not None
        and not closed_scoped.empty
        and "ACTION" in closed_scoped.columns
    ):
        filtered_closed = closed_scoped[closed_scoped["ACTION"] == "+ADD"].drop_duplicates(
            subset=["Instrument"]
        )
        if not filtered_closed.empty:
            cols = [
                c
                for c in ["Instrument", "REVISION SCORE", "ACTION"]
                if c in filtered_closed.columns
            ]
            send_discord_embed(
                f"🟢 Closed Journal (Action == +ADD){universe_suffix}",
                filtered_closed[cols].copy(),
                color_int=3066993,
                sort_by_revision=True,
            )

    if (
        universe_scoped is not None
        and not universe_scoped.empty
        and "ACTION" in universe_scoped.columns
    ):
        filtered_universe = universe_scoped[
            universe_scoped["ACTION"] == "+ADD"
        ].drop_duplicates(subset=["Instrument"])
        if not filtered_universe.empty:
            cols = [
                c
                for c in ["Instrument", "REVISION SCORE", "ACTION"]
                if c in filtered_universe.columns
            ]
            send_discord_embed(
                f"🚀 Universe Stock Alerts (Action == +ADD){universe_suffix}",
                filtered_universe[cols].copy(),
                color_int=2067276,
                sort_by_revision=True,
            )

def send_discord_alert(
    title: str,
    description: str,
    is_error: bool = False,
    fields: list[dict[str, Any]] | None = None,
) -> None:
    """Sends a rich-embed notification to Discord via Webhook URL."""
    webhook_url = _get_webhook_url()
    if not webhook_url:
        logger.warning("DISCORD_WEBHOOK_URL not found in environment. Skipping Discord alert.")
        return

    color = 15158332 if is_error else 3066993
    embed: dict[str, Any] = {
        "title": str(title)[:256],
        "description": str(description)[:MAX_EMBED_DESC_LEN],
        "color": color,
        "footer": {"text": "Portfolio Cloud Automation Engine"},
    }
    if fields:
        embed["fields"] = fields[:25]

    payload = {"embeds": [embed]}

    try:
        response = requests.post(webhook_url, json=payload, timeout=10)
        response.raise_for_status()
        logger.info("Discord alert sent successfully.")
    except Exception as e:
        logger.error("Error sending Discord notification: %s", e, exc_info=True)


def send_email_alert(subject: str, body: str, is_error: bool = False) -> None:
    """Sends a detailed email alert using Gmail SMTP and environment secrets."""
    sender_email = os.getenv("MAIL_SENDER")
    sender_password = os.getenv("MAIL_PASSWORD")
    receiver_email = os.getenv("MAIL_RECEIVER")

    if not sender_email or not sender_password or not receiver_email:
        logger.warning(
            "Email credentials (MAIL_SENDER/PASSWORD/RECEIVER) not found. Skipping email alert."
        )
        return

    try:
        msg = email.message.EmailMessage()
        prefix = "🔴 [FAILURE]" if is_error else "🟢 [SUCCESS]"
        msg["Subject"] = f"{prefix} Portfolio Analyzer — {subject}"
        msg["From"] = sender_email
        msg["To"] = receiver_email
        msg.set_content(body)

        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
            server.login(sender_email, sender_password)
            server.send_message(msg)

        logger.info("Email alert sent successfully to %s", receiver_email)
    except Exception as e:
        logger.error("Failed to send email alert: %s", e, exc_info=True)


def notify_pipeline_status(
    status: str,
    details: str,
    is_error: bool = False,
    run_date: str | None = None,
) -> None:
    """Unified dispatcher for pipeline status notifications."""
    norm_status = str(status or "").strip().upper()
    effective_error = bool(is_error or norm_status in {"FAILED", "FAILURE", "ERROR"})
    title = "❌ Pipeline Failure" if effective_error else f"✅ Pipeline {norm_status or 'Success'}"

    fields: list[dict[str, Any]] = []
    if run_date:
        fields.append({"name": "Run Date", "value": f"`{run_date}`", "inline": True})
    if norm_status:
        fields.append({"name": "Status", "value": f"`{norm_status}`", "inline": True})

    send_discord_alert(
        title=title,
        description=details,
        is_error=effective_error,
        fields=fields or None,
    )


def broadcast_trade_signal(ticker: str, action: str, price: float, target: float) -> None:
    """Sends a Discord embed for buy/sell/add execution signals."""
    webhook_url = _get_webhook_url()
    if not webhook_url:
        logger.warning("DISCORD_WEBHOOK_URL not found in environment. Skipping trade signal.")
        return

    is_buy = "BUY" in action.upper() or "ADD" in action.upper()
    color = 3066993 if is_buy else 15158332

    payload = {
        "embeds": [
            {
                "title": f"🚨 TRADING SIGNAL: {action.upper()} ({ticker})"[:256],
                "description": (
                    f"**Ticker:** `{ticker}`\n"
                    f"**Live LTP:** `₹{price:.2f}`\n"
                    f"**Target Threshold:** `₹{target:.2f}`\n"
                    f"**Action Required:** Review setup and execute."
                ),
                "color": color,
                "footer": {"text": "Intraday Price Watcher Engine"},
            }
        ]
    }

    try:
        response = requests.post(webhook_url, json=payload, timeout=10)
        response.raise_for_status()
        logger.info("Trade signal sent for %s (%s).", ticker, action)
    except Exception as e:
        logger.error("Failed to broadcast trade signal: %s", e, exc_info=True)


def send_grouped_price_alerts(
    sl_alerts: list[dict],
    ema_alerts: list[dict],
    ath_alerts: list[dict] | None = None,
) -> None:
    """
    Sends distinct table embeds for Stop-Loss breaches,
    Daily EMA breakdowns (with exact breached EMA values), and ATH breakouts.
    """
    if sl_alerts:
        send_discord_embed(
            title=f"🛑 Stop-Loss Breaches ({len(sl_alerts)})",
            dataframe=pd.DataFrame(sl_alerts),
            color_int=15158332,  # Red
        )

    if ema_alerts:
        send_discord_embed(
            title=f"📉 Daily EMA Breakdowns ({len(ema_alerts)})",
            dataframe=pd.DataFrame(ema_alerts),
            color_int=16753920,  # Amber/Orange
        )

    if ath_alerts:
        send_discord_embed(
            title=f"🚀 Daily ATH Breakouts ({len(ath_alerts)})",
            dataframe=pd.DataFrame(ath_alerts),
            color_int=3066993,  # Green
        )