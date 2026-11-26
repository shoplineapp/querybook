"""add index uid created_at

Revision ID: c7e2a9b4d610
Revises: a1b2c3d4e5f6
Create Date: 2026-02-03 22:49:33.663672

The fork already uses a1b2c3d4e5f6 for Google OAuth tokens.

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = "c7e2a9b4d610"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "idx_uid_created_at", "query_execution", ["uid", "created_at"], unique=False
    )


def downgrade():
    op.drop_index("idx_uid_created_at", table_name="query_execution")
