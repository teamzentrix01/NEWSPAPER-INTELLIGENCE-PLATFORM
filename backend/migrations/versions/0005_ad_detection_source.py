from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"

COLUMN = ("detection_source", sa.Text())


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("advertisements"):
        return
    existing = {column["name"] for column in inspector.get_columns("advertisements")}
    name, column_type = COLUMN
    if name not in existing:
        op.add_column("advertisements", sa.Column(name, column_type))


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("advertisements"):
        return
    existing = {column["name"] for column in inspector.get_columns("advertisements")}
    name, _ = COLUMN
    if name in existing:
        op.drop_column("advertisements", name)
