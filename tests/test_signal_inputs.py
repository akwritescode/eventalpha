"""The signal input queries are point-in-time: nothing ingested or (re)scored after the window
end may leak into a signal. Checked on the SQL and bind parameters, without Postgres."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from eventalpha.signals import inputs

START = datetime(2026, 11, 12, 21, 0, tzinfo=UTC)
END = datetime(2026, 11, 13, 21, 45, tzinfo=UTC)


class _Result:
    def __iter__(self):
        return iter([])

    def scalar_one(self):
        return 0


class _Conn:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.log.append((" ".join(str(sql).split()), params))
        return _Result()


class _Engine:
    def __init__(self):
        self.log: list = []

    def connect(self):
        return _Conn(self.log)


def _latest_scores_cte(sql: str) -> str:
    return re.search(r"latest_scores AS \((.*?)\)\s*SELECT", sql).group(1)


def test_scored_articles_cuts_ingestion_and_scoring_at_window_end():
    eng = _Engine()
    inputs.scored_articles(eng, START, END)
    sql, params = eng.log[0]
    assert params == {"start": START, "end": END}
    cte = _latest_scores_cte(sql)
    # the latest score *as of* the cutoff, so a later rescoring can't replace it
    assert "scored_at <= :end" in cte and "ORDER BY article_id, scored_at DESC" in cte
    main = sql.split(cte)[1]
    assert "a.ingested_at <= :end" in main and "a.updated_at <= :end" in main  # revised later: excluded
    assert "a.published_at > :start AND a.published_at <= :end" in main


def test_unscored_count_is_as_of_window_end():
    eng = _Engine()
    inputs.unscored_count(eng, START, END)
    sql, params = eng.log[0]
    assert params == {"start": START, "end": END}
    assert "a.ingested_at <= :end" in sql and "a.updated_at <= :end" in sql and "s.scored_at <= :end" in sql
