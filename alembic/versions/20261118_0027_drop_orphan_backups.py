"""Drop the orphan_backup_* tables kept by 20261012_0023.

0023 moved rows whose owner no longer existed into these tables before adding the ownership keys. On
2026-11-18 they held only development leftovers: 5 "Workspace integration probe" conversations and 5
`workspace-probe-*.pdf` chunks from dev/probe_workspace_features.py test accounts (2026-09-26), and 644
chat_logs rows from the July evaluation runs (40 questions repeated, no conversation rows). The last copy
is in backups/tax_db-20261118-2200.dump. Downgrade recreates the tables empty, in the shape 0023 made.
"""
from alembic import op

revision = '20261118_0027'
down_revision = '20261115_0026'
branch_labels = None
depends_on = None

TABLES = {"orphan_backup_conversations": "conversations",
          "orphan_backup_chat_logs": "chat_logs",
          "orphan_backup_documents": "documents"}


def upgrade():
    for backup in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {backup}")


def downgrade():
    for backup, source in TABLES.items():
        op.execute(f"CREATE TABLE IF NOT EXISTS {backup} AS SELECT * FROM {source} WITH NO DATA")
