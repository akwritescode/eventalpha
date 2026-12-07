"""Add JEV sentiment to archived web excerpts without publishing them to the feed."""

from __future__ import annotations

from datetime import timedelta

from airflow.sdk import dag, task
from eventalpha_common import DEFAULT_ARGS, START_DATE, engine, settings


@dag(
    schedule="20 * * * *",
    start_date=START_DATE,
    catchup=False,
    is_paused_upon_creation=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["classification"],
)
def classify_web_article_archive():
    @task(pool="classifier_api", execution_timeout=timedelta(minutes=10))
    def score_pending() -> int:
        import asyncio
        import logging
        import os

        from sqlalchemy import delete, func, select, update

        from eventalpha.classification import QUESTIONS, QUESTIONS_VERSION, ClassifierError, create_classifier
        from eventalpha.schema import web_article_observations as archive
        from eventalpha.web_article_archive import store_jev_scores

        db = engine()
        with db.begin() as conn:
            conn.execute(delete(archive).where(archive.c.observed_at < func.now() - timedelta(days=90)))
            if not os.environ.get("TYPESAFE_API_KEY"):
                return 0
            pending = (
                conn.execute(
                    select(archive.c.id, archive.c.ticker, archive.c.title, archive.c.excerpt)
                    .where(archive.c.jev_scored_at.is_(None), archive.c.jev_attempts < 3)
                    .order_by(archive.c.jev_attempts, archive.c.id)
                    .limit(100)
                )
                .mappings()
                .all()
            )
        if not pending:
            return 0

        async def classify() -> list[dict]:
            config = settings()
            classifier = create_classifier(
                "typesafe", config.classifier_model if config.classifier_provider == "typesafe" else None
            )
            limit = asyncio.Semaphore(8)

            async def score(row) -> dict | None:
                async with limit:
                    try:
                        result = await classifier.classify(
                            f"Target ticker: {row.ticker}\nHeadline: {row.title}\nArticle excerpt:\n{row.excerpt}",
                            {"sentiment": QUESTIONS["sentiment"]},
                        )
                        sentiment = result.choices["sentiment"]
                    except (ClassifierError, KeyError) as exc:
                        logging.getLogger(__name__).warning(
                            "JEV sentiment failed for archive row %s (%s)", row.id, type(exc).__name__
                        )
                        return None
                    return {
                        "row_id": row.id,
                        "jev_sentiment": sentiment.label,
                        "jev_scores": dict(sentiment.probabilities),
                        "jev_model": result.model_id,
                        "jev_questions_version": QUESTIONS_VERSION,
                    }

            try:
                return [item for item in await asyncio.gather(*(score(row) for row in pending)) if item is not None]
            finally:
                await classifier.aclose()

        scores = asyncio.run(classify())
        scored_ids = {row["row_id"] for row in scores}
        failed_ids = [row.id for row in pending if row.id not in scored_ids]
        with db.begin() as conn:
            store_jev_scores(conn, scores)
            if failed_ids:
                conn.execute(
                    update(archive).where(archive.c.id.in_(failed_ids)).values(jev_attempts=archive.c.jev_attempts + 1)
                )
        return len(scores)

    score_pending()


classify_web_article_archive()
