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

# Debug & Testing Toggles
DEBUG_MODE = True  # Set to False when running the full production Nifty 750 pipeline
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

OUTPUT_EXCEL_FILE = os.path.join(
    "data", f"Portfolio_Analysis_Master_{CURRENT_RUN_DATE}.xlsx"
)
BENCHMARK_TICKER = "^CRSLDX"  # Nifty 500 Index
RISK_FREE_RATE_ANNUAL = 0.065  # 6.5% Annual Risk-Free Rate India Baseline
CHUNK_SIZE = 50  # Optimal chunk size to avoid yfinance timeouts
TOTAL_CAPITAL = 150000.0
ALLOCATION_PCT = 0.065

# Mapping of standard sectors to their respective NSE Sectoral Index Symbols
SECTOR_INDEX_MAP = {
    # Financials (Banks, NBFCs, Insurance)
    "FINANCIAL_SERVICES": "^CNXFIN",
    "FINANCIAL": "^CNXFIN",

    # Technology (IT Services, Software)
    "TECHNOLOGY": "^CNXIT",

    # Energy (Oil & Gas, Coal, Petroleum)
    "ENERGY": "^CNXENERGY",

    # Utilities (Power Generation, Transmission, Gas Distribution)
    "UTILITIES": "^CNXENERGY",  # Best fit as Nifty Energy contains major power utilities (NTPC, PowerGrid)

    # Consumer Cyclical (Auto, Auto Ancillaries, Retail)
    "CONSUMER_CYCLICAL": "^CNXAUTO",
    "AUTO": "^CNXAUTO",

    # Consumer Defensive (FMCG, Food, Personal Care)
    "CONSUMER_DEFENSIVE": "^CNXFMCG",
    "FMCG": "^CNXFMCG",

    # Healthcare (Pharma, Hospitals, Diagnostics)
    "HEALTHCARE": "^CNXPHARMA",

    # Industrials (Capital Goods, Engineering, Construction, Logistics)
    "INDUSTRIALS": "^CNXINFRA",  # Nifty Infrastructure is the closest liquid proxy for industrial growth

    # Basic Materials (Metals, Mining, Chemicals, Cement)
    "BASIC_MATERIALS": "^CNXMETAL",  # Nifty Metal is the closest liquid proxy

    # Real Estate (Realty, Developers)
    "REAL_ESTATE": "^CNXREALTY",

    # Communication Services (Telecom, Media, Entertainment)
    "COMMUNICATION_SERVICES": "^CNXIT",  # Often grouped with Tech, or falls back to Nifty 500 if preferred
   
    # Fallback for Conglomerates, Miscellaneous, or Unclassified stocks
    "MISCELLANEOUS": "^CRSLDX",
    "CONGLOMERATES": "^CRSLDX"
}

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
