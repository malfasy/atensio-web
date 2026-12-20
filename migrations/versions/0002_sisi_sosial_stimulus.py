"""sisi sosial stimulus per sesi

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20 22:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('screening_sessions') as batch:
        batch.add_column(sa.Column('social_side', sa.String(length=10), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('screening_sessions') as batch:
        batch.drop_column('social_side')
