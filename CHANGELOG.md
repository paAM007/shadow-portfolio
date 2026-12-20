# Changelog

All notable changes. Dates are in IST.

## 0.3.0, 20 December 2026

### Added
- **User guide and setup guide** (`docs/user-guide.md`, `docs/setup.md`).
- **Two-factor sign-in by default** in the bundled Keycloak: each new user sets up an authenticator app at first sign-in.
- **Demo mode banner** on every page while demo sign-in is on.
- **Leadership's calls.** Record a call on each manager (hire, shortlist, watch or not now) with the reason, from the leaderboard. Append-only with history, audited, visible to leadership only, and carried into the board report.
- **AI summaries of a manager's reasoning.** Leadership and compliance pick a manager and get a short read of how they decide, what has worked, how disciplined their exits and overrides are, and questions for the next review. A manager can summarise their own journal. Works with Anthropic, OpenAI, Azure OpenAI, Google Gemini, or any OpenAI-compatible server you host (Ollama, vLLM), so journals need never leave your network. Off until an admin sets it up; **Test the connection** checks the settings.
- Summaries are kept, append-only: the next reader sees the latest one at once, with who asked for it and when.
- **Every secret in a vault.** The bundled OpenBao vault holds database passwords, signing secrets, the Keycloak admin password and the AI key. Services sign in with AppRole; `.env` holds settings only.
- Evergreen house style (the default) alongside the ink style.
- Each role has its own sections, a first-visit guide and a glossary (**How it works**).
- The demo runs on real public market data: NSE prices, AMFI NAVs and a real flexi cap fund's disclosures.

### Changed
- Demo sign-in must be asked for twice: `SHADOWPF_AUTH_MODE=dev` now also needs `SHADOWPF_DEMO=true`, and production still refuses it. **Existing demo installs: add `SHADOWPF_DEMO=true` to `.env`.**
- Every screen leads with a one-sentence verdict.
- The section menu uses links, so sections open in a new tab; on a phone it scrolls sideways with a hint.
- The app follows the system light or dark setting until someone picks a theme.
- Keycloak 26.8. Container images are patched at build time and run as non-root with no package manager left in them.

### Fixed
- 21 issues from a full end-to-end test (see the commit history for each).
- Meets WCAG 2.1 AA on every page, in light and dark (32 contrast, link and labelling issues fixed).
- Fresh clones on Windows broke the database start-up scripts; line endings are now fixed by `.gitattributes`.
- The sign-in page no longer hangs while the demo loads its first year of data.
- An old session after a switch to single sign-on showed a blank page; it now returns to sign-in. Signing out no longer asks twice.
- Times late in the evening (IST) were dated the day before in a few places; timestamps are now dated in IST.
- Leadership reading a manager's page saw "Compliance has a request for you"; it now says compliance is waiting on that manager.

## 0.2.0, 19 December 2026

- Active share, compliance requests for fund managers, a phone layout and a live data-feed check.
- Web app for every role: administration, compliance queue, operations, board report.
- Governance: compliance reviews, a sealed audit envelope, operations status.

## 0.1.0

- Core engines (valuation, NAV, flows, costs, execution, SEBI limits, analytics, attribution), database, API, sign-in, market data adapters, web app, deployment and CI.
