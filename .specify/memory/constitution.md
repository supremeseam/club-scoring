# Club Scoring Constitution

An open-source race scoring app that any yacht club can deploy. These principles bind every spec, plan and task.
Day-to-day rules for agents and contributors are in `AGENTS.md`; where it is stricter, it applies too.

## Core Principles

### I. Scoring integrity (NON-NEGOTIABLE)
- Results MUST be reproducible from stored inputs and explainable to a sailor.
- A scoring change MUST have a test with hand-checked expected values, written first, and MUST name the published
  races or series it affects. Published results MUST NOT change silently.
- Scoring code MUST stay independent of the web framework (`backend/scoring/`). The UI displays what the API returns.

### II. Security: OWASP ASVS 5.0.0, Level 2
- ASVS Level 2 is the target, because the app stores people's contact details, login accounts and payment
  records. Specs that touch authentication, sessions, access control, input, files, cryptography, personal data or
  configuration MUST list the applicable requirement IDs (for example `v5.0.0-1.2.5`) and say how each is verified, by
  a test where practical.
- A requirement that is not met MUST be recorded in `docs/SECURITY-DEVIATIONS.md` with the reason, the risk and who
  accepted it. A plan MUST NOT claim conformance that nobody has checked.
- Every endpoint declares its role and has tests for anonymous and wrong-role callers. Public responses carry no
  contact, payment or account data.
- Each plan MUST include a short threat model of what the feature adds.

### III. AI security: OWASP AISVS 1.01
- The app has no AI features today. A spec that adds one (a model, agent, retrieval or MCP server) MUST list the
  applicable AISVS requirements (for example `v1.0-C9.4.3`) before planning, and AI MUST NOT change results,
  ratings, fees or accounts without a person approving the change.
- For AI-assisted development, AISVS Appendix C is guidance: a person reviews generated code before it merges, and
  agents get no production credentials or private data.

### IV. Observability: OpenTelemetry
- Logs MUST follow the OpenTelemetry log data model and semantic conventions: structured, with timestamp, severity,
  service name and version, and trace and span IDs where a request exists.
- Export over OTLP MUST be optional and configured by the standard `OTEL_*` variables. With none set, structured logs
  go to stdout and the app needs no collector.
- Security events (sign-in success and failure, lockout, access denied, role and boat-link changes) and changes to
  results or payments MUST be logged with who, what and when.
- Passwords, tokens, cookies, request bodies and contact details MUST NOT appear in logs, traces or metrics.

### V. Tests before code
- Behaviour changes start with a failing test. `npm test` MUST pass; tests are never loosened to get green.
- API changes regenerate `openapi.json` and the front-end types in the same change.

### VI. Privacy and data safety
- Collect only what a feature needs, state how long it is kept and how it is removed, and keep it out of URLs.
- Migrations MUST be safe on a database with real data. Backups MUST be restorable, and the restore steps tested.

### VII. Accessible and usable on the water
- New or changed screens MUST meet WCAG 2.2 Level AA, work on a phone, and use plain language.

### VIII. Any club can run it
- No club-specific names, domains, addresses or secrets in tracked files. Per-club values are configuration.
- The app MUST run on one small server (1 GB memory) without paid services. Optional integrations stay optional.
- New dependencies need a stated reason. Simplest design that works.

## Supply Chain and Releases
- Lock files are committed. CI audits dependencies; high-severity findings block merge or are recorded as deviations.
- Releases use semantic versioning with upgrade notes covering configuration and data changes.

## Workflow and Quality Gates
- Features and changes to scoring, security or data go through specify, plan, tasks, implement. Small fixes need only
  a test and a pull request.
- Each plan's constitution check covers principles I to VIII; a violation needs a written justification.
- Deploying, pushing and touching production data need the maintainer's explicit approval.

## Governance
This constitution overrides other practice documents except where `AGENTS.md` is stricter. Amendments are made by
pull request, approved by the maintainer, with a version bump: major for removing or redefining a principle, minor for
adding one, patch for wording. It applies to new work; existing gaps are recorded and scheduled, not assumed met.

**Version**: 2.0.0 | **Ratified**: 2026-12-29 | **Last Amended**: 2026-12-31
