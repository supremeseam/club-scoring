# ASVS 5.0.0 Level 2 checklist: scoring app

First pass 2026-12-31, from the code. It is not a certificate, and a club's own server and settings are not covered.

- **Met**: the evidence is in this repository.
- **Open**: not met, or only partly. No deviation has been accepted yet.
- **Check**: not looked at closely enough to say.
- **N/A**: the app does not have the feature.

`docs/AUTHENTICATION.md` explains most of the sign-in rows. "Cognito mode" means `AUTH_MODE=cognito`.

## V1 Encoding and sanitising
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 1.1.1, 1.1.2 | Decode once, escape last | Check | |
| 1.2.1, 1.3.1, 3.2.2 | Text shown as text | Met | React escapes it; no raw HTML is set anywhere in `frontend/src` |
| 1.2.2, 1.2.3 | URLs and JSON built safely | Check | |
| 1.2.4 | Queries cannot be injected | Met | Django ORM |
| 1.2.5, 1.3.2 | No system commands or `eval` with input | Met | None in `backend/` |
| 1.2.9 | Patterns built from input are escaped | Check | |
| 1.3.3 | Input cleaned before risky use | Check | CSV exports defuse formulas (`results/csv_export.py`); PDF and email not reviewed |
| 1.3.4, 1.3.5, 1.3.7, 1.3.10 | SVG, markup, templates, format strings from input | Check | |
| 1.3.6, 15.3.2 | Server requests to outside addresses | Check | Addresses come from settings, never from a visitor (`accounts/cognito.py`, `accounts/member_boats.py`, `crew/events_sync.py`) |
| 1.3.11 | Email headers cannot be injected | Check | Django refuses line breaks in headers |
| 1.2.6, 1.2.7, 1.2.8, 1.3.8, 1.3.9 | LDAP, XPath, LaTeX, JNDI, memcache | N/A | Not used |
| 1.4.1, 1.4.2, 1.4.3 | Memory safety | N/A | Python and TypeScript |
| 1.5.1 | XML | N/A | No XML is read |
| 1.5.2 | Reading stored or sent objects | Met | JSON through Ninja schemas |

## V2 Validation and business rules
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 2.1.1, 2.1.2, 2.1.3 | Rules written down | Check | Scoring rules in `README.md`, limits in `docs/CREW.md` |
| 2.2.1, 2.2.2, 2.2.3 | Server validates, including combinations | Met | Ninja schemas and model checks; `test_required.py` |
| 2.3.1, 2.3.2 | Steps in order, limits applied | Check | |
| 2.3.3 | All or nothing | Met | `transaction.atomic` around multi-step writes |
| 2.3.4 | No double use | Check | |
| 2.4.1 | Protection from automated use | Open | Sign-in and the anonymous crew forms are limited; public pages are not, as `docs/AUTHENTICATION.md` says |

## V3 Browser protection
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 3.2.1, 4.1.1 | Right content type | Check | |
| 3.3.1, 3.3.3 | Cookie names and `Secure` | Open | `Secure` is set in production; the names have no prefix |
| 3.3.2, 3.3.4 | `SameSite`, `HttpOnly` | Met | `config/settings.py`. The CSRF cookie is readable on purpose |
| 3.4.1, 3.4.3, 3.4.4, 3.4.5, 3.4.6 | HSTS, CSP, no-sniff, referrer, no framing | Met | `deploy/Caddyfile`, on every response |
| 3.4.2 | Cross-origin rules | Met | No cross-origin access is offered |
| 3.5.1, 3.5.2, 3.5.3 | Changes cannot be forged from another site | Met | CSRF token on every write; a bearer token in Cognito mode |
| 3.5.4 | Apps on separate host names | Open | `BASE_PATH` lets a club serve the app under its main site; its own address is the separate choice |
| 3.5.5 | Messages between windows | N/A | Not used |
| 3.7.1 | No retired browser technology | Met | |
| 3.7.2 | Redirects to other sites | Met | Only to addresses in settings (`deploy/Caddyfile`) |

## V4 API
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 4.1.2 | API does not redirect from HTTP | Check | |
| 4.1.3 | Proxy headers cannot be faked by visitors | Met | Caddy overwrites them; `test_caddy_proxy.py` |
| 4.2.1 | Request boundaries | Check | Caddy and gunicorn |
| 4.3.1, 4.3.2, 4.4.1, 4.4.2, 4.4.3, 4.4.4 | GraphQL and WebSocket | N/A | Not used |

## V5 Files
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 5.2.1 | Upload size | Met | One upload, the race committee's CSV of boats, with limits on bytes and rows (`api/manage.py`) |
| 5.1.1, 5.2.2 | Upload types | Check | The file is read as text, never stored |
| 5.2.3 | Compressed files | N/A | None accepted |
| 5.3.1, 5.3.2 | Stored files cannot run, safe paths | Check | |
| 5.4.1, 5.4.2 | Download names | Met | Built from record numbers (`api/api.py`) |
| 5.4.3 | Virus scan | N/A | Uploads are not passed on |

## V6 Sign-in
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 6.1.1, 6.1.3, 6.3.4 | Sign-in paths and limits written down | Met | `docs/AUTHENTICATION.md` |
| 6.1.2, 6.2.11 | Club-related words refused | Met | `accounts/validators.py` |
| 6.2.1, 6.2.2, 6.2.3, 6.2.4, 6.2.5, 6.2.6, 6.2.7, 6.2.8, 6.2.9, 6.2.10 | Password basics | Met | 15 to 256 characters, any kind, 20,000 common ones refused; `test_auth_hardening.py` |
| 6.2.12 | Breached passwords refused | Open | Offline list only, as `docs/AUTHENTICATION.md` says |
| 6.3.1 | Guessing and stuffing | Met | Limits per address and per account |
| 6.3.2 | No default accounts | Met | Only the local demo data has them |
| 6.3.3 | Second factor | Open | Optional (`REQUIRE_2FA`), as `docs/AUTHENTICATION.md` says; in Cognito mode the club's pool decides |
| 6.4.1 | Temporary passwords | Check | Must be replaced at first sign-in |
| 6.4.2 | No secret questions | Met | |
| 6.4.3, 6.4.4 | Reset and lost factor | Check | Done by an administrator |
| 6.5.1, 6.5.2, 6.5.3, 6.5.4, 6.5.5 | One-time codes | Check | Authenticator app codes, when switched on |
| 6.6.1, 6.6.2, 6.6.3 | Codes by text or email | N/A | Not used in password mode |
| 6.8.1, 6.8.2, 6.8.4 | Outside sign-in | Met | Accounts are keyed by `sub`, signatures checked, committee group read on each request; `test_cognito.py` |
| 6.8.3 | SAML | N/A | Not used |

## V7 Sessions
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 7.1.1, 7.1.3 | Session rules written down | Met | `docs/AUTHENTICATION.md` |
| 7.1.2 | Sessions at the same time | Open | Not written down |
| 7.2.1, 7.2.2, 7.2.3, 7.2.4 | Tokens made and checked on the server | Met | Django sessions, renewed at sign-in |
| 7.3.1, 7.3.2 | Idle and overall limits | Met | 12 hours and 7 days; `accounts/middleware.py` |
| 7.4.1 | Sign-out ends the session | Open | Met in password mode. In Cognito mode tokens last until they expire, as `docs/AUTHENTICATION.md` says |
| 7.4.2 | Closed accounts lose access | Met | Inactive accounts are refused on each request |
| 7.4.3 | End other sessions after a password change | Met | Always done; `test_auth_hardening.py` |
| 7.4.4 | Sign-out easy to find | Check | |
| 7.4.5 | Administrator can end sessions | Check | |
| 7.5.1 | Sign in again before sensitive changes | Check | A new password needs the old one |
| 7.5.2 | People see and end their sessions | Open | |
| 7.6.1, 7.6.2 | Sign-in service and app agree | Check | |

## V8 Access
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 8.1.1, 8.1.2 | Rules written down | Met | `AGENTS.md`, `docs/CREW.md` |
| 8.2.1, 8.3.1 | Each endpoint limited to a role, on the server | Met | Each router declares who may call it; `api/permissions.py` refuses the narrower committee roles by default; `test_roles.py` |
| 8.2.2 | Only your own boats and sign-ups | Met | Ownership checks in `crew/api.py`; `test_crew.py` |
| 8.2.3 | Field by field | Met | Public schemas leave out contact and payment data; a test enforces it |
| 8.4.1 | Separate customers | N/A | One club per copy |

## V9 Tokens
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 9.1.1, 9.1.2, 9.1.3, 9.2.1, 9.2.2, 9.2.3 | Signature, algorithm, keys, dates, kind, audience | Met | `accounts/cognito.py`: RS256 only, keys from the configured pools; `test_cognito.py` |
| 9.2.4 | Issuer separates audiences | N/A | The app issues no such tokens |

## V10 OAuth and OpenID Connect
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 10.1.1, 10.1.2, 10.2.1, 10.2.2 | Client side of sign-in | Check | The club's website signs people in; the app reads the tokens it leaves |
| 10.3.1, 10.3.2, 10.3.3, 10.3.4 | API uses access tokens properly | Open | Cognito mode accepts ID tokens, as `docs/AUTHENTICATION.md` says |
| 10.5.1, 10.5.3 | ID token replay, wrong issuer | Check | |
| 10.5.2, 10.5.4 | Person and audience from the token | Met | `accounts/cognito.py` |
| 10.5.5 | Back-channel logout | N/A | Not used |
| 10.4.1, 10.4.2, 10.4.3, 10.4.4, 10.4.5, 10.4.6, 10.4.7, 10.4.8, 10.4.9, 10.4.10, 10.4.11, 10.6.1, 10.6.2, 10.7.1, 10.7.2, 10.7.3 | Running a sign-in service | N/A | The club's Cognito pool does this |

## V11 Cryptography
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 11.1.1, 11.1.2 | Key policy and inventory | Open | Not written |
| 11.2.1, 11.2.2, 11.2.3, 11.3.1, 11.3.2, 11.3.3, 11.4.1, 11.4.3, 11.6.1 | Sound algorithms | Check | Django and PyJWT; no cipher code of our own |
| 11.4.2, 11.4.4 | Password storage | Met | Django's salted PBKDF2-SHA256; `test_auth_hardening.py` |
| 11.5.1 | Random values | Met | `secrets` and Django's own generators |

## V12 Connections
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 12.1.1, 12.1.2, 12.2.1, 12.2.2 | TLS for visitors | Met | Caddy's defaults with Let's Encrypt |
| 12.1.3 | Client certificates | N/A | Not used |
| 12.3.1, 12.3.2 | TLS to outside services | Check | |
| 12.3.3, 12.3.4 | TLS between parts | Open | Caddy and the app talk over a private Docker network on one server |

## V13 Configuration
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 13.1.1 | Outside services listed | Check | `docs/CONFIGURATION.md` |
| 13.2.1, 13.2.2, 13.2.3 | Services use their own limited access | Check | The server's role reaches its backup bucket only |
| 13.2.4, 13.2.5 | Allowed outside addresses | Open | Set in configuration, with no list enforced by the server |
| 13.3.1, 13.3.2 | Secrets kept in a vault | Open | In `.env` on the server |
| 13.4.1, 13.4.2, 13.4.3, 13.4.4 | No source, debug, listings or TRACE | Check | Production refuses to start without a real key |
| 13.4.5 | No internal pages exposed | Open | Needs a decision |

## V14 Data protection
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 14.1.1, 14.1.2, 14.2.4 | Data sorted by sensitivity, with rules | Open | Not written |
| 14.2.1 | No personal data in addresses | Check | |
| 14.2.2, 14.3.2 | Not cached | Open | Part of the API says so; the rest does not |
| 14.2.3 | No trackers | Met | None |
| 14.3.1, 14.3.3 | Browser storage | Check | |

## V15 Code and dependencies
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 15.1.1 | Update deadlines written down | Open | |
| 15.2.1 | Updates on time | Check | Dependabot and the CI audit |
| 15.1.2 | List of packages | Met | `uv.lock`, `package-lock.json` |
| 15.1.3, 15.2.2 | Slow or costly work | Open | PDF pages are not limited, as `docs/AUTHENTICATION.md` says |
| 15.2.3 | Nothing extra in production | Check | |
| 15.3.1, 15.3.3 | Only chosen fields in and out | Met | Ninja schemas |
| 15.3.4 | Visitor address | Met | `accounts/ip.py`; `test_caddy_proxy.py` |
| 15.3.5, 15.3.6, 15.3.7 | Types, prototypes, repeated parameters | Check | |

## V16 Logs and errors
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 16.1.1, 16.2.3 | List of logs | Open | Not written |
| 16.2.1, 16.2.2, 16.2.4 | Useful, consistent entries | Check | One format, through `log_event` |
| 16.2.5 | No personal data in logs | Check | Passwords and tokens are never logged |
| 16.3.1 | Sign-ins logged | Met | `accounts/signals.py` |
| 16.3.2, 16.3.3 | Refused access and bypass attempts logged | Open | |
| 16.3.4 | Unexpected errors logged | Met | Django |
| 16.4.1 | Log entries cannot be forged | Met | `log_event` escapes values |
| 16.4.2, 16.4.3 | Logs protected and separate | Open | They stay on the server |
| 16.5.1 | Plain error messages | Met | `DEBUG=0` in production |
| 16.5.2, 16.5.3 | Fails safely | Met | If sign-in keys cannot be fetched, requests are refused |

## V17 WebRTC
| Requirements | Topic | State | Evidence |
|---|---|---|---|
| 17.1.1, 17.2.1, 17.2.2, 17.2.3, 17.2.4, 17.3.1, 17.3.2 | Calls and video | N/A | Not used |
