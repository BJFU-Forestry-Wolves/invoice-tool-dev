"""Add independent model jobs without changing existing workspace records."""
from alembic import op
from platform_app.store import runtime_jobs
revision='002'
down_revision='001'
branch_labels=None
depends_on=None
def upgrade():runtime_jobs.create(op.get_bind(),checkfirst=True)
def downgrade():runtime_jobs.drop(op.get_bind(),checkfirst=True)
