"""Initial schema, row-level security and the append-only audit log.

Revision ID: 0001
Revises:
Create Date: 2026-12-18
"""

from alembic import op

from shadowpf.db.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

APP_ROLE = "shadowpf_app"

PORTFOLIO_SCOPED = ["portfolio_days", "orders", "fills", "journal_entries", "journal_notes", "breaches"]
# Reference data every signed-in user may read. The real fund's published NAV and flows are public
# (AMFI); its monthly holdings are gated by the cohort's real_fund_visibility below.
SHARED_READ = [
    "schemes",
    "cohorts",
    "instruments",
    "prices",
    "fx_rates",
    "index_levels",
    "corporate_actions",
    "trading_calendar",
    "real_fund_days",
]
STAFF = "app_has_role('reviewer') OR app_has_role('compliance')"

SECURITY_SQL = f"""
-- ---------------------------------------------------------------- request identity helpers
CREATE OR REPLACE FUNCTION app_user() RETURNS uuid LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('app.user_id', true), '')::uuid
$$;

CREATE OR REPLACE FUNCTION app_has_role(r text) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT r = ANY(string_to_array(coalesce(current_setting('app.roles', true), ''), ','))
$$;

-- These run with the owner's rights so they can read portfolios and cohorts regardless of the
-- caller's own policies (a policy that queried a protected table directly would recurse).
CREATE OR REPLACE FUNCTION app_cohort_visibility(cid uuid) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  -- The real-fund visibility a participant of this cohort has; NULL when the caller is not in it.
  SELECT c.real_fund_visibility FROM cohorts c
  WHERE c.id = cid AND EXISTS (
    SELECT 1 FROM portfolios p WHERE p.cohort_id = cid AND p.owner_id = app_user() AND p.kind = 'shadow')
$$;

CREATE OR REPLACE FUNCTION app_can_see_portfolio(pid uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT app_user() IS NOT NULL AND EXISTS (
    SELECT 1 FROM portfolios p
    WHERE p.id = pid
      AND (
        (p.kind = 'shadow' AND p.owner_id = app_user())
        OR (p.kind = 'real_fund' AND coalesce(app_cohort_visibility(p.cohort_id), 'none') <> 'none')
        OR app_has_role('reviewer') OR app_has_role('compliance')
      )
  )
$$;

CREATE OR REPLACE FUNCTION app_owns_portfolio(pid uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT app_user() IS NOT NULL AND EXISTS (
    SELECT 1 FROM portfolios p WHERE p.id = pid AND p.owner_id = app_user() AND p.kind = 'shadow')
$$;

CREATE OR REPLACE FUNCTION app_can_see_real_holdings(sid text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT app_user() IS NOT NULL AND (
    app_has_role('reviewer') OR app_has_role('compliance')
    OR EXISTS (SELECT 1 FROM cohorts c WHERE c.scheme_id = sid AND app_cohort_visibility(c.id) = 'holdings')
  )
$$;

-- ---------------------------------------------------------------- grants
GRANT USAGE ON SCHEMA public TO {APP_ROLE};
GRANT SELECT ON {", ".join(SHARED_READ)} TO {APP_ROLE};
GRANT SELECT, UPDATE (last_seen_at, name, email) ON users TO {APP_ROLE};
GRANT SELECT ON role_assignments, real_fund_holdings TO {APP_ROLE};
GRANT SELECT ON portfolios TO {APP_ROLE};
GRANT UPDATE (journal_seq) ON portfolios TO {APP_ROLE};
GRANT SELECT ON {", ".join(PORTFOLIO_SCOPED)} TO {APP_ROLE};
GRANT INSERT ON orders, journal_entries, journal_notes TO {APP_ROLE};
GRANT UPDATE (status, reason) ON orders TO {APP_ROLE};
GRANT SELECT, INSERT ON jobs TO {APP_ROLE};
GRANT SELECT ON audit_log TO {APP_ROLE};
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE};

-- ---------------------------------------------------------------- row-level security
-- Participants are hidden from each other: a participant sees their own user row and portfolio,
-- never who else is in the programme. Staff (reviewer, compliance, admin, operator) see everyone.
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY users_read ON users FOR SELECT TO {APP_ROLE}
  USING (id = app_user() OR {STAFF} OR app_has_role('admin') OR app_has_role('operator'));
CREATE POLICY users_update_self ON users FOR UPDATE TO {APP_ROLE}
  USING (id = app_user()) WITH CHECK (id = app_user());

ALTER TABLE role_assignments ENABLE ROW LEVEL SECURITY;
CREATE POLICY role_assignments_read ON role_assignments FOR SELECT TO {APP_ROLE}
  USING (user_id = app_user() OR app_has_role('admin') OR app_has_role('compliance') OR app_has_role('operator'));

ALTER TABLE real_fund_holdings ENABLE ROW LEVEL SECURITY;
CREATE POLICY real_fund_holdings_read ON real_fund_holdings FOR SELECT TO {APP_ROLE}
  USING (app_can_see_real_holdings(scheme_id));

ALTER TABLE portfolios ENABLE ROW LEVEL SECURITY;
CREATE POLICY portfolios_read ON portfolios FOR SELECT TO {APP_ROLE}
  USING (app_can_see_portfolio(id) OR (app_user() IS NOT NULL AND app_has_role('admin')));
CREATE POLICY portfolios_journal_seq ON portfolios FOR UPDATE TO {APP_ROLE}
  USING (owner_id = app_user() AND kind = 'shadow') WITH CHECK (owner_id = app_user() AND kind = 'shadow');
"""

for t in PORTFOLIO_SCOPED:
    SECURITY_SQL += f"""
ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
CREATE POLICY {t}_read ON {t} FOR SELECT TO {APP_ROLE} USING (app_can_see_portfolio(portfolio_id));
"""

SECURITY_SQL += f"""
CREATE POLICY orders_insert ON orders FOR INSERT TO {APP_ROLE}
  WITH CHECK (app_owns_portfolio(portfolio_id) AND placed_by = app_user());
CREATE POLICY orders_cancel ON orders FOR UPDATE TO {APP_ROLE}
  USING (app_owns_portfolio(portfolio_id)) WITH CHECK (app_owns_portfolio(portfolio_id));
CREATE POLICY journal_insert ON journal_entries FOR INSERT TO {APP_ROLE}
  WITH CHECK (app_owns_portfolio(portfolio_id) AND author_id = app_user());
CREATE POLICY notes_insert ON journal_notes FOR INSERT TO {APP_ROLE}
  WITH CHECK (app_owns_portfolio(portfolio_id) AND author_id = app_user());

ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_read ON audit_log FOR SELECT TO {APP_ROLE}
  USING (app_has_role('compliance') OR app_has_role('operator'));

-- ---------------------------------------------------------------- immutability
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is append-only: % is not allowed', TG_TABLE_NAME, TG_OP;
END $$;

CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
CREATE TRIGGER journal_append_only BEFORE UPDATE OR DELETE ON journal_entries
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER notes_append_only BEFORE UPDATE OR DELETE ON journal_notes
  FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER fills_append_only BEFORE UPDATE OR DELETE ON fills
  FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- ---------------------------------------------------------------- hash-chained audit append
-- The hash covers prev_hash | seq | payload_text, exactly as shadowpf.domain.audit.link_hash.
CREATE OR REPLACE FUNCTION audit_append(
  p_actor text, p_action text, p_entity text, p_entity_id text, p_ip text, p_payload_text text
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE
  v_prev text;
  v_seq bigint;
  v_hash text;
BEGIN
  PERFORM pg_advisory_xact_lock(7316001);
  SELECT hash, seq INTO v_prev, v_seq FROM audit_log ORDER BY seq DESC LIMIT 1;
  IF v_prev IS NULL THEN
    v_prev := repeat('0', 64);
    v_seq := 0;
  END IF;
  v_seq := v_seq + 1;
  v_hash := encode(sha256(convert_to(v_prev || '|' || v_seq::text || '|' || p_payload_text, 'UTF8')), 'hex');
  INSERT INTO audit_log(seq, at, actor, action, entity, entity_id, ip, payload, payload_text, prev_hash, hash)
  VALUES (v_seq, now(), p_actor, p_action, p_entity, p_entity_id, p_ip, p_payload_text::jsonb, p_payload_text,
          v_prev, v_hash);
  RETURN v_seq;
END $$;
REVOKE ALL ON FUNCTION audit_append(text, text, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION audit_append(text, text, text, text, text, text) TO {APP_ROLE};
"""


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind)
    op.execute(f"""DO $$ BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
            CREATE ROLE {APP_ROLE} LOGIN;
        END IF; END $$;""")
    op.execute(SECURITY_SQL)


def downgrade() -> None:
    bind = op.get_bind()
    op.execute("DROP FUNCTION IF EXISTS audit_append(text, text, text, text, text, text)")
    Base.metadata.drop_all(bind)
    for fn in (
        "app_can_see_real_holdings(text)",
        "app_can_see_portfolio(uuid)",
        "app_cohort_visibility(uuid)",
        "app_owns_portfolio(uuid)",
        "app_has_role(text)",
        "app_user()",
        "forbid_change()",
    ):
        op.execute(f"DROP FUNCTION IF EXISTS {fn}")
