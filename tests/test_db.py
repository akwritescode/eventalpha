"""Database code against a real Postgres 18, with the schema built by the Alembic migrations
(the same pattern as the API's Testcontainers tests). Needs Docker; without it the tests are
skipped locally and fail in CI (CI=true), so coverage never silently drops."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Engine, text

from eventalpha import db
from eventalpha.models import Article
from eventalpha.signals import inputs

MODEL, QV = "fake:model-1", "v1"


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    try:
        from testcontainers.community.postgres import PostgresContainer

        container = PostgresContainer("postgres:18", driver="psycopg").start()
    except Exception as exc:  # Docker not available
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Postgres container unavailable: {exc}")
    try:
        url = container.get_connection_url()
        from alembic import command
        from alembic.config import Config

        old = os.environ.get("EVENTALPHA_DATABASE_URL")
        os.environ["EVENTALPHA_DATABASE_URL"] = url
        try:
            command.upgrade(Config("alembic.ini"), "head")  # the real migrations, not create_all
        finally:
            if old is None:
                os.environ.pop("EVENTALPHA_DATABASE_URL", None)
            else:
                os.environ["EVENTALPHA_DATABASE_URL"] = old
        eng = db.make_engine(url)
        yield eng
        eng.dispose()
    finally:
        container.stop()


@pytest.fixture(autouse=True)
def clean(engine: Engine) -> Iterator[None]:
    yield
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE articles, article_scores, insider_transactions, econ_events CASCADE"))


def article(n: int, published: datetime, body: str = "text") -> Article:
    return Article(
        source="rss:test",
        source_id=f"item-{n}",
        url=f"https://example.com/{n}",
        title=f"Item {n}",
        body=body,
        published_at=published,
    )


def test_upsert_articles_inserts_then_updates_only_changed_content(engine: Engine):
    t = datetime(2026, 11, 13, 15, tzinfo=UTC)
    assert db.upsert_articles(engine, [article(1, t), article(2, t)]) == {"inserted": 2, "updated": 0}
    assert db.upsert_articles(engine, [article(1, t), article(2, t)]) == {"inserted": 0, "updated": 0}
    assert db.upsert_articles(engine, [article(1, t, body="revised"), article(3, t)]) == {"inserted": 1, "updated": 1}


def test_upsert_rows_overwrites_on_key_and_rejects_mixed_columns(engine: Engine):
    row = {
        "source": "bls",
        "event_key": "cpi-2026-11",
        "title": "CPI",
        "event_date": date(2026, 12, 10),
        "importance": "high",
    }
    assert db.upsert_rows(engine, "econ_events", [row], key=["source", "event_key"]) == 1
    db.upsert_rows(engine, "econ_events", [row | {"title": "Consumer Price Index"}], key=["source", "event_key"])
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM econ_events")).scalars().all() == ["Consumer Price Index"]
    with pytest.raises(ValueError, match="same columns"):
        db.upsert_rows(
            engine,
            "econ_events",
            [row, {k: v for k, v in row.items() if k != "importance"}],
            key=["source", "event_key"],
        )


def test_scoring_queue_takes_mostly_newest_but_drains_the_oldest(engine: Engine):
    start = datetime(2026, 11, 1, tzinfo=UTC)
    db.upsert_articles(engine, [article(n, start + timedelta(hours=n)) for n in range(8)])
    with engine.connect() as conn:
        by_n = dict(conn.execute(text("SELECT source_id, id FROM articles")).tuples().all())
    picked = db.select_unscored_ids(engine, MODEL, QV, limit=4)
    # 3 newest (items 7, 6, 5) + 1 oldest (item 0): the backlog still moves.
    assert picked == [by_n["item-7"], by_n["item-6"], by_n["item-5"], by_n["item-0"]]


def score(article_id: int, model: str, value: float, scored_at: datetime) -> dict:
    bull, bear = max(value, 0.0), max(-value, 0.0)
    return {
        "article_id": article_id,
        "model": model,
        "questions_version": QV,
        "sentiment": "bullish" if value > 0 else "bearish",
        "p_bullish": bull,
        "p_bearish": bear,
        "p_neutral": 1 - bull - bear,
        "sentiment_score": value,
        "sentiment_confidence": 0.9,
        "materiality": 2.0,
        "materiality_confidence": 0.9,
        "company_specific": 0.95,
        "events": {},
        "input_tokens": None,
        "scored_at": scored_at,
    }


def test_signal_inputs_are_point_in_time_at_the_window_end(engine: Engine):
    start = datetime(2026, 11, 12, 21, tzinfo=UTC)
    end = datetime(2026, 11, 13, 21, 45, tzinfo=UTC)
    before, after = end - timedelta(hours=1), end + timedelta(hours=1)
    published = {
        1: before,  # scored bullish before the cutoff, rescored bearish after it
        2: before,  # scored in time but ingested after the cutoff
        3: before,  # only scored after the cutoff: unscored as of `end`
        4: end,  # published, ingested and scored exactly at the cutoff: inclusive
        5: start,  # published exactly at the window start: exclusive
        6: before,  # unscored and ingested after the cutoff
    }
    db.upsert_articles(engine, [article(n, t) for n, t in published.items()])
    with engine.begin() as conn:
        ids = dict(conn.execute(text("SELECT source_id, id FROM articles")).tuples().all())
        a = {n: ids[f"item-{n}"] for n in published}
        ingested = {n: before for n in published} | {2: after, 6: after, 4: end}
        for n, t in ingested.items():  # unrevised rows: updated_at == ingested_at
            conn.execute(
                text("UPDATE articles SET ingested_at = :t, updated_at = :t WHERE id = :id"), {"t": t, "id": a[n]}
            )
    db.upsert_scores(
        engine,
        [
            score(a[1], MODEL, 0.8, before),
            score(a[1], "fake:model-2", -0.8, after),
            score(a[2], MODEL, 0.5, before),
            score(a[3], MODEL, 0.5, after),
            score(a[4], MODEL, 0.3, end),
        ],
    )

    got = {s.id: s.sentiment_score for s in inputs.scored_articles(engine, start, end)}
    assert got == {a[1]: pytest.approx(0.8), a[4]: pytest.approx(0.3)}
    assert inputs.unscored_count(engine, start, end) == 1  # only item 3
    # After the rescore, a replay with a later cutoff sees the newer, opposite score.
    later = {s.id: s.sentiment_score for s in inputs.scored_articles(engine, start, after)}
    assert later[a[1]] == pytest.approx(-0.8)


def _age(engine: Engine, article_id: int, t: datetime) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE articles SET ingested_at = :t, updated_at = :t WHERE id = :id"), {"t": t, "id": article_id}
        )


def test_same_model_rescore_after_cutoff_fails_closed(engine: Engine):
    """A same model + questions version rescore overwrites the old score (and its scored_at): the
    score live at the cutoff is gone, so a replay must drop it, not leak the later one."""
    end = datetime(2026, 11, 13, 21, 45, tzinfo=UTC)
    start, before, after = end - timedelta(days=1), end - timedelta(hours=1), end + timedelta(hours=1)
    db.upsert_articles(engine, [article(1, before)])
    with engine.connect() as conn:
        aid = conn.execute(text("SELECT id FROM articles")).scalar_one()
    _age(engine, aid, before)

    db.upsert_scores(engine, [score(aid, MODEL, 0.8, before)])
    assert [s.sentiment_score for s in inputs.scored_articles(engine, start, end)] == [pytest.approx(0.8)]
    assert inputs.unscored_count(engine, start, end) == 0

    db.upsert_scores(engine, [score(aid, MODEL, -0.8, after)])  # same PK: overwrites in place
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM article_scores")).scalar_one() == 1
    assert inputs.scored_articles(engine, start, end) == []  # neither 0.8 (lost) nor -0.8 (future)
    assert inputs.unscored_count(engine, start, end) == 1
    assert [s.sentiment_score for s in inputs.scored_articles(engine, start, after)] == [pytest.approx(-0.8)]


def test_article_revised_after_cutoff_fails_closed(engine: Engine):
    """An upsert revision overwrites body/CIK/tickers/title/published_at and bumps updated_at but
    keeps ingested_at: the version live at the cutoff is gone, so a replay excludes the article."""
    end = datetime.now(UTC) - timedelta(hours=1)  # the revision's updated_at = now() is after it
    start, before = end - timedelta(days=1), end - timedelta(hours=2)
    db.upsert_articles(engine, [article(1, before)])
    with engine.connect() as conn:
        aid = conn.execute(text("SELECT id FROM articles")).scalar_one()
    _age(engine, aid, before)
    db.upsert_scores(engine, [score(aid, MODEL, 0.5, before)])
    assert [s.id for s in inputs.scored_articles(engine, start, end)] == [aid]

    revised = article(1, before + timedelta(minutes=30), body="corrected").model_copy(
        update={"title": "Item 1 (corrected)", "cik": "0001045810", "tickers": ["NVDA"]}
    )
    assert db.upsert_articles(engine, [revised]) == {"inserted": 0, "updated": 1}
    with engine.connect() as conn:
        row = conn.execute(text("SELECT ingested_at, updated_at, cik, tickers FROM articles")).one()
    assert row.ingested_at == before and row.updated_at > end
    assert (row.cik, row.tickers) == ("0001045810", ["NVDA"])

    assert inputs.scored_articles(engine, start, end) == []
    assert inputs.unscored_count(engine, start, end) == 0  # excluded entirely, not counted unscored
    now = datetime.now(UTC) + timedelta(minutes=1)
    got = inputs.scored_articles(engine, start, now)
    assert [(s.id, s.cik, s.tickers, s.title) for s in got] == [(aid, "0001045810", ["NVDA"], "Item 1 (corrected)")]


def insider(acc: str, owner: str, traded: date, filed: datetime, ticker: str = "AAON") -> dict:
    return {
        "accession": acc,
        "row_no": 1,
        "form_type": "4",
        "issuer_cik": "1",
        "ticker": ticker,
        "owner_name": owner,
        "owner_count": 1,
        "is_director": True,
        "is_officer": False,
        "is_ten_percent_owner": False,
        "is_derivative": False,
        "transaction_date": traded,
        "transaction_code": "P",
        "shares": 10_000,
        "price": 50.0,
        "filed_at": filed,
    }


def test_late_filed_insider_purchase_is_kept_and_clusters_are_counted(engine: Engine):
    now = datetime.now(UTC)
    rows = [
        # Its own ticker, so no purchase of that stock falls in the 30-day cluster window.
        insider("a1", "Late Filer", (now - timedelta(days=40)).date(), now - timedelta(hours=2), ticker="LATE"),
        insider("b1", "Director One", (now - timedelta(days=3)).date(), now - timedelta(hours=3)),
    ]
    db.upsert_rows(engine, "insider_transactions", rows, key=["accession", "row_no"])
    buys = {b["owner_name"]: b for b in inputs.insider_buys(engine, now - timedelta(days=1))}
    assert set(buys) == {"Late Filer", "Director One"}
    assert buys["Late Filer"]["insiders_30d"] == 1


def test_x_lead_requires_reviewed_article_and_preserves_first_observation(engine: Engine):
    from eventalpha.sources.x import record_lead, verify_lead

    published = datetime(2025, 4, 15, 21, 22, tzinfo=UTC)
    primary = article(1, published, "NVIDIA disclosed a new export license requirement.").model_copy(
        update={"tickers": ["NVDA"]}
    )
    db.upsert_articles(engine, [primary])
    lead = {"post_id": "1001", "ticker": "NVDA", "published_at": published}
    record_lead(engine, **lead, paraphrase="NVIDIA reported a new export license requirement.")
    record_lead(engine, **lead, paraphrase="This retry must leave the original observation intact.")
    review = {"post_id": "1001", "source": primary.source, "source_id": primary.source_id}

    assert not verify_lead(engine, **review, supporting_passage="An unsupported claim.")
    assert verify_lead(engine, **review, supporting_passage="a new export license requirement.")
    assert not verify_lead(engine, **review, supporting_passage="a new export license requirement.")

    with engine.connect() as conn:
        saved = conn.execute(text("SELECT * FROM x_leads WHERE post_id = '1001'")).one()
        assert saved.paraphrase == "NVIDIA reported a new export license requirement."
        assert saved.published_at == published
        assert saved.verified_at >= saved.first_seen_at > published
        assert saved.article_content_hash == primary.content_hash
        assert conn.scalar(text("SELECT count(*) FROM articles")) == 1


class MemoryArchive:
    def __init__(self, corrupt=False):
        self.objects = {}
        self.corrupt = corrupt

    def upload_fileobj(self, file, bucket, key, **kwargs):
        self.objects[(bucket, key)] = file.read()

    def download_fileobj(self, bucket, key, file):
        body = self.objects[(bucket, key)]
        file.write(body + b"corruption" if self.corrupt else body)

    def put_object(self, *, Bucket, Key, Body, **kwargs):
        self.objects[(Bucket, Key)] = Body

    def get_object(self, *, Bucket, Key):
        import io

        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}


@pytest.mark.parametrize("corrupt", [False, True])
def test_minute_archive_verifies_before_dropping_only_old_daily_partitions(engine: Engine, corrupt):
    import gzip
    import json

    from eventalpha.marketdata.storage import ensure_partitions, offload_minutes, partition_name, store_bars

    now = datetime.now(UTC)
    old_day = now.date() - timedelta(days=16)
    retained_day = now.date() - timedelta(days=14)
    ensure_partitions(engine, old_day, retained_day)
    old_ts = datetime.combine(old_day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=15)
    retained_ts = datetime.combine(retained_day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=15)
    store_bars(
        engine,
        [
            {"symbol": "AMD", "started_at": ts, "open": 100, "close": 102, "high": 103, "low": 99, "volume": 1234}
            for ts in (old_ts, retained_ts)
        ],
    )
    with engine.connect() as conn:
        original_seen = conn.scalar(
            text("SELECT first_seen_at FROM price_bars_minute WHERE symbol = 'AMD' AND started_at = :ts"),
            {"ts": old_ts},
        )
    store_bars(engine, [{"symbol": "AMD", "started_at": old_ts, "open": 999, "close": 999}])
    with engine.connect() as conn:
        saved = conn.execute(
            text("SELECT open, close, first_seen_at FROM price_bars_minute WHERE symbol = 'AMD' AND started_at = :ts"),
            {"ts": old_ts},
        ).one()
        assert saved.open == 100 and saved.close == 102 and saved.first_seen_at == original_seen

    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO price_bars_daily (symbol, day, open, high, low, close, source)
            VALUES ('ARCHIVE_TEST', :day, 100, 103, 99, 102, 'test')
        """),
            {"day": old_day},
        )
    archive = MemoryArchive(corrupt)
    production_manifest = ("test-bucket", f"minute_bars/dt={old_day.isoformat()}/_manifest.json")
    archive.objects[production_manifest] = b'{"environment":"production"}'
    try:
        if corrupt:
            with pytest.raises(ValueError, match="checksum"):
                offload_minutes(engine, archive, "test-bucket", now)
            with engine.connect() as conn:
                assert (
                    conn.scalar(text("SELECT count(*) FROM price_bars_minute WHERE started_at = :ts"), {"ts": old_ts})
                    == 1
                )
                assert conn.scalar(text("SELECT to_regclass(:part)"), {"part": partition_name(old_day)})
        else:
            result = offload_minutes(engine, archive, "test-bucket", now, prefix="minute_bars/local")
            exported = next(item for item in result["archived"] if item["day"] == old_day.isoformat())
            assert exported["key"].startswith("minute_bars/local/")
            assert archive.objects[production_manifest] == b'{"environment":"production"}'
            rows = [
                json.loads(line)
                for line in gzip.decompress(archive.objects[("test-bucket", exported["key"])]).splitlines()
            ]
            assert rows[0]["symbol"] == "AMD" and rows[0]["volume"] == 1234
            assert rows[0]["high"] == "103"
            assert "first_seen_at" in rows[0]
            with engine.connect() as conn:
                assert conn.scalar(text("SELECT to_regclass(:part)"), {"part": partition_name(old_day)}) is None
        with engine.connect() as conn:
            assert (
                conn.scalar(text("SELECT count(*) FROM price_bars_minute WHERE started_at = :ts"), {"ts": retained_ts})
                == 1
            )
            assert conn.scalar(text("SELECT close FROM price_bars_daily WHERE symbol = 'ARCHIVE_TEST'")) == 102
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE price_bars_minute"))
            conn.execute(text("DELETE FROM price_bars_daily WHERE symbol = 'ARCHIVE_TEST'"))


def test_minute_partition_migration_preserves_existing_candles(engine: Engine):
    from alembic import command
    from alembic.config import Config

    old = os.environ.get("EVENTALPHA_DATABASE_URL")
    os.environ["EVENTALPHA_DATABASE_URL"] = engine.url.render_as_string(hide_password=False)
    try:
        command.downgrade(Config("alembic.ini"), "78d93c0ea314")
        with engine.begin() as conn:
            conn.execute(
                text("""
                INSERT INTO price_bars_minute (symbol, started_at, open, close)
                VALUES ('AMD', now() - interval '3 days', 100, 101)
            """)
            )
        command.upgrade(Config("alembic.ini"), "head")
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT count(*) FROM price_bars_minute WHERE symbol = 'AMD'")) == 1
            assert conn.scalar(text("SELECT relkind FROM pg_class WHERE oid = 'price_bars_minute'::regclass")) == "p"
            assert conn.scalar(text("SELECT count(*) FROM price_bars_minute_default")) == 0
        command.check(Config("alembic.ini"))
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE price_bars_minute"))
        if old is None:
            os.environ.pop("EVENTALPHA_DATABASE_URL", None)
        else:
            os.environ["EVENTALPHA_DATABASE_URL"] = old


def test_fred_release_backfill_preserves_unknown_and_existing_times(engine: Engine, monkeypatch):
    from alembic import command
    from alembic.config import Config

    monkeypatch.setenv("EVENTALPHA_DATABASE_URL", engine.url.render_as_string(hide_password=False))
    config = Config("alembic.ini")
    command.downgrade(config, "d2f4a6b8c0e1")
    with engine.begin() as conn:
        conn.execute(
            text("""
            INSERT INTO econ_events (source, event_key, title, event_date, scheduled_at, importance, fetched_at)
            VALUES ('fred', 'pce', 'Personal Income and Outlays', '2025-06-27', NULL, 'high', '2025-06-26 12:00+00'),
                   ('fred', 'adp', 'ADP National Employment Report', '2025-12-03', NULL, 'medium', '2025-12-02 12:00+00'),
                   ('fred', 'unknown', 'Unknown release', '2025-06-27', NULL, 'high', '2025-06-26 12:00+00'),
                   ('fred', 'existing', 'Gross Domestic Product', '2025-06-26', '2025-06-26 13:00+00', 'high',
                    '2025-06-25 12:00+00'),
                   ('bls', 'different-source', 'Personal Income and Outlays', '2025-06-27', NULL, 'high',
                    '2025-06-26 12:00+00')
        """)
        )
    command.upgrade(config, "head")
    with engine.connect() as conn:
        rows = {
            row.event_key: row
            for row in conn.execute(text("SELECT event_key, scheduled_at, fetched_at FROM econ_events"))
        }
    assert rows["pce"].scheduled_at == datetime(2025, 6, 27, 12, 30, tzinfo=UTC)
    assert rows["pce"].fetched_at == datetime(2025, 6, 26, 12, tzinfo=UTC)
    assert rows["adp"].scheduled_at == datetime(2025, 12, 3, 13, 15, tzinfo=UTC)
    assert rows["existing"].scheduled_at == datetime(2025, 6, 26, 13, tzinfo=UTC)
    assert rows["unknown"].scheduled_at is None
    assert rows["different-source"].scheduled_at is None


def test_collection_universe_uses_reviewed_snapshot_without_network(engine: Engine, monkeypatch):
    from pathlib import Path

    import httpx

    from eventalpha.index_members import load_snapshot
    from eventalpha.marketdata import universe
    from eventalpha.marketdata.iwm import load_holdings

    snapshot = Path("config/index_members.json")
    members = load_snapshot(snapshot).members | load_holdings(snapshot).members

    def unexpected_request(*args, **kwargs):
        raise AssertionError("Constituent collection must not make HTTP requests")

    monkeypatch.setattr(httpx.Client, "request", unexpected_request)
    query = "SELECT index_name, symbol, xmin::text FROM index_members ORDER BY 1, 2"
    try:
        symbols = universe.collection_symbols(engine, snapshot)
        configured = {
            line.partition("#")[0].strip()
            for line in snapshot.with_name("extra_price_symbols.txt").read_text().splitlines()
        } - {""}
        assert {"CBRS", "ANT", "FIVE"} <= configured
        assert symbols == sorted(
            set().union(*members.values()) | universe.BENCHMARKS | universe.SECTOR_ETFS | configured
        )
        assert symbols == universe.tracked_price_symbols(snapshot)
        assert {"AMD", "MU", "BRK-B", "PANW", "IWM"} <= set(symbols)
        base = set(universe.price_symbols(snapshot))
        rotated = [set(universe.collection_symbols(engine, snapshot, slot=slot)) - base for slot in range(8)]
        assert set().union(*rotated) == set(symbols) - base
        assert sum(map(len, rotated)) == len(set(symbols) - base)
        # Closing runs cover 4:00–5:45 p.m. ET. Only IWM groups run in the final hour.
        close = datetime(2026, 12, 10, 21, tzinfo=UTC)
        closing_groups = []
        for quarter_hour in range(8):
            slot = int((close + timedelta(minutes=15 * quarter_hour)).timestamp()) // 900
            closing = set(universe.collection_symbols(engine, snapshot, slot=slot, include_base=quarter_hour < 4))
            if quarter_hour >= 4:
                assert closing.isdisjoint(base)
            closing_groups.append(closing - base)
        assert set().union(*closing_groups) == set(symbols) - base
        with engine.connect() as conn:
            original_versions = conn.execute(text(query)).all()

        # An unchanged snapshot leaves the rows untouched (same xmin), so no churn every 15 minutes.
        assert universe.collection_symbols(engine, snapshot) == symbols
        with engine.connect() as conn:
            assert conn.execute(text(query)).all() == original_versions
            counts = dict(conn.execute(text("SELECT index_name, count(*) FROM index_members GROUP BY 1")).all())
            versions = conn.execute(text("SELECT index_name, cardinality(symbols) FROM index_membership_history"))
            assert dict(versions.all()) == counts
        assert counts == {name: len(symbols) for name, symbols in members.items()}
        assert counts["dow30"] == 30
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE index_members"))
            conn.execute(text("TRUNCATE index_membership_history"))


def test_partition_creation_moves_overlapping_default_rows(engine: Engine):
    from eventalpha.marketdata.storage import ensure_partitions, partition_name, store_bars

    day = datetime.now(UTC).date() + timedelta(days=90)
    ts = datetime.combine(day, datetime.min.time(), UTC)
    store_bars(engine, [{"symbol": "DEFAULT_TEST", "started_at": ts, "open": 100, "close": 101}])
    with engine.connect() as conn:
        original = conn.execute(text("SELECT * FROM price_bars_minute_default WHERE symbol = 'DEFAULT_TEST'")).one()
    try:
        ensure_partitions(engine, day, day)
        with engine.connect() as conn:
            assert (
                conn.scalar(text("SELECT count(*) FROM price_bars_minute_default WHERE symbol = 'DEFAULT_TEST'")) == 0
            )
            moved = conn.execute(text(f"SELECT * FROM {partition_name(day)} WHERE symbol = 'DEFAULT_TEST'")).one()
            assert moved == original
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM price_bars_minute WHERE symbol = 'DEFAULT_TEST'"))


def test_archive_detects_late_insert_without_locking_network_transfer(engine: Engine):
    from eventalpha.marketdata.storage import ensure_partitions, offload_minutes, partition_name, store_bars

    now = datetime.now(UTC)
    day = now.date() - timedelta(days=16)
    ts = datetime.combine(day, datetime.min.time(), UTC)
    ensure_partitions(engine, day, day)
    store_bars(engine, [{"symbol": "BEFORE", "started_at": ts, "open": 100, "close": 101}])

    class LateInsertArchive(MemoryArchive):
        def upload_fileobj(self, file, bucket, key, ExtraArgs):
            with engine.begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout = '1s'"))
                conn.execute(
                    text(
                        "INSERT INTO price_bars_minute (symbol, started_at, open, close) VALUES ('LATE', :ts, 100, 101) ON CONFLICT DO NOTHING"
                    ),
                    {"ts": ts},
                )
            super().upload_fileobj(file, bucket, key, ExtraArgs=ExtraArgs)

    try:
        with pytest.raises(ValueError, match="changed during archive"):
            offload_minutes(engine, LateInsertArchive(False), "test-bucket", now)
        with engine.connect() as conn:
            assert conn.scalar(text(f"SELECT count(*) FROM {partition_name(day)}")) >= 2
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE price_bars_minute"))


def test_archive_repairs_an_old_default_partition_date(engine: Engine):
    from eventalpha.marketdata.storage import offload_minutes, store_bars

    now = datetime.now(UTC)
    day = now.date() - timedelta(days=100)
    ts = datetime.combine(day, datetime.min.time(), UTC)
    store_bars(engine, [{"symbol": "STRANDED", "started_at": ts, "open": 100, "close": 101}])
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM price_bars_minute_default WHERE symbol = 'STRANDED'")) == 1
    result = offload_minutes(engine, MemoryArchive(), "test-bucket", now)
    archived = next(row for row in result["archived"] if row["day"] == day.isoformat())
    assert archived["rows"] == 1
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM price_bars_minute_default")) == 0


def test_web_article_archive_persists_all_jev_score_fields(engine: Engine):
    from uuid import uuid4

    from sqlalchemy import select

    from eventalpha.schema import web_article_observations as archive
    from eventalpha.web_article_archive import store_jev_scores

    now = datetime.now(UTC)
    with engine.connect() as conn, conn.begin() as transaction:
        row_id = conn.scalar(
            archive.insert()
            .values(
                batch_id=uuid4(),
                candidate_number=1,
                ticker="CBRS",
                source_url="https://example.com/report",
                title="Demand report",
                excerpt="Demand slowed.",
                window_start=now - timedelta(hours=1),
                window_end=now,
                move_prompt="Explain the move.",
                claude_model="test-claude",
                claude_sentiment="neutral",
                review_status="search_cited",
                selected=True,
            )
            .returning(archive.c.id)
        )
        scores = {"bullish": 0.05, "bearish": 0.9, "neutral": 0.05}
        store_jev_scores(
            conn,
            [
                {
                    "row_id": row_id,
                    "jev_sentiment": "bearish",
                    "jev_scores": scores,
                    "jev_model": "typesafe:test-jev",
                    "jev_questions_version": "v1",
                }
            ],
        )
        row = conn.execute(select(archive).where(archive.c.id == row_id)).one()
        assert row.jev_sentiment == "bearish"
        assert row.jev_scores == scores
        assert row.jev_model == "typesafe:test-jev"
        assert row.jev_questions_version == "v1"
        assert row.jev_scored_at is not None
        assert row.claude_sentiment == "neutral"
        transaction.rollback()


def sec_filing(n: int, tickers: list[str], published: datetime, form: str = "8-K") -> Article:
    return Article(
        source="sec_edgar",
        source_id=f"0000000000-26-{n:06d}",
        form_type=form,
        url=f"https://www.sec.gov/{n}",
        title=f"Filing {n}",
        body="The company announced a material agreement.",
        published_at=published,
        tickers=tickers,
    )


def test_only_filings_about_price_tracked_tickers_are_summarized(engine: Engine):
    from eventalpha.sec.summary import pending_filings

    now = datetime.now(UTC)
    db.upsert_articles(
        engine,
        [
            sec_filing(1, ["AAPL"], now - timedelta(hours=1)),
            sec_filing(2, ["NEWCO"], now - timedelta(hours=1)),
            sec_filing(3, ["NEWCO", "MSFT"], now - timedelta(hours=2)),  # names a tracked ticker too
            sec_filing(4, ["AAPL"], now - timedelta(days=40)),  # outside the lookback
        ],
    )
    with engine.connect() as conn:
        pending = pending_filings(conn, "test-model", {"AAPL", "MSFT"}, now - timedelta(days=30))
    assert [row.title for row in pending] == ["Filing 1", "Filing 3"]


def test_untracked_filers_are_listed_largest_first_without_tracked_co_filers(engine: Engine):
    from eventalpha.sec.untracked import UntrackedFiler, untracked_filers

    now = datetime.now(UTC)
    db.upsert_articles(
        engine,
        [
            sec_filing(1, ["AAPL"], now - timedelta(hours=1)),
            sec_filing(2, ["SMALL"], now - timedelta(hours=1), form="S-1"),
            sec_filing(3, ["SMALL"], now - timedelta(hours=2), form="8-K"),
            sec_filing(4, ["BIGCO"], now - timedelta(hours=3), form="10-Q"),
            sec_filing(5, ["NEWCO", "MSFT"], now - timedelta(hours=1)),  # about a tracked ticker: skipped
            sec_filing(6, ["OLDCO"], now - timedelta(days=40)),  # outside the lookback
        ],
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO ticker_universe (ticker, cik, name, size_rank) VALUES "
                "('BIGCO', '1', 'Big Co', 50), ('SMALL', '2', 'Small Inc', 9000)"
            )
        )
    try:
        with engine.connect() as conn:
            filers = untracked_filers(conn, {"AAPL", "MSFT"}, now - timedelta(days=30))
        assert filers == [
            UntrackedFiler("BIGCO", "Big Co", 1, ("10-Q",)),
            UntrackedFiler("SMALL", "Small Inc", 2, ("8-K", "S-1")),
        ]
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM ticker_universe WHERE ticker IN ('BIGCO', 'SMALL')"))
