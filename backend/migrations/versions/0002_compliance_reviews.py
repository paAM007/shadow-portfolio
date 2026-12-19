"""Compliance reviews, sign-in tracking, and an audit chain that seals who, what and when.

v1 of ``audit_append`` hashed only an event's payload, so its actor, action, entity, IP and time could
be changed without breaking the chain. ``audit_seal`` hashes one canonical envelope holding all of
them and stores the columns from that envelope, so the columns can never disagree with what was
sealed. The application role may only stamp the current time; batch jobs running as the owner may
stamp the business time of what they record.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19

Written to be safe on a fresh database too: revision 0001 builds tables from the current models, so on
a new install the table and column below already exist when this runs.
"""

from alembic import op

from shadowpf.db.models import Base

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

APP_ROLE = "shadowpf_app"

SQL = f"""
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_session varchar(128);

GRANT SELECT ON compliance_reviews TO {APP_ROLE};
GRANT INSERT ON compliance_reviews TO {APP_ROLE};
GRANT USAGE ON SEQUENCE compliance_reviews_id_seq TO {APP_ROLE};

ALTER TABLE compliance_reviews ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS compliance_reviews_read ON compliance_reviews;
DROP POLICY IF EXISTS compliance_reviews_insert ON compliance_reviews;
-- Reviewers (leadership) and compliance read every review; a participant reads reviews of their own
-- portfolio, so they learn when compliance asks for action.
CREATE POLICY compliance_reviews_read ON compliance_reviews FOR SELECT TO {APP_ROLE}
  USING (app_can_see_portfolio(portfolio_id));
-- Only compliance records a review, and only in their own name.
CREATE POLICY compliance_reviews_insert ON compliance_reviews FOR INSERT TO {APP_ROLE}
  WITH CHECK (app_has_role('compliance') AND reviewer_id = app_user());

-- ---------------------------------------------------------------- audit chain v2
CREATE OR REPLACE FUNCTION audit_seal(p_envelope text) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  v_prev text;
  v_seq bigint;
  v_hash text;
  e jsonb := p_envelope::jsonb;
  v_at timestamptz := (e->>'at')::timestamptz;
BEGIN
  IF (e->>'v') IS DISTINCT FROM '2' OR v_at IS NULL OR coalesce(e->>'actor', '') = ''
     OR coalesce(e->>'action', '') = '' OR jsonb_typeof(e->'payload') IS DISTINCT FROM 'object' THEN
    RAISE EXCEPTION 'audit_seal: malformed envelope';
  END IF;
  -- Only the schema owner (batch, loads, demo) may record a time other than now.
  IF NOT pg_has_role(session_user, current_user, 'USAGE')
     AND abs(extract(epoch FROM v_at - clock_timestamp())) > 120 THEN
    RAISE EXCEPTION 'audit_seal: event time must be the current time';
  END IF;
  PERFORM pg_advisory_xact_lock(7316001);
  SELECT hash, seq INTO v_prev, v_seq FROM audit_log ORDER BY seq DESC LIMIT 1;
  IF v_prev IS NULL THEN
    v_prev := repeat('0', 64);
    v_seq := 0;
  END IF;
  v_seq := v_seq + 1;
  v_hash := encode(sha256(convert_to(v_prev || '|' || v_seq::text || '|' || p_envelope, 'UTF8')), 'hex');
  INSERT INTO audit_log(seq, at, actor, action, entity, entity_id, ip, payload, payload_text, prev_hash, hash)
  VALUES (v_seq, v_at, e->>'actor', e->>'action', coalesce(e->>'entity', ''), coalesce(e->>'entity_id', ''),
          e->>'ip', e->'payload', p_envelope, v_prev, v_hash);
  RETURN v_seq;
END $$;
REVOKE ALL ON FUNCTION audit_seal(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_seal(text) TO {APP_ROLE};
-- v1 sealed only the payload; nothing may use it any more.
REVOKE EXECUTE ON FUNCTION audit_append(text, text, text, text, text, text) FROM {APP_ROLE};

DROP TRIGGER IF EXISTS compliance_reviews_append_only ON compliance_reviews;
CREATE TRIGGER compliance_reviews_append_only BEFORE UPDATE OR DELETE ON compliance_reviews
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
"""


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind, tables=[Base.metadata.tables["compliance_reviews"]], checkfirst=True)
    op.execute(SQL)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS audit_seal(text)")
    op.execute(f"GRANT EXECUTE ON FUNCTION audit_append(text, text, text, text, text, text) TO {APP_ROLE}")
    op.execute("DROP TABLE IF EXISTS compliance_reviews")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS last_session")
