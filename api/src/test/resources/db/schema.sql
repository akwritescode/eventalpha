BEGIN;

CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL, 
    CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
);

-- Running upgrade  -> e6fd1042f7a3

CREATE TABLE articles (
    id BIGSERIAL NOT NULL, 
    source VARCHAR(64) NOT NULL, 
    source_id TEXT NOT NULL, 
    form_type VARCHAR(20), 
    url TEXT NOT NULL, 
    title TEXT NOT NULL, 
    summary TEXT, 
    body TEXT, 
    company TEXT, 
    cik VARCHAR(10), 
    tickers VARCHAR(16)[] DEFAULT '{}' NOT NULL, 
    sec_items VARCHAR(8)[] DEFAULT '{}' NOT NULL, 
    published_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    content_hash VARCHAR(64) NOT NULL, 
    ingested_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (id), 
    CONSTRAINT uq_articles_source_source_id UNIQUE (source, source_id)
);

CREATE INDEX ix_articles_cik ON articles (cik);

CREATE INDEX ix_articles_published_at ON articles (published_at);

CREATE INDEX ix_articles_tickers ON articles USING gin (tickers);

CREATE TABLE feed_state (
    feed_url TEXT NOT NULL, 
    etag TEXT, 
    last_modified TEXT, 
    last_status INTEGER, 
    last_fetched_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (feed_url)
);

CREATE TABLE financial_facts (
    id BIGSERIAL NOT NULL, 
    accession VARCHAR(25) NOT NULL, 
    cik VARCHAR(10) NOT NULL, 
    concept VARCHAR(96) NOT NULL, 
    unit VARCHAR(24) NOT NULL, 
    period_start DATE, 
    period_end DATE NOT NULL, 
    value NUMERIC(28, 6) NOT NULL, 
    fiscal_year INTEGER, 
    fiscal_period VARCHAR(4), 
    form_type VARCHAR(8), 
    frame VARCHAR(16), 
    PRIMARY KEY (id), 
    CONSTRAINT uq_financial_facts_fact UNIQUE NULLS NOT DISTINCT (accession, concept, unit, period_start, period_end)
);

CREATE INDEX ix_financial_facts_cik_concept ON financial_facts (cik, concept, period_end);

CREATE TABLE insider_transactions (
    accession VARCHAR(25) NOT NULL, 
    row_no INTEGER NOT NULL, 
    form_type VARCHAR(8) NOT NULL, 
    issuer_cik VARCHAR(10) NOT NULL, 
    ticker VARCHAR(16), 
    issuer_name TEXT, 
    owner_cik VARCHAR(10), 
    owner_name TEXT, 
    owner_count INTEGER NOT NULL, 
    is_director BOOLEAN NOT NULL, 
    is_officer BOOLEAN NOT NULL, 
    is_ten_percent_owner BOOLEAN NOT NULL, 
    officer_title TEXT, 
    is_derivative BOOLEAN NOT NULL, 
    security_title TEXT, 
    transaction_date DATE, 
    transaction_code VARCHAR(2), 
    shares NUMERIC(24, 6), 
    price NUMERIC(18, 6), 
    acquired_disposed VARCHAR(1), 
    shares_owned_after NUMERIC(24, 6), 
    ownership VARCHAR(1), 
    filed_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (accession, row_no)
);

CREATE INDEX ix_insider_code_date ON insider_transactions (transaction_code, transaction_date);

CREATE INDEX ix_insider_ticker_date ON insider_transactions (ticker, transaction_date);

CREATE TABLE institutional_filings (
    accession VARCHAR(25) NOT NULL, 
    form_type VARCHAR(10) NOT NULL, 
    filer_cik VARCHAR(10) NOT NULL, 
    filer_name TEXT NOT NULL, 
    period_of_report DATE, 
    amendment_type VARCHAR(20), 
    table_entry_total NUMERIC(12, 0), 
    table_value_total NUMERIC(24, 0), 
    PRIMARY KEY (accession)
);

CREATE INDEX ix_institutional_filings_filer_cik ON institutional_filings (filer_cik);

CREATE INDEX ix_institutional_filings_period_of_report ON institutional_filings (period_of_report);

CREATE TABLE report_sections (
    accession VARCHAR(25) NOT NULL, 
    section VARCHAR(32) NOT NULL, 
    cik VARCHAR(10) NOT NULL, 
    form_type VARCHAR(8) NOT NULL, 
    period_of_report DATE, 
    text TEXT NOT NULL, 
    chars INTEGER NOT NULL, 
    PRIMARY KEY (accession, section)
);

CREATE INDEX ix_report_sections_cik_period ON report_sections (cik, period_of_report);

CREATE TABLE sec_filings (
    accession VARCHAR(25) NOT NULL, 
    family VARCHAR(16) NOT NULL, 
    form_type VARCHAR(20) NOT NULL, 
    cik VARCHAR(10) NOT NULL, 
    company TEXT NOT NULL, 
    date_filed DATE NOT NULL, 
    status VARCHAR(10) NOT NULL, 
    rows INTEGER DEFAULT '0' NOT NULL, 
    detail TEXT, 
    processed_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (accession)
);

CREATE INDEX ix_sec_filings_date_family ON sec_filings (date_filed, family);

CREATE TABLE ticker_universe (
    ticker VARCHAR(16) NOT NULL, 
    cik VARCHAR(10) NOT NULL, 
    name TEXT NOT NULL, 
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (ticker)
);

CREATE INDEX ix_ticker_universe_cik ON ticker_universe (cik);

CREATE TABLE article_scores (
    article_id BIGINT NOT NULL, 
    model VARCHAR(32) NOT NULL, 
    questions_version VARCHAR(16) NOT NULL, 
    sentiment VARCHAR(16) NOT NULL, 
    p_bullish FLOAT NOT NULL, 
    p_bearish FLOAT NOT NULL, 
    p_neutral FLOAT NOT NULL, 
    sentiment_score FLOAT NOT NULL, 
    sentiment_confidence FLOAT NOT NULL, 
    materiality FLOAT NOT NULL, 
    materiality_confidence FLOAT NOT NULL, 
    company_specific FLOAT NOT NULL, 
    events JSONB NOT NULL, 
    input_tokens INTEGER, 
    scored_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (article_id, model, questions_version), 
    FOREIGN KEY(article_id) REFERENCES articles (id) ON DELETE CASCADE
);

CREATE TABLE institutional_holdings (
    accession VARCHAR(25) NOT NULL, 
    row_no INTEGER NOT NULL, 
    cusip VARCHAR(9) NOT NULL, 
    issuer_name TEXT, 
    title_of_class TEXT, 
    value_usd NUMERIC(24, 0), 
    shares NUMERIC(24, 0), 
    share_type VARCHAR(4), 
    put_call VARCHAR(4), 
    investment_discretion VARCHAR(8), 
    voting_sole NUMERIC(24, 0), 
    voting_shared NUMERIC(24, 0), 
    voting_none NUMERIC(24, 0), 
    PRIMARY KEY (accession, row_no), 
    FOREIGN KEY(accession) REFERENCES institutional_filings (accession) ON DELETE CASCADE
);

CREATE INDEX ix_holdings_cusip ON institutional_holdings (cusip);

INSERT INTO alembic_version (version_num) VALUES ('e6fd1042f7a3') RETURNING alembic_version.version_num;

-- Running upgrade e6fd1042f7a3 -> 45fd705c4233

CREATE TABLE earnings_events (
    ticker VARCHAR(16) NOT NULL, 
    event_date DATE NOT NULL, 
    description TEXT NOT NULL, 
    status VARCHAR(16) NOT NULL, 
    fiscal_year INTEGER, 
    source VARCHAR(32) NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (ticker, event_date)
);

CREATE INDEX ix_earnings_events_date ON earnings_events (event_date);

CREATE TABLE econ_events (
    source VARCHAR(16) NOT NULL, 
    event_key VARCHAR(200) NOT NULL, 
    title TEXT NOT NULL, 
    event_date DATE NOT NULL, 
    scheduled_at TIMESTAMP WITH TIME ZONE, 
    importance VARCHAR(8) NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (source, event_key)
);

CREATE INDEX ix_econ_events_event_date ON econ_events (event_date);

CREATE TABLE inflation_nowcasts (
    horizon VARCHAR(8) NOT NULL, 
    target_period VARCHAR(8) NOT NULL, 
    measure VARCHAR(16) NOT NULL, 
    vintage DATE NOT NULL, 
    value NUMERIC(12, 6), 
    actual NUMERIC(12, 6), 
    fetched_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (horizon, target_period, measure, vintage)
);

CREATE TABLE macro_observations (
    source VARCHAR(16) NOT NULL, 
    series_id VARCHAR(32) NOT NULL, 
    period DATE NOT NULL, 
    value NUMERIC(20, 6), 
    preliminary BOOLEAN DEFAULT 'false' NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (source, series_id, period)
);

CREATE TABLE market_sessions (
    day DATE NOT NULL, 
    is_open BOOLEAN NOT NULL, 
    open_time TIME WITHOUT TIME ZONE, 
    close_time TIME WITHOUT TIME ZONE, 
    description TEXT NOT NULL, 
    source VARCHAR(32) NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
    PRIMARY KEY (day)
);

CREATE TABLE market_snapshots (
    session_date DATE NOT NULL, 
    kind VARCHAR(16) NOT NULL, 
    symbol VARCHAR(16) NOT NULL, 
    captured_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    last NUMERIC(18, 6), 
    prev_close NUMERIC(18, 6), 
    change_pct NUMERIC(10, 4), 
    bid NUMERIC(18, 6), 
    ask NUMERIC(18, 6), 
    volume BIGINT, 
    trade_date DATE, 
    PRIMARY KEY (session_date, kind, symbol)
);

CREATE TABLE price_bars_daily (
    symbol VARCHAR(16) NOT NULL, 
    day DATE NOT NULL, 
    open NUMERIC(18, 6) NOT NULL, 
    high NUMERIC(18, 6) NOT NULL, 
    low NUMERIC(18, 6) NOT NULL, 
    close NUMERIC(18, 6) NOT NULL, 
    volume BIGINT, 
    source VARCHAR(32) NOT NULL, 
    PRIMARY KEY (symbol, day)
);

CREATE TABLE signals (
    signal_type VARCHAR(32) NOT NULL, 
    session_date DATE NOT NULL, 
    generated_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    score FLOAT, 
    confidence FLOAT, 
    payload JSONB NOT NULL, 
    inputs_as_of JSONB NOT NULL, 
    PRIMARY KEY (signal_type, session_date)
);

UPDATE alembic_version SET version_num='45fd705c4233' WHERE alembic_version.version_num = 'e6fd1042f7a3';

-- Running upgrade 45fd705c4233 -> 41b65a6ba799

ALTER TABLE signals ADD COLUMN message TEXT;

UPDATE alembic_version SET version_num='41b65a6ba799' WHERE alembic_version.version_num = '45fd705c4233';

-- Running upgrade 41b65a6ba799 -> 973a74d4fd9a

ALTER TABLE earnings_events ADD COLUMN market_cap FLOAT;

UPDATE alembic_version SET version_num='973a74d4fd9a' WHERE alembic_version.version_num = '41b65a6ba799';

-- Running upgrade 973a74d4fd9a -> c492226ac7ac

ALTER TABLE ticker_universe ADD COLUMN size_rank INTEGER;

UPDATE alembic_version SET version_num='c492226ac7ac' WHERE alembic_version.version_num = '973a74d4fd9a';

-- Running upgrade c492226ac7ac -> f8b35af44a10

CREATE TABLE x_leads (
    post_id VARCHAR(20) NOT NULL, 
    ticker VARCHAR(16) NOT NULL, 
    paraphrase VARCHAR(280) NOT NULL, 
    published_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    first_seen_at TIMESTAMP WITH TIME ZONE DEFAULT statement_timestamp() NOT NULL, 
    article_id BIGINT, 
    article_content_hash VARCHAR(64), 
    verified_at TIMESTAMP WITH TIME ZONE, 
    PRIMARY KEY (post_id), 
    CONSTRAINT ck_x_leads_verification CHECK ((article_id IS NULL AND article_content_hash IS NULL AND verified_at IS NULL) OR (article_id IS NOT NULL AND article_content_hash IS NOT NULL AND verified_at IS NOT NULL AND verified_at >= first_seen_at)), 
    FOREIGN KEY(article_id) REFERENCES articles (id) ON DELETE CASCADE
);

CREATE INDEX ix_x_leads_ticker_published_at ON x_leads (ticker, published_at);

CREATE INDEX ix_x_leads_article_id ON x_leads (article_id);

UPDATE alembic_version SET version_num='f8b35af44a10' WHERE alembic_version.version_num = 'c492226ac7ac';

-- Running upgrade f8b35af44a10 -> 78d93c0ea314

CREATE TABLE price_bars_minute (
    symbol VARCHAR(16) NOT NULL, 
    started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    open NUMERIC NOT NULL, 
    close NUMERIC NOT NULL, 
    first_seen_at TIMESTAMP WITH TIME ZONE DEFAULT statement_timestamp() NOT NULL, 
    PRIMARY KEY (symbol, started_at)
);

UPDATE alembic_version SET version_num='78d93c0ea314' WHERE alembic_version.version_num = 'f8b35af44a10';

-- Running upgrade 78d93c0ea314 -> b6a729ce18f0

CREATE TABLE minute_universe_members (
    index_name VARCHAR(16) NOT NULL, 
    symbol VARCHAR(16) NOT NULL, 
    fetched_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    PRIMARY KEY (index_name, symbol)
);

ALTER TABLE price_bars_minute RENAME TO price_bars_minute_legacy;

ALTER TABLE price_bars_minute_legacy RENAME CONSTRAINT price_bars_minute_pkey TO price_bars_minute_legacy_pkey;

CREATE TABLE price_bars_minute (
    symbol VARCHAR(16) NOT NULL, 
    started_at TIMESTAMP WITH TIME ZONE NOT NULL, 
    open NUMERIC NOT NULL, 
    close NUMERIC NOT NULL, 
    high NUMERIC, 
    low NUMERIC, 
    volume BIGINT, 
    first_seen_at TIMESTAMP WITH TIME ZONE DEFAULT statement_timestamp() NOT NULL, 
    PRIMARY KEY (symbol, started_at)
)
 PARTITION BY RANGE (started_at);

DO $$
        DECLARE
            d date;
            first_day date;
            last_day date;
        BEGIN
            SELECT LEAST(COALESCE((min(started_at) AT TIME ZONE 'UTC')::date, current_date), current_date - 14),
                   GREATEST(COALESCE((max(started_at) AT TIME ZONE 'UTC')::date, current_date), current_date + 7)
            INTO first_day, last_day FROM price_bars_minute_legacy;
            d := first_day;
            WHILE d <= last_day LOOP
                EXECUTE format('CREATE TABLE %I PARTITION OF price_bars_minute FOR VALUES FROM (%L) TO (%L)',
                    'price_bars_minute_p' || to_char(d, 'YYYYMMDD'),
                    d::text || ' 00:00:00+00', (d + 1)::text || ' 00:00:00+00');
                d := d + 1;
            END LOOP;
        END $$;;

INSERT INTO price_bars_minute (symbol, started_at, open, close, first_seen_at)
        SELECT symbol, started_at, open, close, first_seen_at FROM price_bars_minute_legacy;

DROP TABLE price_bars_minute_legacy;

CREATE TABLE price_bars_minute_default PARTITION OF price_bars_minute DEFAULT;

UPDATE alembic_version SET version_num='b6a729ce18f0' WHERE alembic_version.version_num = '78d93c0ea314';

-- Running upgrade b6a729ce18f0 -> d2f4a6b8c0e1

ALTER TABLE minute_universe_members RENAME TO index_members;

ALTER TABLE index_members RENAME CONSTRAINT minute_universe_members_pkey TO index_members_pkey;

UPDATE alembic_version SET version_num='d2f4a6b8c0e1' WHERE alembic_version.version_num = 'b6a729ce18f0';

-- Running upgrade d2f4a6b8c0e1 -> ae4c7239f5d1

UPDATE econ_events AS event
        SET scheduled_at = (event.event_date + schedule.release_time) AT TIME ZONE 'America/New_York'
        FROM (VALUES
            ('Gross Domestic Product', TIME '08:30'),
            ('Personal Income and Outlays', TIME '08:30'),
            ('Advance Monthly Sales for Retail and Food Services', TIME '08:30'),
            ('Unemployment Insurance Weekly Claims Report', TIME '08:30'),
            ('New Residential Construction', TIME '08:30'),
            ('Industrial Production and Capacity Utilization', TIME '09:15'),
            ('Surveys of Consumers', TIME '10:00'),
            ('Manufacturers'' Shipments, Inventories, and Orders', TIME '10:00'),
            ('ADP National Employment Report', TIME '08:15')
        ) AS schedule(title, release_time)
        WHERE event.source = 'fred' AND event.scheduled_at IS NULL AND event.title = schedule.title;

UPDATE alembic_version SET version_num='ae4c7239f5d1' WHERE alembic_version.version_num = 'd2f4a6b8c0e1';

-- Running upgrade ae4c7239f5d1 -> f19aa4bc204e

CREATE TABLE web_article_observations (
            id BIGSERIAL PRIMARY KEY,
            batch_id UUID NOT NULL,
            candidate_number INTEGER NOT NULL,
            ticker TEXT NOT NULL,
            source_url TEXT NOT NULL,
            title TEXT NOT NULL,
            excerpt TEXT NOT NULL,
            published_at TIMESTAMPTZ,
            observed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            window_start TIMESTAMPTZ NOT NULL,
            window_end TIMESTAMPTZ NOT NULL,
            move_prompt TEXT NOT NULL,
            claude_model TEXT NOT NULL,
            claude_summary TEXT,
            claude_sentiment TEXT,
            claude_answer TEXT,
            review_status TEXT NOT NULL,
            selected BOOLEAN NOT NULL,
            jev_sentiment TEXT,
            jev_scores JSONB,
            jev_model TEXT,
            jev_questions_version TEXT,
            jev_scored_at TIMESTAMPTZ,
            jev_attempts INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX ix_web_article_observations_ticker_observed ON web_article_observations (ticker, observed_at);
        CREATE INDEX ix_web_article_observations_observed ON web_article_observations (observed_at);
        CREATE INDEX ix_web_article_observations_pending_jev ON web_article_observations (jev_attempts, id)
            WHERE jev_scored_at IS NULL AND jev_attempts < 3;

UPDATE alembic_version SET version_num='f19aa4bc204e' WHERE alembic_version.version_num = 'ae4c7239f5d1';

-- Running upgrade f19aa4bc204e -> ab6e37bfac21

CREATE TABLE sec_filing_summaries (
            article_id BIGINT PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
            content_hash VARCHAR(64) NOT NULL,
            model TEXT NOT NULL,
            summary TEXT,
            material_disclosure BOOLEAN NOT NULL DEFAULT false,
            attempts INTEGER NOT NULL DEFAULT 0,
            generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );

UPDATE alembic_version SET version_num='ab6e37bfac21' WHERE alembic_version.version_num = 'f19aa4bc204e';

-- Running upgrade ab6e37bfac21 -> 57a77e4b216c

CREATE TABLE index_membership_history (
            index_name VARCHAR(16) NOT NULL,
            observed_at TIMESTAMPTZ NOT NULL,
            symbols VARCHAR(16)[] NOT NULL,
            PRIMARY KEY (index_name, observed_at)
        );
        INSERT INTO index_membership_history (index_name, observed_at, symbols)
        SELECT index_name, max(fetched_at), array_agg(symbol ORDER BY symbol)
        FROM index_members GROUP BY index_name;

UPDATE alembic_version SET version_num='57a77e4b216c' WHERE alembic_version.version_num = 'ab6e37bfac21';

COMMIT;

