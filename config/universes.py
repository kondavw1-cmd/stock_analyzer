from __future__ import annotations

from pathlib import Path
from typing import Dict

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

COMMON_PAGES = [
    "⚙️ Pipeline Runs",
    "📁 Tradebook Upload",
    "🏷️ 4-Level Classification",
]

CLASSIFICATION_TABLE = "stock_classification_4level"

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