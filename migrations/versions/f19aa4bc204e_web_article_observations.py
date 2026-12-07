"""Archive web articles and model outputs for offline review."""

from alembic import op

revision = "f19aa4bc204e"
down_revision = "ae4c7239f5d1"


def upgrade() -> None:
    op.execute("""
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
            WHERE jev_scored_at IS NULL AND jev_attempts < 3
    """)


def downgrade() -> None:
    op.drop_table("web_article_observations")
