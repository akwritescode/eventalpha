"""Persist JEV scores for the web article training archive."""

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import Connection, bindparam, func, update

from eventalpha.schema import web_article_observations as archive


def store_jev_scores(conn: Connection, scores: Sequence[Mapping[str, Any]]) -> None:
    if scores:
        conn.execute(
            update(archive)
            .where(archive.c.id == bindparam("row_id"))
            .values(
                jev_sentiment=bindparam("jev_sentiment"),
                jev_scores=bindparam("jev_scores"),
                jev_model=bindparam("jev_model"),
                jev_questions_version=bindparam("jev_questions_version"),
                jev_scored_at=func.now(),
            ),
            scores,
        )
