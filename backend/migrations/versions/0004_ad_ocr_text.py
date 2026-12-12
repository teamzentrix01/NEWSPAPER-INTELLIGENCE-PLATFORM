from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"

COLUMNS = [
    ("ocr_raw", sa.Text()),
    ("ocr_clean", sa.Text()),
    ("ocr_lines", sa.JSON().with_variant(postgresql.JSONB(), "postgresql")),
    ("ocr_confidence", sa.Float()),
]


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("advertisements"):
        return
    existing = {column["name"] for column in inspector.get_columns("advertisements")}
    for name, column_type in COLUMNS:
        if name not in existing:
            op.add_column("advertisements", sa.Column(name, column_type))


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("advertisements"):
        return
    existing = {column["name"] for column in inspector.get_columns("advertisements")}
    for name, _ in reversed(COLUMNS):
        if name in existing:
            op.drop_column("advertisements", name)
