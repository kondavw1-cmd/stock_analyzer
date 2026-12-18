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
DEBUG_TICKERS = [
    "UJJIVANSFB.NS",
    "TFCILTD.NS",
    "SUNPHARMA.NS",
    "UNITDSPR.NS",
    "PRICOLLTD.NS",
    "SONACOMS.NS",
    "SAREGAMA.NS",
    "NELCO.NS",
    "SSWL.NS",
    "RRKABEL.NS",
    "UNIPARTS.NS",
    "BAJFINANCE.NS",
    "RBA.NS",
    "IRISDOREME.NS",
    "REDINGTON.NS",
    "MANORAMA.NS",
    "IOLCP.NS",
    "RISHABH.NS",
    "MANINDS.NS",
    "DEEPINDS.NS",
    "SHANTIGEAR.NS",
    "ANTELOPUS.NS",
    "SEAMECLTD.NS",
    "SKYGOLD.NS",
    "LOTUSDEV.NS",
    "SUNFLAG.NS",
    "KMEW.NS",
    "JPL.NS",
    "LAURUSLABS.NS",
    "SOUTHBANK.NS",
    "SHYAMMETL.NS",
    "AUROPHARMA.NS",
    "ATHERENERG.NS",
    "ACUTAAS.NS",
    "SGMART.NS",
    "KOTAKBANK.NS",
    "SAILIFE.NS",
    "ENTERO.NS",
]

CURRENT_RUN_DATE = datetime.date.today().strftime("%Y-%m-%d")

CACHE_DIR = os.path.join("data", "cache")
BENCHMARK_TICKER = "^CRSLDX"  # Nifty 500 Index
RISK_FREE_RATE_ANNUAL = 0.065  # 6.5% Annual Risk-Free Rate India Baseline
CHUNK_SIZE = 50  # Optimal chunk size to avoid yfinance timeouts
TOTAL_CAPITAL = 150000.0
ALLOCATION_PCT = 0.065

NIFTY_1000_LOCAL_CSV = os.path.join("data", "ind_nifty1000EqualWeight_list.csv")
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
        "nifty_1000_csv": NIFTY_1000_LOCAL_CSV,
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

import re
from typing import Iterable

DEFAULT_SECTOR_INDEX = "^NSEI"

# Canonical normalized sector key -> yfinance ticker
_RAW_SECTOR_INDEX_MAP: dict[str, str] = {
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
    # Media & Telecom (fallback/proxy if ^CNXMEDIA / ^CNXIT is preferred)
    "media entertainment & publication": "^NSEI",
    "telecommunication": "^NSEI",
    "communication_services": "^CNXIT",
    # Broader / less-specific NSE hierarchy labels -> proxy/benchmark
    "consumer durables": "^CNXFMCG",
    "consumer services": "^NSEI",
    "services": "^NSEI",
    "textiles": "^NSEI",
    "forest materials": "^CNXMETAL",
    "diversified": "^NSEI",
    "miscellaneous": "^NSEI",
    "conglomerates": "^NSEI",
}


def _normalize_sector(name: str | None) -> str:
    if not name:
        return ""
    s = str(name).strip().lower().replace(",", " ")
    s = re.sub(r"\s+", " ", s)
    return s


SECTOR_INDEX_MAP: dict[str, str] = {
    _normalize_sector(k): v for k, v in _RAW_SECTOR_INDEX_MAP.items()
}


def get_yfinance_sector_index(
    sector: str | None,
    fallback: str = DEFAULT_SECTOR_INDEX,
) -> str:
    """Returns the yfinance index ticker for a given Sector string."""
    key = _normalize_sector(sector)
    return SECTOR_INDEX_MAP.get(key, fallback)


UNIVERSE_750_COLUMNS = [
    "Instrument",
    "LTP",
    "Macro Economic Sector",
    "Sector",
    "Industry",
    "Basic Industry",
    "Broad Based Index",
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

WIDE_HISTORY_TABLE = "action_history_last_week_11m"

MONTH_COLS = ACTION_HISTORY_11M_COLUMNS[1:-1]  # ["Jan", ..., "Dec"]