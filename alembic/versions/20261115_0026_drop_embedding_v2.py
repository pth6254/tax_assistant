"""Drop the unused second embedding column (embedding_v2) and its indexes.

It was added for a llama.cpp embedding server that was tried and removed (ADR-012~017). Nothing wrote it:
on 2026-11-15 every row of documents, law_articles and law_article_clauses had it NULL, while its HNSW
indexes still took space (law_articles 28MB). Downgrade restores empty columns and the same indexes.
"""
from alembic import op

revision = '20261115_0026'
down_revision = '20261107_0025'
branch_labels = None
depends_on = None

TABLES = ("documents", "law_articles", "law_article_clauses")


def upgrade():
    for table in TABLES:
        op.execute(f"DROP INDEX IF EXISTS {table}_embedding_v2_hnsw_idx")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS embedding_v2")


def downgrade():
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS embedding_v2 vector(2560)")
        op.execute(f"CREATE INDEX IF NOT EXISTS {table}_embedding_v2_hnsw_idx "
                   f"ON {table} USING hnsw ((embedding_v2::halfvec(2560)) halfvec_cosine_ops)")
