# Threat model: scoring app

Written 2026-12-31 from the code. It describes the design; each club's server and settings are its own.

## What is worth protecting
| What | Why |
|---|---|
| Results, ratings and penalties | The point of the app. A quiet change is worse than an outage |
| Names, emails and phone numbers of skippers and crew | People gave them to sail, not to be contacted by strangers |
| Login accounts, and who has paid | Private to the club and the person |
| `.env`, the database and its backups | Anyone holding these has everything |

## Who might cause trouble
Anyone on the internet with no account; someone with a crew or skipper login; a committee member whose password or device
is taken; and a careless change, by a person or an agent, to a public repository.

## Logins
| What could go wrong | What stops it | Where |
|---|---|---|
| Guessing or reusing passwords | 15 characters, a list of common ones, limits per address and per account | `accounts/validators.py`, `config/settings.py`, `test_auth_hardening.py` |
| A visitor hides their address to avoid the limits | The proxy overwrites address headers; the app's port is never published | `deploy/Caddyfile`, `accounts/ip.py`, `test_caddy_proxy.py` |
| A stolen session lives on | 12 hours idle, 7 days at most; a new password ends the others | `accounts/middleware.py` |
| A made-up or borrowed token (Cognito mode) | Signature, issuer, audience, expiry and use are checked against the configured pools only | `accounts/cognito.py`, `test_cognito.py` |
| Another website acts for a signed-in person | CSRF token on writes, `SameSite` cookies, strict content policy | `config/settings.py`, `deploy/Caddyfile` |
| A taken committee account | Second factor is available; changes are logged with who made them | `docs/AUTHENTICATION.md` |

## People's details
| What could go wrong | What stops it | Where |
|---|---|---|
| Contact details or payments in a public page, CSV or PDF | Public schemas list their fields; a test checks | `backend/api/`, `test_api.py` |
| A skipper reads another boat's crew | Ownership is checked through `BoatManager` | `crew/api.py`, `test_crew.py` |
| A scorer sees crew contact details | Refused for `/manage/crew/`. Viewers can read them, so give that login only to people who may | `api/permissions.py`, `test_roles.py` |
| Real data committed to the public repository | Ignored folders, a hygiene test, the secret scan | `test_repo_hygiene.py`, `.githooks/` |
| Details kept for ever | Season clear-out command; sender addresses stored as a salted hash for two days | `docs/RUNBOOK.md`, `docs/CREW.md` |

## The API
| What could go wrong | What stops it | Where |
|---|---|---|
| An endpoint added without a role | Each router declares one; tests for 401 and 403 | `api/api.py`, `test_roles.py` |
| Results changed without trace | Only committee roles can write; penalties carry a public reason; changes keep a history | `api/manage.py` |
| Floods of sign-ups or requests by email | Honeypot, CSRF check, limits per address | `crew/api.py` |
| A huge or odd import file | Committee only; limits on bytes and rows; all or nothing | `api/manage.py` |
| A name that runs as a spreadsheet formula | Exports defuse it | `results/csv_export.py` |
| The server is made to call somewhere else | Outside addresses come from settings, never from a visitor | `accounts/`, `crew/events_sync.py` |

## Trusted as given
The server and its administrator, the club's Cognito pool, AWS, and the packages in the lock files. `docs/RUNBOOK.md`
covers the server. Limits everyone should know about are in `docs/AUTHENTICATION.md` under "Not covered".
