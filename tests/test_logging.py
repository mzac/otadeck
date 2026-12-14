"""Log hygiene: SQL parameters (playlist keys, password hashes) never reach the log, even at DEBUG."""

from __future__ import annotations

import logging


def test_sql_loggers_stay_at_info_or_higher():
    import backend.main  # noqa: F401  (configures logging on import)

    for name in ("aiosqlite", "sqlalchemy", "sqlalchemy.engine"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING
