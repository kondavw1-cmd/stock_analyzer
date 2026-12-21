from __future__ import annotations

import logging
import time
from dataclasses import dataclass


def log_stage(logger: logging.Logger, title: str) -> None:
    logger.info("=====================================================================")
    logger.info("%s", title)
    logger.info("=====================================================================")


@dataclass
class StageTimer:
    logger: logging.Logger
    label: str
    start: float = 0.0

    def __enter__(self) -> StageTimer:
        self.start = time.perf_counter()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        elapsed = time.perf_counter() - self.start
        if exc_type is None:
            self.logger.info("[Done] %s in %.2fs", self.label, elapsed)
        else:
            self.logger.error("[Failed] %s after %.2fs: %s", self.label, elapsed, exc_val)