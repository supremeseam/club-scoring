---
name: threat-model
description: Work out how a change could be misused and what stops it. Use before building anything that adds a way in, a role, a new kind of personal data, a file upload, or a connection to another service.
---

# Threat model

A short think before building, so that protection is designed in and not added after something goes wrong.

## For a change
Read [baseline.md](baseline.md), then work out what the change adds to it:

- **What is new:** the data, who it is about, and every way in or out, including emails, exports, logs and other services.
- **Who might misuse it:** start from the people in the baseline. Most trouble here comes from someone with an ordinary
  account, or none, trying what the screen does not offer.
- **What could go wrong:** pretending to be someone else, changing what is not theirs, seeing what is not theirs, denying
  they did it, overloading it, or gaining a higher role. Skip any that do not apply.
- **What stops it:** the control, where it is in the code, and the test that proves it.

Keep the ones that could really happen. For each, decide with the person whether to fix it, reduce it or leave it, and
record that in the plan. Name ASVS requirements where they fit.

It is done when every new way in has an answer to "who can call this, with what, and what do they get back", and
`baseline.md` is updated to match what was built.

This repository is public. Record controls here; take a weakness that is not fixed yet to the maintainer privately.
