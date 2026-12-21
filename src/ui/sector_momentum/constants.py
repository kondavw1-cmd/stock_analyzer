from __future__ import annotations

INITIAL_CONSTITUENT_COLS: tuple[str, ...] = (
    "group_rank",
    "group_composite_score",
    "Instrument",
    "traded_status",
    "LTP",
    "ATH (P-66%)",
    "ATP (P-75%)",
    "Nifty 500 [OTP] (P-82%)",
    "Sector Index (P-82%)",
    "REVISION SCORE",
    "ACTION",
    "Week 1",
    "Week 2",
    "Week 3",
    "Week 4",
    "Allowed Shares",
    "Allowed Investment",
    "REMARKS",
)

ADDITIONAL_CONSTITUENT_COLS: tuple[str, ...] = (
    "Broad Based Index",
    "Market CAP AMT",
    "Market CAP",
    "Volatility_%",
    "Sharpe_Ratio",
    "Nifty_Alpha",
    "Current_Qtr_Profit",
    "Upcoming Event Date",
    "Upcoming Event Name",
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
)

REQUESTED_UNIVERSE_COLS: tuple[str, ...] = tuple(
    dict.fromkeys((*INITIAL_CONSTITUENT_COLS, *ADDITIONAL_CONSTITUENT_COLS))
)

INT_COLS: frozenset[str] = frozenset(
    {
        "group_rank",
        "Allowed Shares",
        "ATH (P-66%)",
        "ATP (P-75%)",
        "Nifty 500 [OTP] (P-82%)",
        "Sector Index (P-82%)",
        "stock_count",
        "traded_count",
        "open_count",
        "closed_count",
        "add_action_count",
        "rank_change",
        "leadership_rank",
    }
)

DEC2_COLS: frozenset[str] = frozenset(
    {
        "group_composite_score",
        "LTP",
        "REVISION SCORE",
        "Allowed Investment",
        "Market CAP AMT",
        "Volatility_%",
        "Sharpe_Ratio",
        "Nifty_Alpha",
        "Current_Qtr_Profit",
        "rev_0_100",
        "otp_0_100",
        "sharpe_0_100",
        "leadership_score",
        "buy_action_pct",
        "avg_review_score",
        "avg_nifty_alpha",
        "qoq_profit_growth_pct",
        "wow_review_score_delta",
    }
)

COLUMN_LABELS: dict[str, str] = {
    "group_rank": "Rank",
    "group_composite_score": "Comp_Score",
    "traded_status": "Status",
    "ATH (P-66%)": "ATH",
    "ATP (P-75%)": "ATP",
    "Nifty 500 [OTP] (P-82%)": "OTP Nifty",
    "Sector Index (P-82%)": "OTP Sec",
    "REVISION SCORE": "Rev_Score",
    "Allowed Shares": "Allowed Shares",
    "Allowed Investment": "Allowed Inv ₹",
    "Broad Based Index": "Index",
    "Market CAP AMT": "MCap ₹",
    "Market CAP": "MCap",
    "Volatility_%": "Vol %",
    "Sharpe_Ratio": "Sharpe",
    "Nifty_Alpha": "Alpha",
    "Current_Qtr_Profit": "Qtr Pft",
    "Upcoming Event Date": "Evt Date",
    "Upcoming Event Name": "Event",
    "Macro Economic Sector": "Macro Sec",
    "Basic Industry": "Basic Ind",
    "rev_0_100": "Rev 0-100",
    "otp_0_100": "OTP 0-100",
    "sharpe_0_100": "Shp 0-100",
}

COMPOSITE_WEIGHTS: dict[str, tuple[str, float]] = {
    "REVISION SCORE": ("rev_0_100", 0.60),
    "Nifty 500 [OTP] (P-82%)": ("otp_0_100", 0.30),
    "Sharpe_Ratio": ("sharpe_0_100", 0.10),
}

INTERNAL_RANK_COLS: frozenset[str] = frozenset({"is_traded", "_sym_key"})