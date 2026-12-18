CREATE TABLE IF NOT EXISTS public.hierarchy_momentum_history_751_1000 (
    snapshot_week           TEXT             NOT NULL,
    week_end_date           DATE             NOT NULL,
    tier                    TEXT             NOT NULL,
    group_name              TEXT             NOT NULL,
    stock_count             INTEGER          NOT NULL DEFAULT 0,
    add_action_count        INTEGER          NOT NULL DEFAULT 0,
    buy_action_pct          NUMERIC(8, 2),
    avg_review_score        NUMERIC(10, 4),
    avg_nifty_alpha         NUMERIC(10, 2),
    qoq_profit_growth_pct   NUMERIC(10, 2),
    wow_review_score_delta  NUMERIC(10, 4),
    rank_change             INTEGER,
    leadership_score        NUMERIC(8, 2),
    leadership_rank         INTEGER,
    leadership_status       TEXT,
    updated_at              TIMESTAMPTZ      NOT NULL DEFAULT NOW(),

    CONSTRAINT hierarchy_momentum_history_751_1000_pkey
        PRIMARY KEY (week_end_date, tier, group_name),

    CONSTRAINT hierarchy_momentum_history_751_1000_tier_check
        CHECK (tier IN ('MACRO_ECONOMIC_SECTOR', 'SECTOR', 'INDUSTRY', 'BASIC_INDUSTRY')),

    CONSTRAINT hierarchy_momentum_history_751_1000_status_check
        CHECK (
            leadership_status IS NULL
            OR leadership_status IN ('LEADER', 'IMPROVING', 'LAGGING')
        ),

    CONSTRAINT hierarchy_momentum_history_751_1000_score_gate_check
        CHECK (
            leadership_status IS DISTINCT FROM 'LEADER'
            OR (leadership_score IS NOT NULL AND leadership_score >= 55.0)
        )
);

CREATE INDEX IF NOT EXISTS idx_hmh_tier_week_end
    ON public.hierarchy_momentum_history_751_1000 (tier, week_end_date DESC);

CREATE INDEX IF NOT EXISTS idx_hmh_week_end_date
    ON public.hierarchy_momentum_history_751_1000 (week_end_date DESC);

CREATE INDEX IF NOT EXISTS idx_hmh_tier_group_date
    ON public.hierarchy_momentum_history_751_1000 (tier, group_name, week_end_date ASC);

CREATE INDEX IF NOT EXISTS idx_hmh_status_score
    ON public.hierarchy_momentum_history_751_1000 (leadership_status, leadership_score DESC);