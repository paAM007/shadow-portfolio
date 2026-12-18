# Security policy

Shadow Portfolio is designed to be run by a fund house inside its own network. It holds staff identities, investment decisions and the AMC's fund data, so please report vulnerabilities privately.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting ("Report a vulnerability" on the Security tab of this repository). Please do not open a public issue. Include steps to reproduce and the version or commit.

You can expect:

- an acknowledgement within 5 working days
- an assessment within 15 working days
- a fix, or a mitigation, coordinated with you before anything is disclosed

## Supported versions

Until 1.0, only the latest release on `main` receives fixes.

## Design notes for reviewers

- **Authorisation.** It is enforced in PostgreSQL with row-level security. The API connects as a role that owns nothing and sets the caller's id and roles per transaction, so a bug in an API route cannot reveal another participant's portfolio. Tests in `backend/tests/test_db.py` check this directly against the database.
- **Integrity.** The audit log, decision journals, notes and fills are append-only, enforced by triggers. Each is hash-chained (SHA-256), and the chain can be verified inside the platform or from an export.
- **Authentication.** It uses OIDC with PKCE. The API accepts only asymmetrically signed tokens from the configured issuer, with the configured audience. Demo sign-in is refused in production.
- **Web.** A strict CSP is set without inline scripts, and tokens are kept in session storage only. Every container has a read-only filesystem, no capabilities, and a non-root user.
- **Supply chain.** Dependencies are pinned through `uv.lock` and `package-lock.json`, kept up to date by Dependabot, and the code is scanned by CodeQL on every push.
