"""immediate jobs have no run_at

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06 18:42:41.755475
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Immediate jobs are stored with run_at = NULL so readiness never depends on a clock.
    op.alter_column("jobs", "run_at", existing_type=postgresql.TIMESTAMP(timezone=True), nullable=True, server_default=None)
    op.execute("UPDATE jobs SET run_at = NULL WHERE status = 'queued' AND run_at <= now()")


def downgrade() -> None:
    op.execute("UPDATE jobs SET run_at = now() WHERE run_at IS NULL")
    op.alter_column("jobs", "run_at", existing_type=postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()"))
