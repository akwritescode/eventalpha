"""Keep reviewed index memberships available for historical benchmark selection."""

from alembic import op

revision = "57a77e4b216c"
down_revision = "ab6e37bfac21"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE index_membership_history (
            index_name VARCHAR(16) NOT NULL,
            observed_at TIMESTAMPTZ NOT NULL,
            symbols VARCHAR(16)[] NOT NULL,
            PRIMARY KEY (index_name, observed_at)
        );
        INSERT INTO index_membership_history (index_name, observed_at, symbols)
        SELECT index_name, max(fetched_at), array_agg(symbol ORDER BY symbol)
        FROM index_members GROUP BY index_name
    """)


def downgrade() -> None:
    op.drop_table("index_membership_history")
