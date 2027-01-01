# What a review looks for

Used by the review before each push, by `/review`, and by people. The reviewer did not write the change.

**The question to answer:** if a club installs this, who could be hurt or misled? Sailors rely on the results, people have
given the club their contact details, and the next person to change this code may be a volunteer with an evening to spare.

## Results
- The same inputs give the same results, and a scoring change names its rule and has expected values worked out by hand.
  A test that repeats what the code returned proves nothing; check one value yourself.
- Results already published do not change without the change saying so.
- Ties, discards, abandoned races, penalties, redress, guests, missing or negative ratings, and finishes after midnight
  still work.

## Security: OWASP ASVS 5.0.0, Level 2
Cite the requirement, for example `v5.0.0-8.2.2`. The ones that matter most here:

- **Access (V8).** Each endpoint declares who may call it. Only the race committee roles reach `/api/manage/*`, within
  `backend/api/permissions.py`. An ID from the client is checked for ownership. Tests cover 403 and 401.
- **Personal data (V14, V15.3).** Public responses, CSV and PDF files carry no contact details, payments, account data or
  draft series. Nothing personal is in logs or URLs.
- **Sign-in (V6, V7, V9, V10).** Both modes still hold: password code calls `require_password_mode()`, and tokens are
  checked for signature, issuer, audience, expiry and use.
- **Input (V1, V2).** The server validates. Writes without a login keep the CSRF check, honeypot and rate limit.
- **Deployment (V12, V13).** The security headers and proxy address handling in `deploy/Caddyfile`, closed ports, and
  secrets only in `.env`.
- **Public repository.** No club's names, addresses, keys or data, and no description of an unfixed weakness.

## Quality
- It does what the commits say, including the empty case and the error case.
- Migrations are safe on a database with real results, and the generated API files match the API.
- Links work under a base path, and screens work on a phone.
- New behaviour has a test that would fail without it. No test, check or rule was loosened to get through.
- It is no bigger or cleverer than it needs to be, and fits the code around it.

## Severity
- **Critical:** someone can already use it to read or change people's details, take over an account or alter results; or
  it loses data.
- **High:** the same with one more condition; a wrong or silently changed result; a Level 2 requirement the code met before
  and now does not; private data in a tracked file; or a main task that no longer works.
- **Medium:** a real defect with limited effect, or untested behaviour that matters.
- **Low:** worth fixing when someone is next in the file.

Critical and high stop a push, so keep them for problems you traced through the code and can describe as "this person
does this, and this happens". Put a suspicion at medium and say what would settle it. Leave out style preferences and
problems that were there before. Finding nothing is a fine result.
