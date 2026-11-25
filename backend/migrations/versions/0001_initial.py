from alembic import op
from app.schema_v1 import meta

revision = "0001"
down_revision = None


def upgrade():
    meta.create_all(op.get_bind())


def downgrade():
    meta.drop_all(op.get_bind())
