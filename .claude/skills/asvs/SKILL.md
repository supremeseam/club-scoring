---
name: asvs
description: Check a change, or the whole app, against OWASP ASVS 5.0.0 Level 2. Use when work touches sign-in, sessions, roles, endpoints, contact details, payments, uploads or deploy files, and when asked about security standards.
---

# ASVS Level 2 for the scoring app

**Why Level 2:** results are public, but the app also stores people's details: names, email addresses and phone numbers of
skippers and crew, login accounts, and who has paid. A club can also connect it to its member sign-in. Level 1 is the
floor for any site; Level 2 is for sites holding data people would be harmed by losing.

[checklist.md](checklist.md) lists every Level 1 and 2 requirement with its state here and the evidence. The full wording
is at https://github.com/OWASP/ASVS/tree/v5.0.0/5.0/en; read it for any requirement you rely on, because the checklist
only names the topic. Cite requirements as `v5.0.0-8.2.2`.

## For a change
Find the rows your change touches and make sure each is still true. Say in your summary which ones you checked and how; a
test is the best evidence. If the change makes an open row met, or a met row open, update the row in the same commit.

## For a wider check
Take one chapter at a time and settle its "Check" rows by reading the code. Mark a row Met only when you can point to the
file, setting or test that shows it.

## When a requirement is not met
Fix it if it is small and in scope. Otherwise leave the row Open and tell the maintainer. This repository is public, so
the row says only which requirement is open; how someone could use the gap goes to the maintainer privately, as
`SECURITY.md` asks. Only the maintainer can decide to live with a gap, and that is recorded in
`docs/SECURITY-DEVIATIONS.md` with the reason, the risk and who accepted it (start the file with the first one).

The app has no AI features, so OWASP's AI standard (AISVS) does not apply. That changes if one is added.
