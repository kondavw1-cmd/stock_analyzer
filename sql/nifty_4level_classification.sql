DROP TABLE IF EXISTS public.nifty_4level_classification;

CREATE TABLE IF NOT EXISTS public.nifty_4level_classification (
    "Instrument" TEXT PRIMARY KEY,
    "Macro Economic Sector" TEXT,
    "Sector" TEXT,
    "Industry" TEXT,
    "Basic Industry" TEXT,
    "Created At" DATE NOT NULL DEFAULT CURRENT_DATE,
    "Last Updated At" DATE NOT NULL DEFAULT CURRENT_DATE
);

CREATE INDEX IF NOT EXISTS idx_nifty_macro_sector
    ON public.nifty_4level_classification ("Macro Economic Sector");

CREATE INDEX IF NOT EXISTS idx_nifty_sector
    ON public.nifty_4level_classification ("Sector");