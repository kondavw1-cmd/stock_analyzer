from __future__ import annotations

import email.message
import logging
import os
import smtplib
import time
from collections.abc import Iterable
from typing import Any

import pandas as pd
import requests
from tabulate import tabulate

from src.utils.common import normalize_symbol, parse_numeric_series

logger = logging.getLogger(__name__)

MAX_EMBED_DESC_LEN = 3900

UNIVERSE_LABELS: dict[str, str] = {
    "nifty_750": "Nifty 750",
    "nifty_1000_ex_750": "Nifty 751–1000",
    "journal": "Journal",
}

TF_TITLE_PREFIX = {
    "1D": "Daily",
    "1W": "Weekly",
    "1M": "Monthly",
}


def _resolve_universe_label(
    universe: str | None,
    universe_label: str | None = None,
) -> str | None:
    if universe_label and universe_label.strip():
        return universe_label.strip()
    if universe and universe.strip():
        key = universe.strip().lower()
        return UNIVERSE_LABELS.get(key, universe.strip())
    return None


def _get_webhook_url() -> str:
    return (os.getenv("DISCORD_WEBHOOK_URL") or "").strip()


def _post_discord_payload(webhook_url: str, payload: dict[str, Any], context: str) -> None:
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.post(webhook_url, json=payload, timeout=10)
            if response.status_code == 429 and attempt < max_attempts:
                retry_after = float(response.headers.get("Retry-After", "1.5"))
                time.sleep(min(max(retry_after, 0.5), 10.0))
                continue
            response.raise_for_status()
            logger.info("[DISCORD ALERT SUCCESS] %s", context)
            return
        except Exception as exc:
            if attempt == max_attempts:
                logger.error("Failed to send Discord notification '%s': %s", context, exc, exc_info=True)
                return
            time.sleep(0.5 * attempt)


def _format_multiline_ema_cell(val: object) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return "-"
    parts = (
        [str(x).strip() for x in val if str(x).strip()]
        if isinstance(val, (list, tuple))
        else [p.strip() for p in str(val).replace(";", ",").split(",") if p.strip()]
    )
    return "\n".join(parts) if parts else "-"


def _normalize_numeric_col(series: pd.Series, decimals: int = 2) -> list[str]:
    nums = parse_numeric_series(series)
    return [f"{v:.{decimals}f}" if pd.notna(v) else "-" for v in nums]


def _sort_by_revision_score(df: pd.DataFrame) -> pd.DataFrame:
    rev_col = next(
        (c for c in ("REVISION SCORE", "Revision Score", "revision_score") if c in df.columns),
        None,
    )
    if rev_col is None or df.empty:
        return df.copy()

    work = df.copy()
    work["_rev_sort_key"] = parse_numeric_series(work[rev_col])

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
    work = _sort_by_revision_score(df) if sort_by_revision else df.copy()
    numeric_cols = [
        c
        for c in work.columns
        if c.strip().lower() in {"ltp", "price", "sl", "stop_loss", "target", "tgt", "qty", "pnl"}
        or pd.api.types.is_numeric_dtype(work[c])
    ]
    for col in numeric_cols:
        work[col] = _normalize_numeric_col(work[col], decimals=2)
    for ema_col in ("Breached EMAs", "Breached EMA", "breached_emas"):
        if ema_col in work.columns:
            work[ema_col] = work[ema_col].map(_format_multiline_ema_cell)

    colalign = [
        "right" if c.strip().lower() in {"ltp", "price", "sl", "stop_loss", "target", "tgt", "qty", "pnl"} else "left"
        for c in work.columns
    ]
    return tabulate(work, headers="keys", tablefmt="simple_outline", showindex=False, colalign=colalign)


def _truncate_table_for_discord(
    df: pd.DataFrame,
    max_len: int | None = None,
    sort_by_revision: bool = False,
) -> str:
    limit = max_len if max_len is not None else MAX_EMBED_DESC_LEN
    if df is None or df.empty:
        return ""

    ordered_df = _sort_by_revision_score(df) if sort_by_revision else df.copy()
    work = ordered_df.copy()
    while len(work) > 0:
        block = f"```\n{_format_clean_table(work, sort_by_revision=False)}\n```"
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


def _filter_df_by_symbols(
    df: pd.DataFrame | None,
    allowed_symbols: Iterable[str] | None,
    symbol_col: str = "Instrument",
) -> pd.DataFrame | None:
    if df is None or allowed_symbols is None or df.empty or symbol_col not in df.columns:
        return df
    allowed_set = {normalize_symbol(sym) for sym in allowed_symbols if normalize_symbol(sym)}
    if not allowed_set:
        return df.iloc[0:0].copy()
    return df.loc[df[symbol_col].map(normalize_symbol).isin(allowed_set)].copy()


def _send_action_alert_embed(
    df: pd.DataFrame | None,
    action_value: str,
    negate: bool,
    title_prefix: str,
    universe_suffix: str,
    color_int: int,
    footer_text: str | None = None,
) -> None:
    if df is None or df.empty or "ACTION" not in df.columns:
        return
    mask = df["ACTION"] != action_value if negate else df["ACTION"] == action_value
    filtered = df[mask].drop_duplicates(subset=["Instrument"])
    if filtered.empty:
        return
    cols = [c for c in ["Instrument", "REVISION SCORE", "ACTION"] if c in filtered.columns]
    send_discord_embed(
        f"{title_prefix}{universe_suffix}",
        filtered[cols].copy(),
        color_int=color_int,
        sort_by_revision=True,
        footer_text=footer_text,
    )


def send_filtered_table_notifications(
    open_df: pd.DataFrame | None,
    closed_df: pd.DataFrame | None,
    universe_df: pd.DataFrame | None,
    universe: str | None = None,
    allowed_symbols: Iterable[str] | None = None,
) -> None:
    if (
        allowed_symbols is None
        and universe_df is not None
        and not universe_df.empty
        and "Instrument" in universe_df.columns
    ):
        allowed_symbols = universe_df["Instrument"].dropna().astype(str).tolist()

    label = _resolve_universe_label(universe)
    universe_suffix = f" [{label}]" if label else ""
    footer_text = f"Universe: {universe}" if universe else None
    _send_action_alert_embed(
        _filter_df_by_symbols(open_df, allowed_symbols),
        "+ADD",
        True,
        "⚠️ Open / Partial Journal (Action != +ADD)",
        universe_suffix,
        16753920,
        footer_text=footer_text,
    )
    _send_action_alert_embed(
        _filter_df_by_symbols(closed_df, allowed_symbols),
        "+ADD",
        False,
        "🟢 Closed Journal (Action == +ADD)",
        universe_suffix,
        3066993,
        footer_text=footer_text,
    )
    _send_action_alert_embed(
        _filter_df_by_symbols(universe_df, allowed_symbols),
        "+ADD",
        False,
        "🚀 Universe Stock Alerts (Action == +ADD)",
        universe_suffix,
        2067276,
        footer_text=footer_text,
    )


def send_discord_alert(
    title: str,
    description: str,
    is_error: bool = False,
    fields: list[dict[str, Any]] | None = None,
) -> None:
    webhook_url = _get_webhook_url()
    if not webhook_url:
        logger.warning("DISCORD_WEBHOOK_URL not found in environment. Skipping Discord alert.")
        return
    embed: dict[str, Any] = {
        "title": str(title)[:256],
        "description": str(description)[:MAX_EMBED_DESC_LEN],
        "color": 15158332 if is_error else 3066993,
        "footer": {"text": "Portfolio Cloud Automation Engine"},
    }
    if fields:
        embed["fields"] = fields[:25]
    _post_discord_payload(webhook_url, {"embeds": [embed]}, str(title))


def send_email_alert(subject: str, body: str, is_error: bool = False) -> None:
    sender_email = (os.getenv("MAIL_SENDER") or "").strip()
    sender_password = (os.getenv("MAIL_PASSWORD") or "").strip()
    receiver_email = (os.getenv("MAIL_RECEIVER") or "").strip()
    smtp_host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int(os.getenv("SMTP_PORT") or "465")

    if not sender_email or not sender_password or not receiver_email:
        logger.warning("Email credentials (MAIL_SENDER/PASSWORD/RECEIVER) not found. Skipping email alert.")
        return

    safe_subject = " ".join(str(subject).splitlines()).strip()
    safe_receiver = " ".join(str(receiver_email).splitlines()).strip()

    try:
        msg = email.message.EmailMessage()
        prefix = "🔴 [FAILURE]" if is_error else "🟢 [SUCCESS]"
        msg["Subject"] = f"{prefix} Portfolio Analyzer — {safe_subject}"
        msg["From"] = sender_email
        msg["To"] = safe_receiver
        msg.set_content(body)

        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
            server.login(sender_email, sender_password)
            server.send_message(msg)
        logger.info("Email alert sent successfully to %s", safe_receiver)
    except Exception as exc:
        logger.error("Failed to send email alert: %s", exc, exc_info=True)


def notify_pipeline_status(
    status: str,
    details: str,
    is_error: bool = False,
    run_date: str | None = None,
) -> None:
    norm_status = str(status or "").strip().upper()
    effective_error = bool(is_error or norm_status in {"FAILED", "FAILURE", "ERROR"})
    title = "❌ Pipeline Failure" if effective_error else f"✅ Pipeline {norm_status or 'Success'}"

    fields: list[dict[str, Any]] = []
    if run_date:
        fields.append({"name": "Run Date", "value": f"`{run_date}`", "inline": True})
    if norm_status:
        fields.append({"name": "Status", "value": f"`{norm_status}`", "inline": True})
    send_discord_alert(title=title, description=details, is_error=effective_error, fields=fields or None)


def broadcast_trade_signal(ticker: str, action: str, price: float, target: float) -> None:
    webhook_url = _get_webhook_url()
    if not webhook_url:
        logger.warning("DISCORD_WEBHOOK_URL not found in environment. Skipping trade signal.")
        return
    is_buy = "BUY" in action.upper() or "ADD" in action.upper()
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
                "color": 3066993 if is_buy else 15158332,
                "footer": {"text": "Intraday Price Watcher Engine"},
            }
        ]
    }
    _post_discord_payload(webhook_url, payload, f"signal:{ticker}:{action}")


def send_discord_embed(
    title: str,
    dataframe: pd.DataFrame,
    color_int: int,
    sort_by_revision: bool = False,
    webhook_url: str | None = None,
    footer_text: str | None = None,
) -> None:
    target_url = webhook_url or _get_webhook_url()
    if dataframe is None or dataframe.empty or not target_url:
        return
    embed: dict[str, Any] = {
        "title": str(title)[:256],
        "description": _truncate_table_for_discord(
            dataframe, sort_by_revision=sort_by_revision
        ),
        "color": color_int,
    }
    if footer_text:
        embed["footer"] = {"text": str(footer_text)[:2048]}
    _post_discord_payload(target_url, {"embeds": [embed]}, str(title))


def send_grouped_price_alerts(
    sl_alerts: list[dict],
    ema_alerts: list[dict],
    ath_alerts: list[dict],
    timeframe: str = "1D",
    webhook_url: str | None = None,
    universe: str | None = None,
    universe_label: str | None = None,
) -> None:
    tf_key = (timeframe or "1D").upper()
    prefix = TF_TITLE_PREFIX.get(tf_key, tf_key)
    label = _resolve_universe_label(universe, universe_label)
    suffix = f" — {label}" if label else ""
    footer_text = f"Universe: {universe}" if universe else None

    groups = (
        (sl_alerts, f"🛑 {prefix} Stop-Loss Breaches ({len(sl_alerts)}){suffix}", 0xE74C3C),
        (ema_alerts, f"📉 {prefix} EMA Breakdowns ({len(ema_alerts)}){suffix}", 0xF1C40F),
        (ath_alerts, f"🚀 {prefix} ATH Breakouts ({len(ath_alerts)}){suffix}", 0x2ECC71),
    )

    for rows, title, color_int in groups:
        if not rows:
            continue
        df = pd.DataFrame(rows)
        send_discord_embed(
            title=title,
            dataframe=df,
            color_int=color_int,
            webhook_url=webhook_url,
            footer_text=footer_text,
        )