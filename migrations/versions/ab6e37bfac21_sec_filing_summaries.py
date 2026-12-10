"""Store Claude summaries of SEC filing text."""

from alembic import op

revision = "ab6e37bfac21"
down_revision = "f19aa4bc204e"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE sec_filing_summaries (
            article_id BIGINT PRIMARY KEY REFERENCES articles(id) ON DELETE CASCADE,
            content_hash VARCHAR(64) NOT NULL,
            model TEXT NOT NULL,
            summary TEXT,
            material_disclosure BOOLEAN NOT NULL DEFAULT false,
            attempts INTEGER NOT NULL DEFAULT 0,
            generated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def downgrade() -> None:
    op.drop_table("sec_filing_summaries")
