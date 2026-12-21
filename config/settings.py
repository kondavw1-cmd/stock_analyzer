from __future__ import annotations

from typing import Dict, List, Tuple

from pathlib import Path
from typing import Dict

import datetime
import logging
import os


# =====================================================================
# Global Logging Configuration
# =====================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler()],
)

logger = logging.getLogger("PortfolioEngine")

# Universe Identifiers
UNIVERSE_750 = "nifty_750"
UNIVERSE_1000_EX_750 = "nifty_1000_ex_750"
SUPPORTED_UNIVERSES = (UNIVERSE_750, UNIVERSE_1000_EX_750)
DEFAULT_UNIVERSE = UNIVERSE_750

# Debug & Testing Toggles
DEBUG_MODE = True  # Set to False when running the full production pipeline
# Universe-specific debug ticker lists
DEBUG_TICKERS_750: list[str] = [
    "RELIANCE.NS",
    "TCS.NS",
    "HDFCBANK.NS",
]

DEBUG_BOARD_MAP_OVERRIDES: dict[str, str] = {
    "RELIANCE.NS": "Nifty 50",
    "TCS.NS": "Nifty 50",
    "HDFCBANK.NS": "Nifty 50",
}

DEBUG_TICKERS_1000_EX_750: list[str] = [
    # Add sample Nifty 751–1000 symbols here
    "SSWL.NS",
    "TFCILTD.NS",
]

def get_debug_tickers(universe: str) -> list[str]:
    """Returns the debug ticker list for the requested universe."""
    norm = normalize_universe(universe)
    if norm == UNIVERSE_1000_EX_750:
        return list(DEBUG_TICKERS_1000_EX_750)
    return list(DEBUG_TICKERS_750)

CURRENT_RUN_DATE = datetime.date.today().strftime("%Y-%m-%d")

CACHE_DIR = os.path.join("data", "cache")
BENCHMARK_TICKER = "^CRSLDX"  # Nifty 500 Index
RISK_FREE_RATE_ANNUAL = 0.065  # 6.5% Annual Risk-Free Rate India Baseline
CHUNK_SIZE = 50  # Optimal chunk size to avoid yfinance timeouts
TOTAL_CAPITAL = 150000.0
ALLOCATION_PCT = 0.065

NIFTY_1000_URLS = [
    "https://www.niftyindices.com/IndexConstituent/ind_nifty1000EqualWeight_list.csv",
]

UNIVERSES = {
    UNIVERSE_750: {
        "label": "Nifty 750",
        "scores_table": "universe_of_750_stocks_scores",
        "excel_prefix": "Portfolio_Analysis_Master",
        "chunk_size": CHUNK_SIZE,
    },
    UNIVERSE_1000_EX_750: {
        "label": "Nifty 1000 minus Nifty 750",
        "scores_table": "universe_1000_ex_750_scores",
        "excel_prefix": "Portfolio_Analysis_Nifty1000_Ex750",
        "chunk_size": CHUNK_SIZE,
        "nifty_1000_urls": NIFTY_1000_URLS,
    },
}

def normalize_universe(universe: str | None) -> str:
    """Returns a valid universe key, defaulting to DEFAULT_UNIVERSE."""
    if universe in UNIVERSES:
        return universe
    return DEFAULT_UNIVERSE


def get_universe_config(universe: str | None = None) -> dict:
    """Returns the configuration dictionary for the requested universe."""
    return UNIVERSES[normalize_universe(universe)]


def get_output_excel_file(universe: str | None = None, run_date: str | None = None) -> str:
    """Returns the dated Excel output path for a given universe."""
    cfg = get_universe_config(universe)
    date_str = run_date or CURRENT_RUN_DATE
    return os.path.join("data", f"{cfg['excel_prefix']}_{date_str}.xlsx")


def get_cache_paths(universe: str | None = None) -> dict[str, str]:
    """Returns universe-scoped checkpoint paths under data/cache."""
    key = normalize_universe(universe)
    os.makedirs(CACHE_DIR, exist_ok=True)
    return {
        "metadata": os.path.join(CACHE_DIR, f"{key}_checkpoint_metadata.pkl"),
        "returns": os.path.join(CACHE_DIR, f"{key}_checkpoint_returns.pkl"),
        "scored_results": os.path.join(CACHE_DIR, f"{key}_checkpoint_scored_results.csv"),
        "universe": os.path.join(CACHE_DIR, f"{key}_checkpoint_universe.pkl"),
    }


# Backwards-compatible default path for existing callers
OUTPUT_EXCEL_FILE = get_output_excel_file(DEFAULT_UNIVERSE, CURRENT_RUN_DATE)

DEFAULT_SECTOR_INDEX = "^NSEI"

# Normalized sector label -> yfinance index ticker (supplements config.settings.SECTOR_INDEX_MAP)
NORMALIZED_SECTOR_INDEX_LOOKUP: dict[str, str] = {
    # Financials
    "financial services": "^CNXFIN",
    "financial": "^CNXFIN",
    "financial_services": "^CNXFIN",
    # Technology
    "information technology": "^CNXIT",
    "technology": "^CNXIT",
    # Energy & Utilities
    "oil gas & consumable fuels": "^CNXENERGY",
    "energy": "^CNXENERGY",
    "power": "^CNXENERGY",
    "utilities": "^CNXENERGY",
    # Auto & Consumer Cyclical
    "automobile and auto components": "^CNXAUTO",
    "consumer_cyclical": "^CNXAUTO",
    "auto": "^CNXAUTO",
    # FMCG & Consumer Defensive
    "fast moving consumer goods": "^CNXFMCG",
    "consumer_defensive": "^CNXFMCG",
    "fmcg": "^CNXFMCG",
    # Healthcare
    "healthcare": "^CNXPHARMA",
    # Industrials, Capital Goods, Construction & Materials
    "capital goods": "^CNXINFRA",
    "construction": "^CNXINFRA",
    "construction materials": "^CNXINFRA",
    "industrials": "^CNXINFRA",
    "metals & mining": "^CNXMETAL",
    "chemicals": "^CNXMETAL",
    "basic_materials": "^CNXMETAL",
    # Realty
    "realty": "^CNXREALTY",
    "real_estate": "^CNXREALTY",
    # Media, Telecom & Broader / Proxy Sectors
    "media entertainment & publication": "^NSEI",
    "telecommunication": "^NSEI",
    "communication_services": "^CNXIT",
    "consumer durables": "^CNXFMCG",
    "consumer services": "^NSEI",
    "services": "^NSEI",
    "textiles": "^NSEI",
    "forest materials": "^CNXMETAL",
    "diversified": "^NSEI",
    "miscellaneous": "^NSEI",
    "conglomerates": "^NSEI",
}


UNIVERSE_1000_EX_750_COLUMNS = [
    "Instrument",
    "LTP",
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
    "Broad Based Index",
    "Market CAP AMT",
    "Market CAP",
    "Upcoming Event Date",
    "Upcoming Event Name",
    "Volatility_%",
    "Sharpe_Ratio",
    "ATH (P-66%)",
    "ATP (P-75%)",
    "Nifty 500 [OTP] (P-82%)",
    "Sector Index (P-82%)",
    "Allowed Investment",
    "Allowed Shares",
    "REMARKS",
    "REVISION SCORE",
    "ACTION",
    "Week 1",
    "Week 2",
    "Week 3",
    "Week 4",
    "Created At",
    "Last Updated At",
]


UNIVERSE_750_COLUMNS = [
    "Instrument",
    "LTP",
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
    "Broad Based Index",
    "Market CAP AMT",
    "Market CAP",
    "Upcoming Event Date",
    "Upcoming Event Name",
    "Volatility_%",
    "Sharpe_Ratio",
    "ATH (P-66%)",
    "ATP (P-75%)",
    "Nifty 500 [OTP] (P-82%)",
    "Sector Index (P-82%)",
    "Allowed Investment",
    "Allowed Shares",
    "REMARKS",
    "REVISION SCORE",
    "ACTION",
    "Month 1",
    "Month 2",
    "Month 3",
    "Month 4",
    "Created At",
    "Last Updated At",
]

ACTION_HISTORY_11M_COLUMNS = [
    "Instrument",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
    "Last Updated At",
]

WEEK_COLS = ["Week 1", "Week 2", "Week 3", "Week 4"]

MONTH_PRIOR_COLS = ["Month 1", "Month 2", "Month 3", "Month 4"]

WIDE_HISTORY_TABLE = "action_history_last_week_11m"

MONTH_COLS_OF_ACTION = ACTION_HISTORY_11M_COLUMNS[1:-1]  # ["Jan", ..., "Dec"]

# Format:
#   SYMBOL: [
#       (ex_date_iso_str, action_type, multiplier_on_qty),
#   ]
# - For a 5:1 stock split (1 share -> 5 shares): multiplier_on_qty = 5.0
# - For a 1:1 bonus issue (1 extra share per 1 held -> 2x shares): multiplier_on_qty = 2.0
CORPORATE_ACTIONS: dict[str, list[tuple[str, str, float]]] = {
    "KMEW": [
        ("2026-11-06", "SPLIT_5_FOR_1", 5.0),
    ],
}

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPO_DIR = PROJECT_ROOT
TRADEBOOK_DIR = REPO_DIR / "data"
TRADEBOOK_FILENAME = "tradebook-DIZ015-EQ.csv"

UNIVERSE_GROUPS: Dict[str, dict] = {
    "Nifty 750": {
        "key_prefix": "n750",
        "universe_label": "🔍 750 Stock Universe",
        "open_table": "open_partial_journal",
        "closed_table": "closed_journal",
        "universe_tables": ["universe_of_750_stocks_scores", "universe_750_scores"],
        "momentum_history_table": "hierarchy_momentum_history_750",
        "action_history_table": "action_history_last_week_11m",
        "momentum_scope": "nifty_750",
    },
    "Nifty 751-1000": {
        "key_prefix": "n751_1000",
        "universe_label": "🔍 751-1000 Stock Universe",
        "open_table": "open_partial_journal",
        "closed_table": "closed_journal",
        "universe_tables": ["universe_1000_ex_750_scores", "universe_751_1000_stocks_scores"],
        "momentum_history_table": "hierarchy_momentum_history_751_1000",
        "action_history_table": "action_history_last_week_11m",
        "momentum_scope": "nifty_751_1000",
    },
}

ADMIN_PAGES = [
    "⚙️ Pipeline Runs",
    "📁 Tradebook Upload",
    "🏷️ 4-Level Classification",
]

CLASSIFICATION_TABLE = "nifty_4level_classification"

CLASSIFICATION_KEY_MAP = {
    "instrument": "Instrument",
    "macro-economic sector": "Macro Economic Sector",
    "macro economic sector": "Macro Economic Sector",
    "sector": "Sector",
    "industry": "Industry",
    "basic industry": "Basic Industry",
}

DEFAULT_CLASSIFICATION_SAMPLE = """[
  "Instrument HEGRAPHITE\\nMacro-Economic Sector\\tIndustrials\\nSector\\tCapital Goods\\nIndustry\\tIndustrial Products\\nBasic Industry\\tElectrodes & Refractories",
  "Instrument DEEPINDS\\nMacro-Economic Sector\\tEnergy\\nSector\\tOil Gas & Consumable Fuels\\nIndustry\\tOil\\nBasic Industry\\tOil Equipment & Services"
]"""

MONTH_COLS = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]

# Format:
#   SYMBOL: [
#       (ex_date_iso_str, multiplier_on_qty),
#   ]
# Example: 5:1 stock split on 2026-11-06 -> 1 share becomes 5 shares, price / 5.
DEFAULT_CORPORATE_SPLITS: Dict[str, List[Tuple[str, float]]] = {
    "KMEW": [
        ("2026-11-06", 5.0),
    ],
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/115.0.0.0 Safari/537.36"
    )
}

NIFTY_1000_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.niftyindices.com/",
    "Accept": "text/csv,text/plain,*/*",
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "admin": {
        "view",
        "edit_remarks",
        "view_common_pages",
        "upload_tradebook",
        "upsert_classification",
        "run_pipelines",
    },
    "trader": {
        "view",
        "edit_remarks",
    },
    "viewer": {
        "view",
    },
}

ADMIN_PAGES_PERMISSION: dict[str, str] = {
    "📁 Tradebook Upload": "upload_tradebook",
    "🏷️ 4-Level Classification": "upsert_classification",
    "⚙️ Pipeline Runs": "run_pipelines",
}

TIER_ORDER = ["SECTOR", "MACRO_ECONOMIC_SECTOR", "INDUSTRY", "BASIC_INDUSTRY"]

CONSTITUENT_STOCK_COLS = [
    "group_rank",
    "Instrument",
    "traded_status",
    "ACTION",
    "group_composite_score",
    "REVISION SCORE",
    "Nifty 500 [OTP] (P-82%)",
    "Sector Index (P-82%)",
    "Sharpe_Ratio",
    "ATP (P-75%)",
    "ATH (P-66%)",
    "Allowed Investment",
    "Allowed Shares",
    "REMARKS",
    "Week 1",
    "Week 2",
    "Week 3",
    "Week 4",
    "Review_Score",
    "Nifty_Alpha",
]

HIERARCHY_DEFAULTS = {
    "Macro Economic Sector": "MISCELLANEOUS",
    "Sector": "MISCELLANEOUS",
    "Industry": "MISCELLANEOUS",
    "Basic Industry": "MISCELLANEOUS",
}

HIERARCHY_COLUMNS: list[str] = [
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
]

GROUP_STOCK_RANKING_COLUMNS: list[str] = [
    "Review_Score",
    "Nifty_Alpha",
    "Current_Qtr_Profit",
]

COLUMN_ALIASES: dict[str, list[str]] = {
    "Macro Economic Sector": ["Macro Economic Sector", "macro_economic_sector", "Macro_Economic_Sector"],
    "Sector": ["Sector", "sector"],
    "Industry": ["Industry", "industry"],
    "Basic Industry": ["Basic Industry", "basic_industry", "Basic_Industry"],
    "Review_Score": ["Review_Score", "review_score"],
    "Nifty_Alpha": ["Nifty_Alpha", "nifty_alpha"],
    "Current_Qtr_Profit": ["Current_Qtr_Profit", "current_qtr_profit"],
}
