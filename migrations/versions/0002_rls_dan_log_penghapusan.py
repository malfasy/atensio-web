"""catatan penghapusan subjek + RLS di PostgreSQL

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-28

- Tabel subject_deletions: jejak penghapusan data subjek (penarikan persetujuan).
- PostgreSQL: Row Level Security diaktifkan di semua tabel. Aplikasi terhubung sebagai
  pemilik tabel, jadi tidak terpengaruh; yang tertutup adalah akses lewat REST API
  otomatis (mis. Data API Supabase dengan kunci publik). Tanpa ini, tabel `users`
  (email + hash sandi) dan seluruh data gaze bisa dibaca lewat API tersebut.
"""
from alembic import op
import sqlalchemy as sa

revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('subject_deletions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('subject_code', sa.String(length=20), nullable=False),
    sa.Column('n_sessions', sa.Integer(), nullable=False),
    sa.Column('n_recordings', sa.Integer(), nullable=False),
    sa.Column('n_labels', sa.Integer(), nullable=False),
    sa.Column('reason', sa.String(length=30), nullable=False),
    sa.Column('reason_note', sa.Text(), nullable=True),
    sa.Column('deleted_by', sa.Integer(), nullable=True),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['deleted_by'], ['users.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        from atensio_web.db import enable_rls
        enable_rls(bind)


def downgrade() -> None:
    op.drop_table('subject_deletions')
