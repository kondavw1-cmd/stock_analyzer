# 📈 Stock Analyzer & Portfolio Engine

An automated Python-based equity screening, portfolio tracking, and technical monitoring platform for NSE universes (Nifty 750, Nifty 1000 / ex-750, and multi-universe groups). It combines FIFO trade journal reconciliation, a Streamlit portfolio dashboard with live LTP/EMA overlays, **Supabase** persistence, multi-tab Excel reporting, and scheduled monitoring/alerts.

## Architecture Flowcharts

### 1. System & Data Flow

```mermaid
flowchart LR
    subgraph Sources["External & Local Inputs"]
        TB["Zerodha Tradebook CSV<br/>(data/tradebook-DIZ015-EQ.csv)"]
        YF["Yahoo Finance (.NS)<br/>5d LTP & 3mo Daily Candles"]
        ALLOC["Allocations Config<br/>(data/universe_allocations.json)"]
    end

    subgraph Ingestion["Ingestion & Persistence"]
        PIPE["src/pipeline/*<br/>(universe_builder, journals,<br/>snapshots, sync_and_notify)"]
        DB["Supabase / PostgreSQL<br/>(sql/*.sql, src/db/*)"]
    end

    subgraph Engines["Domain & Monitoring"]
        ANA["src/analytics/*<br/>(momentum, scoring,<br/>hierarchy, action_history)"]
        TRD["src/trading/charges.py<br/>(brokerage & taxes)"]
        MON["src/monitors/* & monitor_cli.py<br/>(evaluators, dispatcher, runner)"]
    end

    subgraph UI["Streamlit Dashboard (app.py / main.py)"]
        PAGES["src/ui/pages/*<br/>(Open Positions, Closed History,<br/>Sector Momentum, etc.)"]
        LTP["open_positions_ltp.py<br/>(manual refresh + P&L/SL recalc)"]
        EMA["open_positions_ema.py<br/>(LTP-aware 5/13/26 EMA join)"]
        STYLE["src/ui/styling.py<br/>(Indian fmt, KPIs, cell maps)"]
    end

    TB --> PIPE --> DB
    ALLOC --> PAGES
    DB --> ANA --> DB
    DB --> PAGES
    YF <--> LTP
    YF <--> EMA
    DB --> MON --> YF
    LTP --> PAGES
    EMA --> PAGES
    TRD --> PAGES
    STYLE --> PAGES
```

### 2. `Open Positions` Render & Refresh Sequence

```mermaid
flowchart TD
    A["Select Group in Sidebar<br/>(default: 📂 Open Positions)"] --> B["Load Universe & Action Map<br/>(config/settings.py, supabase_repo.py)"]
    B --> C["Fetch Open & Closed Tables<br/>Filter to Group Symbols"]
    C --> D["Build View<br/>(Zerodha Consolidated or FIFO Lots)"]
    D --> E["Attach Action & Initial Price Action"]
    E --> F{"Clicked 'Refresh Daily LTP'?"}
    F -- "Yes" --> G["Fetch 5d .NS Prices via yfinance<br/>Update LTP, Cur. val, P&L, Net chg., SL"]
    F -- "No" --> H["Keep Existing / Session LTP"]
    G --> I["Recalculate Holdings & Price Action"]
    H --> I
    I --> J["Compute Defined SL [RISK]<br/>(universe_allocations.json + sizing.py)"]
    J --> K["EMA Breakdown Join<br/>(session candles or 12h IST-cached 3mo<br/>candles + latest LTP vs 5/13/26 EMA)"]
    K --> L["Render KPIs, Filters, Styled Table<br/>& Scoped Monthly Action History"]
```

## 🚀 Key Features

- **Multi-Universe Screening & Hierarchy Scoring**: Evaluates momentum, liquidity, market-cap tier bounds, and 4-level NSE industry classifications across Nifty 750 and Nifty 1000 (ex-750) universes.
- **FIFO Trade Journal & P&L Reconciliation**: Parses Zerodha tradebook exports and separates open, partial-open, partial-closed, and closed lots with statutory brokerage/tax modeling (`src/trading/charges.py`).
- **Interactive Streamlit Portfolio Dashboard**:
  - Defaults to `📂 Open Positions` with `Zerodha Consolidated` and `FIFO Lots (Detailed)` views.
  - Per-universe `Defined SL [RISK]` sizing driven by `data/universe_allocations.json`.
  - Manual **Refresh Daily LTP** (`src/ui/open_positions_ltp.py`) fetching 5-day `.NS` prices without auto-fetching on every rerun, plus IST status timestamps.
  - Independent LTP-aware **5/13/26 EMA Breakdown** evaluation (`src/ui/open_positions_ema.py`) with 12-hour IST-cached 3-month candle fallbacks.
- **Supabase Cloud Sync & SQL Schemas**: Case-sensitive PostgreSQL/Supabase schemas and views under `sql/`, with repository/storage helpers in `src/db/`.
- **Reporting & Alerting**: Multi-sheet Excel workbook generation (`src/reporting/excel_generator.py`), remarks editing, and monitor dispatchers (`src/monitors/dispatcher.py`, `src/notifications/notifications.py`).
- **Automated Pipelines & CLI**: Scheduled GitHub Actions workflows (`.github/workflows/`) alongside `main.py` / `app.py` and `monitor_cli.py`.

## 🛠️ Tech Stack & Architecture

- **Language**: Python 3.10+
- **Package Manager**: `uv`
- **UI & Data**: `streamlit`, `pandas`, `yfinance`
- **Database & Backend**: Supabase (PostgreSQL schemas & storage buckets)
- **Automation**: GitHub Actions + CLI runners (`monitor_cli.py`)

## 📁 Project Structure

```text
stock_analyzer/
├── .github/                                  # CI/CD & scheduled GitHub Actions automation
│   └── workflows/                            # Workflow definitions
│       ├── daily_monitor_pipeline.yml        # Daily position/EMA/SL/ATH monitor workflow
│       └── main_pipeline.yml                 # Main ingestion, scoring & journal sync workflow
├── .streamlit/                               # Streamlit local config directory
│   └── secrets.toml                          # Local Streamlit secrets (gitignored)
├── config/                                   # Static configuration & action rules
│   ├── __init__.py                           # Config package exports
│   ├── corporate_actions.py                  # Split, bonus & corporate-action adjustments
│   └── settings.py                           # Universe groups, table names & MONTH_COLS
├── data/                                     # Local exports, caches & persisted sizing
│   ├── cache/                                # Local disk cache for intermediate fetches
│   ├── tradebook-DIZ015-EQ.csv               # Zerodha equity tradebook export
│   └── universe_allocations.json             # Persisted capital, allocation % & risk %
├── sql/                                      # Supabase / PostgreSQL schemas & views
│   ├── action_history_last_week_11m.sql      # Rolling action history schema/query
│   ├── closed_journal.sql                    # Realized closed trades & P&L journal
│   ├── hierarchy_momentum_history_750.sql    # Sector/industry momentum history (750)
│   ├── hierarchy_momentum_history_751_1000.sql # Momentum history (751-1000 / ex-750)
│   ├── nifty_4level_classification.sql         # 4-tier NSE industry hierarchy mapping
│   ├── open_partial_journal.sql              # Open & partially closed FIFO positions
│   ├── universe_750_scores.sql               # Nifty 750 momentum & composite scores
│   ├── universe_1000_ex_750_scores.sql       # Nifty 1000 ex-750 scores
│   └── user_profiles.sql                     # User accounts, roles & group permissions
├── src/                                      # Application source code
│   ├── __init__.py                           # Root source package marker
│   ├── analytics/                            # Scoring, hierarchy & momentum engines
│   │   ├── __init__.py                       # Analytics package exports
│   │   ├── action_history.py                 # Normalizes monthly action transitions
│   │   ├── momentum.py                       # Multi-timeframe momentum calculations
│   │   ├── pipeline_hierarchy.py             # Aggregates metrics up 4-level hierarchy
│   │   └── scoring_engine.py                 # Computes composite universe scores
│   ├── data_engine/                          # Ingestion, parsing & market data clients
│   │   ├── __init__.py                       # Data engine package exports
│   │   ├── market_data.py                    # OHLCV normalization & calendar helpers
│   │   ├── tradebook_parser.py               # Parses Zerodha CSVs for FIFO matching
│   │   └── yahoo_fetcher.py                  # Shared yfinance client for NSE tickers
│   ├── db/                                   # Database clients & repository layer
│   │   ├── __init__.py                       # DB package exports
│   │   ├── database.py                       # Local SQLite / persistence helpers
│   │   ├── supabase_client.py                # Initializes & caches Supabase client
│   │   ├── supabase_repo.py                  # CRUD/query helpers for journals & universes
│   │   └── supabase_storage.py               # Storage bucket upload/download helpers
│   ├── monitors/                             # Live/scheduled rule-based monitors
│   │   ├── evaluators/                       # Individual monitor rule evaluators
│   │   │   ├── __init__.py                   # Evaluator exports
│   │   │   ├── ath_breakout.py               # All-time-high breakout detector
│   │   │   ├── ema_breakdown.py              # 5/13/26 EMA breakdown evaluator
│   │   │   └── stop_loss.py                  # Stop-loss breach & proximity evaluator
│   │   ├── __init__.py                       # Monitors package exports
│   │   ├── config.py                         # Monitor thresholds & timeframe settings
│   │   ├── dispatcher.py                     # Routes alerts to notification channels
│   │   ├── market_adapter.py                 # Candle adapter & pure compute_emas()
│   │   ├── runner.py                         # Orchestrates monitor evaluation passes
│   │   └── sources.py                        # Monitor dataclasses (OpenPosition) & loaders
│   ├── notifications/                        # Outbound alert formatting & delivery
│   │   ├── __init__.py                       # Notifications package exports
│   │   └── notifications.py                  # Formats & sends Discord/email/webhook alerts
│   ├── pipeline/                             # ETL, FIFO journals & sync orchestration
│   │   ├── __init__.py                       # Pipeline package exports
│   │   ├── checkpoints.py                    # Resumable run state & idempotency markers
│   │   ├── journals.py                       # Rebuilds FIFO open/partial/closed journals
│   │   ├── logging_utils.py                  # Structured pipeline logging
│   │   ├── momentum_snapshots.py             # Captures periodic momentum snapshots
│   │   ├── runner.py                         # End-to-end data pipeline runner
│   │   ├── sync_and_notify.py                # Syncs outputs to Supabase & triggers alerts
│   │   └── universe_builder.py               # Builds Nifty 750/1000 constituent lists
│   ├── reporting/                            # Workbooks & analyst notes
│   │   ├── __init__.py                       # Reporting package exports
│   │   ├── excel_generator.py                # Builds multi-sheet Excel reports
│   │   └── remarks_editor.py                 # Manages journal remarks & notes
│   ├── trading/                              # Trade cost & execution math
│   │   ├── __init__.py                       # Trading package exports
│   │   └── charges.py                        # Statutory brokerage, STT & tax calculator
│   ├── ui/                                   # Streamlit dashboard & components
│   │   ├── pages/                            # Multi-page dashboard views
│   │   │   ├── classification_page.py        # Inspects 4-level NSE classifications
│   │   │   ├── closed_history_page.py        # Realized trades ledger & win/loss stats
│   │   │   ├── open_positions_page.py        # Open holdings, SL/EMA joins & history
│   │   │   ├── pipeline_runs_page.py         # Pipeline run history & checkpoints
│   │   │   ├── sector_momentum_page.py       # Full-page sector momentum explorer
│   │   │   └── tradebook_upload_page.py      # CSV upload & FIFO journal ingestion
│   │   ├── sector_momentum/                  # Sector momentum sub-views & sizing
│   │   │   ├── constants.py                  # Timeframes, thresholds & labels
│   │   │   ├── constituents_view.py          # Stock-level table inside a sector
│   │   │   ├── data.py                       # Fetches & shapes hierarchy DataFrames
│   │   │   ├── progression_view.py           # Rank/score progression visuals
│   │   │   └── sizing.py                     # Position sizing & Defined SL [RISK] math
│   │   ├── __init__.py                       # UI package exports
│   │   ├── allocation_config.py              # Reads/writes universe_allocations.json
│   │   ├── auth.py                           # Session auth, roles & group scoping
│   │   ├── common.py                         # Symbol normalization & table helpers
│   │   ├── components.py                     # Shared page headers & KPI strips
│   │   ├── open_positions_ema.py             # LTP-aware 5/13/26 EMA join & IST cache
│   │   ├── open_positions_ltp.py             # Manual LTP refresh & P&L/SL recalc
│   │   ├── portfolio_views.py                # Consolidated & FIFO lot view builders
│   │   ├── sector_momentum_tab.py            # Embedded sector momentum tab
│   │   ├── sidebar_position_sizing.py        # Sidebar capital/allocation/risk controls
│   │   ├── sidebar.py                        # Group selector & navigation state
│   │   └── styling.py                        # Indian formatting, KPI CSS & cell stylers
│   └── utils/                                # Shared utilities
│       ├── __init__.py                       # Utils package exports
│       ├── cli.py                            # CLI argument parsing helpers
│       ├── common.py                         # General-purpose utilities
│       ├── formatting.py                     # Numeric, date & label formatters
│       └── helpers.py                        # Internal helper functions
├── .env                                      # Local environment variables (gitignored)
├── .gitignore                                # Git ignore rules
├── .python-version                           # Target Python version pin
├── app.py                                    # Streamlit dashboard entrypoint
├── main.py                                   # Primary/alternate CLI & Streamlit entrypoint
├── monitor_cli.py                            # Standalone CLI runner for monitors
├── pyproject.toml                            # Dependencies & project metadata
├── README.md                                 # System documentation
├── requirements.txt                          # Pip fallback requirements
├── uv_commands_reference_guide.md            # Reference notes for uv commands
└── uv.lock                                   # Locked uv dependency graph
```

## 📊 Database Schemas (Supabase)

Core SQL definitions in `sql/` cover:

1. **Journals**: `open_partial_journal.sql` and `closed_journal.sql` for FIFO open/partial lots and realized trades.
2. **Universe Scores & Hierarchy**: `universe_750_scores.sql`, `universe_1000_ex_750_scores.sql`, `hierarchy_momentum_history_750.sql`, `hierarchy_momentum_history_751_1000.sql`, and `nifty_4level_classification.sql`.
3. **Action History & Profiles**: `action_history_last_week_11m.sql` and `user_profiles.sql`.

## ⚙️ Configuration & Environment Variables

Create a `.env` file (and populate `.streamlit/secrets.toml` for local UI runs):

```env
SUPABASE_URL=your_supabase_project_url
SUPABASE_KEY=your_supabase_service_role_or_anon_key
DISCORD_WEBHOOK_URL=your_discord_webhook_url
GMAIL_SENDER_EMAIL=your_email@gmail.com
```

## 🔔 Monitoring & Alert Rules

- **Stop-Loss & Price Action** (`src/ui/styling.py`, `src/monitors/evaluators/stop_loss.py`): Flags `🚨 Exit (SL Hit)`, `⚠️ Near SL` (within buffer of `Defined SL [RISK]`), and `🎯 Trail / Trim`.
- **EMA Breakdown** (`src/ui/open_positions_ema.py`, `src/monitors/evaluators/ema_breakdown.py`): Checks live/refreshed LTP against 5/13/26 EMAs (`Below 5`, `Below 5/13`, `Below 5/13/26`, or `Above 5/13/26`).
- **ATH Breakouts** (`src/monitors/evaluators/ath_breakout.py`): Detects all-time-high breakout alerts during monitor runs.

## ▶️ Running the Pipeline & Dashboard

```bash
# Run the Streamlit dashboard
uv run streamlit run main.py

# Run monitors via CLI
uv run python monitor_cli.py
```

### Execution Flow:

1. **Universe & Ingestion**: Loads group definitions (`config/settings.py`), tradebooks, and Supabase tables.
2. **FIFO & Risk Calculation**: Builds consolidated or FIFO lot views and attaches `Defined SL [RISK]`.
3. **LTP & EMA Overlay**: Refreshes 5-day `.NS` LTP on demand, recalculates P&L/Net chg., and joins 5/13/26 EMA status.
4. **Reporting & Alerts**: Exports Excel reports, syncs updates, and dispatches monitor alerts.