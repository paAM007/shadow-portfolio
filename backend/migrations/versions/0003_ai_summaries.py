"""Kept AI summaries of a manager's reasoning.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20

Safe on a fresh database too: revision 0001 builds tables from the current models.
"""

from alembic import op

from shadowpf.db.models import Base

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

APP_ROLE = "shadowpf_app"

SQL = f"""
GRANT SELECT, INSERT ON ai_summaries TO {APP_ROLE};
GRANT USAGE ON SEQUENCE ai_summaries_id_seq TO {APP_ROLE};

ALTER TABLE ai_summaries ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ai_summaries_read ON ai_summaries;
DROP POLICY IF EXISTS ai_summaries_insert ON ai_summaries;
-- Whoever may see the portfolio may read its summaries; the API narrows this further (a manager sees
-- only the ones they asked for, and leadership nothing dated past their results cut-off).
CREATE POLICY ai_summaries_read ON ai_summaries FOR SELECT TO {APP_ROLE}
  USING (app_can_see_portfolio(portfolio_id));
CREATE POLICY ai_summaries_insert ON ai_summaries FOR INSERT TO {APP_ROLE}
  WITH CHECK (app_can_see_portfolio(portfolio_id) AND requested_by = app_user());

DROP TRIGGER IF EXISTS ai_summaries_append_only ON ai_summaries;
CREATE TRIGGER ai_summaries_append_only BEFORE UPDATE OR DELETE ON ai_summaries
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
"""


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind, tables=[Base.metadata.tables["ai_summaries"]], checkfirst=True)
    op.execute(SQL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS ai_summaries")
