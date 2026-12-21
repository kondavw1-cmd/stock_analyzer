from __future__ import annotations

import logging
from typing import Any

from src.monitors.config import resolve_webhook_url
from src.notifications.notifications import send_grouped_price_alerts

logger = logging.getLogger("monitors.dispatcher")

UNIVERSE_LABELS: dict[str, str] = {
    "nifty_750": "Nifty 750",
    "nifty_1000_ex_750": "Nifty 751–1000",
    "journal": "Journal",
}


def _resolve_universe_webhook(tf_key: str, universe: str | None) -> str:
    # Try universe-aware lookup first if config supports it; fall back to tf_key.
    if universe:
        try:
            url = resolve_webhook_url(tf_key, universe=universe)  # type: ignore[call-arg]
            if url:
                return url
        except TypeError:
            pass
    return resolve_webhook_url(tf_key)


def dispatch_timeframe_alerts(
    tf_key: str,
    sl_alerts: list[dict[str, Any]],
    ema_alerts: list[dict[str, Any]],
    ath_alerts: list[dict[str, Any]],
    dry_run: bool = False,
    universe: str | None = None,
    universe_label: str | None = None,
) -> None:
    tf_upper = tf_key.upper()
    label = universe_label or (UNIVERSE_LABELS.get(universe, universe) if universe else None)
    prefix = f"[{tf_upper}][{label}]" if label else f"[{tf_upper}]"

    if not (sl_alerts or ema_alerts or ath_alerts):
        logger.info("%s Quiet timeframe — no alerts to dispatch.", prefix)
        return

    webhook_url = _resolve_universe_webhook(tf_key, universe)
    if dry_run:
        logger.info(
            "%s[DRY-RUN] sl=%d ema=%d ath=%d webhook=%s",
            prefix,
            len(sl_alerts),
            len(ema_alerts),
            len(ath_alerts),
            "configured" if webhook_url else "missing",
        )
        return

    try:
        send_grouped_price_alerts(
            sl_alerts=sl_alerts,
            ema_alerts=ema_alerts,
            ath_alerts=ath_alerts,
            timeframe=tf_upper,
            webhook_url=webhook_url,
            universe=universe,
            universe_label=label,
        )
    except TypeError:
        try:
            send_grouped_price_alerts(
                sl_alerts=sl_alerts,
                ema_alerts=ema_alerts,
                ath_alerts=ath_alerts,
                timeframe=tf_upper,
                webhook_url=webhook_url,
            )
        except TypeError:
            send_grouped_price_alerts(
                sl_alerts=sl_alerts,
                ema_alerts=ema_alerts,
                ath_alerts=ath_alerts,
            )