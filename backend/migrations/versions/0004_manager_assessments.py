"""Leadership's call on each fund manager.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20

Safe on a fresh database too: revision 0001 builds tables from the current models.
"""

from alembic import op

from shadowpf.db.models import Base

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

APP_ROLE = "shadowpf_app"

SQL = f"""
GRANT SELECT, INSERT ON manager_assessments TO {APP_ROLE};
GRANT USAGE ON SEQUENCE manager_assessments_id_seq TO {APP_ROLE};

ALTER TABLE manager_assessments ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS manager_assessments_read ON manager_assessments;
DROP POLICY IF EXISTS manager_assessments_insert ON manager_assessments;
-- Hiring calls are for leadership only: never the manager, compliance, admin or operations.
CREATE POLICY manager_assessments_read ON manager_assessments FOR SELECT TO {APP_ROLE}
  USING (app_user() IS NOT NULL AND app_has_role('reviewer'));
CREATE POLICY manager_assessments_insert ON manager_assessments FOR INSERT TO {APP_ROLE}
  WITH CHECK (app_has_role('reviewer') AND author_id = app_user() AND app_can_see_portfolio(portfolio_id));

DROP TRIGGER IF EXISTS manager_assessments_append_only ON manager_assessments;
CREATE TRIGGER manager_assessments_append_only BEFORE UPDATE OR DELETE ON manager_assessments
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
"""


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind, tables=[Base.metadata.tables["manager_assessments"]], checkfirst=True)
    op.execute(SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS manager_assessments")
