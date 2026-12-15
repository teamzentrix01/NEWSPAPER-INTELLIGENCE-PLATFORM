"""Seed the shared topics and allow each organization to add its own."""
from uuid import uuid4

from alembic import op

from app import ad_master, topic_store

revision = "0006"
down_revision = "0005"


def upgrade():
    bind = op.get_bind()
    topic_store.topics.create(bind)
    bind.execute(topic_store.topics.insert(), [
        dict(id=str(uuid4()), **topic_store.values(topic)) for topic in ad_master.TOPICS
    ])


def downgrade():
    op.drop_table("ad_category_topics")
