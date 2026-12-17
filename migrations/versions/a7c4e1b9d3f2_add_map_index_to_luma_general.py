"""add map_index to luma_general

Revision ID: a7c4e1b9d3f2
Revises: f6a9c3e2b7d1
Create Date: 2026-12-17

Identify Change keeps two rows of step-1 settings per session: map 1 (the
earlier period) and map 2 (the later one). Existing rows and Generate Map
are map 1, so the column is NOT NULL with a server default of 1.

The index on (session_id, map_index) is not unique on purpose: two
simultaneous first previews can already have inserted duplicate rows.
Downgrade drops the index and the column (map 2 rows stay and would then be
read as a session's settings, so delete them first if any exist).
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7c4e1b9d3f2'
down_revision = 'f6a9c3e2b7d1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('luma_general', schema=None) as batch_op:
        batch_op.add_column(sa.Column('map_index', sa.Integer(), nullable=False, server_default='1'))
        batch_op.create_index('ix_luma_general_session_id_map_index', ['session_id', 'map_index'], unique=False)


def downgrade():
    with op.batch_alter_table('luma_general', schema=None) as batch_op:
        batch_op.drop_index('ix_luma_general_session_id_map_index')
        batch_op.drop_column('map_index')
