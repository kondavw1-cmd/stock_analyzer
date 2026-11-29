CREATE TABLE IF NOT EXISTS public.action_history_last_week_11m (
    "Instrument" TEXT PRIMARY KEY NOT NULL,
    "Jan" TEXT,
    "Feb" TEXT,
    "Mar" TEXT,
    "Apr" TEXT,
    "May" TEXT,
    "Jun" TEXT,
    "Jul" TEXT,
    "Aug" TEXT,
    "Sep" TEXT,
    "Oct" TEXT,
    "Nov" TEXT,
    "Dec" TEXT,
    "Last Updated At" VARCHAR(10)
);

CREATE INDEX IF NOT EXISTS idx_action_history_last_week_11m_updated
    ON public.action_history_last_week_11m ("Last Updated At");