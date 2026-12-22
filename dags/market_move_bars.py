"""Collect regular-session minute candles for index members, benchmark ETFs, and configured extra tickers."""

from __future__ import annotations

from datetime import timedelta

from airflow.sdk import dag, task
from eventalpha_common import DEFAULT_ARGS, NY, START_DATE, chunk, engine, index_members_path, market_data, settings


@dag(
    schedule="*/15 9-17 * * 1-5",
    start_date=START_DATE,
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["market"],
    doc_md=__doc__,
)
def market_move_bars():
    @task
    def plan(data_interval_end=None) -> list[list[str]]:
        from datetime import UTC, datetime

        from eventalpha.marketdata.storage import ensure_partitions
        from eventalpha.marketdata.universe import collection_symbols

        if not settings().tradier_broker_key:
            return []
        now = datetime.now(UTC)
        db = engine()
        scheduled = data_interval_end or now
        # The four 5 p.m. runs complete the eight-slot closing pass without re-fetching the core universe.
        symbols = collection_symbols(
            db,
            index_members_path(),
            slot=int(scheduled.timestamp()) // 900,
            include_base=scheduled.astimezone(NY).hour < 17,
        )
        ensure_partitions(db, now.date() - timedelta(days=8), now.date() + timedelta(days=7))
        return chunk(symbols, 25)

    @task(max_active_tis_per_dag=2, execution_timeout=timedelta(minutes=14))
    def collect(symbols: list[str], dag_run=None) -> dict:
        from dataclasses import asdict
        from datetime import UTC, datetime

        from sqlalchemy import func, select

        from eventalpha.marketdata.collection import collect_minute_bars, report_unsupported
        from eventalpha.marketdata.storage import store_bars
        from eventalpha.schema import price_bars_minute
        from eventalpha.signals.universe import tradier_symbol

        db = engine()
        provider = market_data()

        def latest(symbol):
            with db.connect() as conn:
                return conn.scalar(
                    select(func.max(price_bars_minute.c.started_at)).where(price_bars_minute.c.symbol == symbol)
                )

        # Unknown symbols are skipped and reported; any other failure raises after the batch.
        result = collect_minute_bars(
            symbols,
            latest=latest,
            fetch=lambda symbol, start, end: provider.minute_bars(tradier_symbol(symbol), start, end),
            store=lambda symbol, bars: store_bars(db, [asdict(bar) | {"symbol": symbol} for bar in bars]),
            end=datetime.now(UTC).replace(second=0, microsecond=0),
        )
        delivered = report_unsupported(settings(), result, "market_move_bars", str(dag_run and dag_run.run_id))
        return result.as_dict() | {"alerted": delivered}

    collect.expand(symbols=plan())


market_move_bars()
