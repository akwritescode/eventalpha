"""Summarize recent SEC filings with Claude Haiku for the feed and move timelines.

Only filings published in the last EVENTALPHA_SEC_SUMMARY_LOOKBACK_DAYS (default 30) are summarized,
so turning this on, or changing EVENTALPHA_SEC_SUMMARY_MODEL, never reprocesses the whole history.
A filing whose answer is unusable is retried up to three times; rate limits, overload and network
failures are retried on later runs without counting against that.
"""

from __future__ import annotations

from datetime import timedelta

from airflow.sdk import dag, task
from eventalpha_common import DEFAULT_ARGS, START_DATE, engine


@dag(
    schedule="*/15 * * * *",
    start_date=START_DATE,
    catchup=False,
    is_paused_upon_creation=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["sec", "summaries"],
)
def summarize_sec_filings():
    @task(execution_timeout=timedelta(minutes=12))
    def summarize_pending() -> int:
        import asyncio
        import logging
        import os
        from datetime import UTC, datetime

        import anthropic
        from sqlalchemy import and_, func, or_, select
        from sqlalchemy.dialects.postgresql import insert

        from eventalpha.schema import articles
        from eventalpha.schema import sec_filing_summaries as summaries
        from eventalpha.sec.summary import TransientSummaryError, summarize_filing

        log = logging.getLogger(__name__)

        key = os.getenv("ANTHROPIC_API_KEY")
        if not key:
            return 0
        model = os.getenv("EVENTALPHA_SEC_SUMMARY_MODEL", "claude-haiku-5-5")
        since = datetime.now(UTC) - timedelta(days=int(os.getenv("EVENTALPHA_SEC_SUMMARY_LOOKBACK_DAYS", "30")))
        db = engine()
        same_version = and_(
            summaries.c.article_id == articles.c.id,
            summaries.c.content_hash == articles.c.content_hash,
            summaries.c.model == model,
        )
        with db.connect() as conn:
            pending = conn.execute(
                select(
                    articles.c.id,
                    articles.c.content_hash,
                    articles.c.title,
                    articles.c.body,
                    func.coalesce(summaries.c.attempts, 0).label("attempts"),
                )
                .select_from(articles.outerjoin(summaries, same_version))
                .where(
                    articles.c.source == "sec_edgar",
                    articles.c.published_at >= since,
                    func.length(func.btrim(articles.c.body)) > 0,
                    or_(summaries.c.article_id.is_(None), summaries.c.attempts.between(1, 2)),
                )
                .order_by(func.coalesce(summaries.c.attempts, 0), articles.c.published_at.desc())
                .limit(40)
            ).all()

        async def summarize_all() -> list[dict]:
            limit = asyncio.Semaphore(4)
            # The SDK retries 408/409/429/5xx and connection errors with backoff before raising.
            async with anthropic.AsyncAnthropic(api_key=key, max_retries=4, timeout=60) as client:

                async def summarize(row) -> dict | None:
                    saved = {"article_id": row.id, "content_hash": row.content_hash, "model": model}
                    async with limit:
                        try:
                            summary, material = await summarize_filing(client, model, row.title, row.body)
                            return saved | {"summary": summary, "material_disclosure": material, "attempts": 0}
                        except TransientSummaryError as exc:
                            log.warning("SEC summary deferred for article %s (%s)", row.id, exc)
                            return None  # untouched: picked up again next run, attempts unchanged
                        except ValueError as exc:
                            log.warning("SEC summary failed for article %s (%s)", row.id, exc)
                            return saved | {"summary": None, "material_disclosure": False, "attempts": row.attempts + 1}

                return [result for result in await asyncio.gather(*(summarize(row) for row in pending)) if result]

        if not pending:
            return 0
        results = asyncio.run(summarize_all())
        if not results:
            return 0
        statement = insert(summaries)
        with db.begin() as conn:
            conn.execute(
                statement.on_conflict_do_update(
                    index_elements=[summaries.c.article_id],
                    set_={
                        "content_hash": statement.excluded.content_hash,
                        "model": statement.excluded.model,
                        "summary": statement.excluded.summary,
                        "material_disclosure": statement.excluded.material_disclosure,
                        "attempts": statement.excluded.attempts,
                        "generated_at": func.now(),
                    },
                ),
                results,
            )
        return sum(row["summary"] is not None for row in results)

    summarize_pending()


summarize_sec_filings()
