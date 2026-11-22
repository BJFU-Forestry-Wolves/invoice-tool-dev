"""Initial isolated platform metadata; existing OCR databases remain unchanged."""
from alembic import op
from platform_app.store import metadata

revision="001"
down_revision=None
branch_labels=None
depends_on=None

def upgrade():metadata.create_all(op.get_bind())
def downgrade():metadata.drop_all(op.get_bind())
