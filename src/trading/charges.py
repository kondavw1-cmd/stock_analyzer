from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import TypedDict

ZERO = Decimal("0")
CENT = Decimal("0.01")
MILLI = Decimal("0.001")

INTRADAY_BROKERAGE_CAP = Decimal("20.0")
INTRADAY_BROKERAGE_RATE = Decimal("0.0003")

DELIVERY_STT_RATE = Decimal("0.001")
INTRADAY_STT_SELL_RATE = Decimal("0.00025")

NSE_TXN_RATE = Decimal("0.0000297")
BSE_TXN_RATE = Decimal("0.0000375")
SEBI_RATE = Decimal("0.000001")

DELIVERY_STAMP_RATE = Decimal("0.00015")
INTRADAY_STAMP_RATE = Decimal("0.00003")

GST_RATE = Decimal("0.18")
DELIVERY_DP_CHARGE = Decimal("15.34")


class ChargeBreakdown(TypedDict):
    brokerage: float
    stt: float
    exchange_charges: float
    sebi_charges: float
    stamp_duty: float
    gst: float
    dp_charges: float


class ZerodhaChargesResult(TypedDict):
    total_charges: float
    gross_pnl: float
    net_pnl: float
    breakeven_per_share: float
    breakdown: ChargeBreakdown


def _to_decimal(value: float | int | Decimal, field_name: str) -> Decimal:
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid numeric value for {field_name}: {value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"Non-finite numeric value for {field_name}: {value!r}")
    return dec


def _q(val: Decimal, quantum: Decimal = MILLI) -> Decimal:
    return val.quantize(quantum, rounding=ROUND_HALF_UP)


def calculate_zerodha_charges(
    buy_price: float,
    sell_price: float,
    qty: float,
    segment: str = "intraday",
    exchange: str = "NSE",
) -> ZerodhaChargesResult:
    """Calculates Zerodha statutory charges, taxes, breakeven, and net P&L using Decimal."""
    buy_px = _to_decimal(buy_price, "buy_price")
    sell_px = _to_decimal(sell_price, "sell_price")
    quantity = _to_decimal(qty, "qty")

    if quantity < ZERO:
        raise ValueError("qty must be non-negative.")

    seg = str(segment).strip().lower()
    exch = str(exchange).strip().upper()

    buy_val = buy_px * quantity
    sell_val = sell_px * quantity
    turnover = buy_val + sell_val
    gross_pnl = sell_val - buy_val

    if seg == "delivery":
        buy_brokerage = ZERO
        sell_brokerage = ZERO
        stt = (buy_val * DELIVERY_STT_RATE) + (sell_val * DELIVERY_STT_RATE)
        stamp_rate = DELIVERY_STAMP_RATE
        dp_charges = DELIVERY_DP_CHARGE if quantity > ZERO else ZERO
    elif seg == "intraday":
        buy_brokerage = min(INTRADAY_BROKERAGE_CAP, buy_val * INTRADAY_BROKERAGE_RATE)
        sell_brokerage = min(INTRADAY_BROKERAGE_CAP, sell_val * INTRADAY_BROKERAGE_RATE)
        stt = sell_val * INTRADAY_STT_SELL_RATE
        stamp_rate = INTRADAY_STAMP_RATE
        dp_charges = ZERO
    else:
        raise ValueError("Invalid segment. Use 'delivery' or 'intraday'.")

    if exch == "NSE":
        txn_rate = NSE_TXN_RATE
    elif exch == "BSE":
        txn_rate = BSE_TXN_RATE
    else:
        raise ValueError("Invalid exchange. Use 'NSE' or 'BSE'.")

    brokerage = buy_brokerage + sell_brokerage
    exchange_charges = turnover * txn_rate
    sebi_charges = turnover * SEBI_RATE
    stamp_duty = buy_val * stamp_rate
    gst = (brokerage + exchange_charges + sebi_charges) * GST_RATE

    total_charges = (
        brokerage
        + stt
        + exchange_charges
        + sebi_charges
        + stamp_duty
        + gst
        + dp_charges
    )
    net_pnl = gross_pnl - total_charges
    breakeven = (total_charges / quantity) if quantity > ZERO else ZERO

    return {
        "total_charges": float(_q(total_charges)),
        "gross_pnl": float(_q(gross_pnl)),
        "net_pnl": float(_q(net_pnl)),
        "breakeven_per_share": float(_q(breakeven)),
        "breakdown": {
            "brokerage": float(_q(brokerage)),
            "stt": float(_q(stt)),
            "exchange_charges": float(_q(exchange_charges)),
            "sebi_charges": float(_q(sebi_charges)),
            "stamp_duty": float(_q(stamp_duty)),
            "gst": float(_q(gst)),
            "dp_charges": float(_q(dp_charges, CENT)),
        },
    }