from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"

COLUMNS = [
    ("advertiser_raw", sa.Text()),
    ("client_name_normalized", sa.Text()),
    ("primary_category", sa.Text()),
    ("sub_category", sa.Text()),
    ("color_mode", sa.Text()),
    ("width_cm", sa.Float()),
    ("height_cm", sa.Float()),
    ("area_sq_cm", sa.Float()),
    ("ad_size_display", sa.Text()),
    ("actual_ad_size", sa.Text()),
    ("dimension_source", sa.Text()),
    ("dimension_confidence", sa.Float()),
    ("company_match_confidence", sa.Float()),
    ("classification_confidence", sa.Float()),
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
    if "ix_advertisements_primary_category" not in {
        index["name"] for index in inspector.get_indexes("advertisements")
    }:
        op.create_index(
            "ix_advertisements_primary_category", "advertisements", ["primary_category"]
        )
    if "ix_advertisements_color_mode" not in {
        index["name"] for index in inspector.get_indexes("advertisements")
    }:
        op.create_index("ix_advertisements_color_mode", "advertisements", ["color_mode"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("advertisements"):
        return
    indexes = {index["name"] for index in inspector.get_indexes("advertisements")}
    if "ix_advertisements_primary_category" in indexes:
        op.drop_index("ix_advertisements_primary_category", table_name="advertisements")
    if "ix_advertisements_color_mode" in indexes:
        op.drop_index("ix_advertisements_color_mode", table_name="advertisements")
    existing = {column["name"] for column in inspector.get_columns("advertisements")}
    for name, _ in reversed(COLUMNS):
        if name in existing:
            op.drop_column("advertisements", name)
