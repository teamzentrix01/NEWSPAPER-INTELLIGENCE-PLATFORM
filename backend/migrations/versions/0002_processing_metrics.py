from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"


def upgrade():
    bind = op.get_bind()
    if sa.inspect(bind).has_table("processing_metrics"):
        return
    json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
    op.create_table(
        "processing_metrics",
        sa.Column("id", sa.Uuid(as_uuid=False), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=False), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("job_id", sa.Uuid(as_uuid=False), sa.ForeignKey("processing_jobs.id"), nullable=False),
        sa.Column("page_id", sa.Uuid(as_uuid=False), sa.ForeignKey("newspaper_pages.id")),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("data", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_processing_metrics_org_id", "processing_metrics", ["org_id"])
    op.create_index("ix_processing_metrics_job_id", "processing_metrics", ["job_id"])
    op.create_index("ix_processing_metrics_page_id", "processing_metrics", ["page_id"])


def downgrade():
    op.drop_table("processing_metrics")
