"""rekaman video webcam per sesi

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-29 20:00:00

- screening_sessions.video_consent: orang tua/wali setuju anak direkam.
- session_videos: metadata rekaman video webcam (filenya di VIDEO_DIR).
"""
from alembic import op
import sqlalchemy as sa

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('screening_sessions') as batch:
        batch.add_column(sa.Column('video_consent', sa.Boolean(), server_default='0', nullable=False))
    op.create_table('session_videos',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('screening_session_id', sa.Integer(), nullable=False),
    sa.Column('filename', sa.String(length=255), nullable=False),
    sa.Column('mime', sa.String(length=80), nullable=False),
    sa.Column('bytes', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('start_offset_ms', sa.Float(), nullable=True),
    sa.Column('duration_s', sa.Float(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['screening_session_id'], ['screening_sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('screening_session_id')
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        from atensio_web.db import enable_rls
        enable_rls(bind)


def downgrade() -> None:
    op.drop_table('session_videos')
    with op.batch_alter_table('screening_sessions') as batch:
        batch.drop_column('video_consent')
