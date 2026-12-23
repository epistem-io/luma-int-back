"""add map_index to luma_training_data

Revision ID: b9e2d4a6c1f7
Revises: a7c4e1b9d3f2
Create Date: 2026-12-22

Identify Change keeps one set of samples per map: map 1 (the earlier period)
and map 2 (the later one), matching luma_general.map_index. Existing rows
and Generate Map are map 1, so the column is NOT NULL with a server default
of 1.

Downgrade drops the index and the column (map 2 rows stay and would then be
read together with map 1's, so delete them first if any exist).
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b9e2d4a6c1f7'
down_revision = 'a7c4e1b9d3f2'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('luma_training_data', schema=None) as batch_op:
        batch_op.add_column(sa.Column('map_index', sa.Integer(), nullable=False, server_default='1'))
        batch_op.create_index('ix_luma_training_data_session_id_map_index', ['session_id', 'map_index'], unique=False)


def downgrade():
    with op.batch_alter_table('luma_training_data', schema=None) as batch_op:
        batch_op.drop_index('ix_luma_training_data_session_id_map_index')
        batch_op.drop_column('map_index')
