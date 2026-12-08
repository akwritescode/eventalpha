"""Summarize recent SEC filings with Claude Haiku for the feed and move timelines.

Only filings about a ticker we track prices for are summarized: index members, benchmark and
sector ETFs, and config/extra_price_symbols.txt, the same list the minute-bar DAG collects.
Filings by anyone else are skipped, and once a day an ops-chat digest lists those untracked filers
so an admin can decide whether to add them to config/extra_price_symbols.txt.

Only filings published in the last EVENTALPHA_SEC_SUMMARY_LOOKBACK_DAYS (default 30) are summarized,
so turning this on, or changing EVENTALPHA_SEC_SUMMARY_MODEL, never reprocesses the whole history.
A filing whose answer is unusable is retried up to three times; rate limits, overload and network
failures are retried on later runs without counting against that.
"""

from __future__ import annotations

from datetime import timedelta

from airflow.sdk import dag, task
from eventalpha_common import DEFAULT_ARGS, START_DATE, engine, index_members_path, settings


def _since(days_env: str = "EVENTALPHA_SEC_SUMMARY_LOOKBACK_DAYS"):
    import os
    from datetime import UTC, datetime

    return datetime.now(UTC) - timedelta(days=int(os.getenv(days_env, "30")))


@dag(
    schedule="*/15 * * * *",
    start_date=START_DATE,
    catchup=False,
    is_paused_upon_creation=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["sec", "summaries"],
    doc_md=__doc__,
)
def summarize_sec_filings():
    @task(execution_timeout=timedelta(minutes=12))
    def summarize_pending() -> int:
        import asyncio
        import logging
        import os

        import anthropic
        from sqlalchemy import func
        from sqlalchemy.dialects.postgresql import insert

        from eventalpha.marketdata.universe import price_symbols
        from eventalpha.schema import sec_filing_summaries as summaries
        from eventalpha.sec.summary import TransientSummaryError, pending_filings, summarize_filing

        log = logging.getLogger(__name__)

        key = os.getenv("ANTHROPIC_API_KEY")
        if not key:
            return 0
        model = os.getenv("EVENTALPHA_SEC_SUMMARY_MODEL", "claude-haiku-5-5")
        db = engine()
        with db.connect() as conn:
            pending = pending_filings(conn, model, price_symbols(index_members_path()), _since())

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

    @task(execution_timeout=timedelta(minutes=5))
    def report_untracked() -> int:
        """Daily ops digest of SEC filers we don't track prices for (and so don't summarize)."""
        import logging
        import os

        import redis

        from eventalpha.alerts import send_telegram
        from eventalpha.marketdata.universe import price_symbols
        from eventalpha.sec.untracked import claim_digest, format_digest, release_digest, untracked_filers

        config = settings()
        if not config.redis_url:  # no way to remember what was reported: stay quiet, never spam
            logging.getLogger(__name__).info("untracked SEC filer digest skipped: REDIS_URL unset")
            return 0
        with engine().connect() as conn:
            filers = untracked_filers(conn, price_symbols(index_members_path()), _since())
        with redis.Redis.from_url(config.redis_url, decode_responses=True) as r:
            reported, remaining = claim_digest(r, filers)
            if not reported:
                return 0
            days = int(os.getenv("EVENTALPHA_SEC_SUMMARY_LOOKBACK_DAYS", "30"))
            if not send_telegram(config, format_digest(reported, remaining, days), ops=True):
                release_digest(r, reported)  # not delivered: the next run tries again
                return 0
        return len(reported)

    summarize_pending()
    report_untracked()


summarize_sec_filings()
