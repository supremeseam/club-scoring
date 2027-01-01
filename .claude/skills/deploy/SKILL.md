---
name: deploy
description: Help the maintainer release to a club's server and check it afterwards.
disable-model-invocation: true
---

# Deploy

This changes a live site that a club relies on, often on race day. The maintainer runs the commands on the server. You
prepare, explain and check, unless they ask you in this conversation to do more.

**Before:** `main` has the change and CI is green, because the server builds whatever is on `main`. Tell the maintainer
which migrations will run, whether any published result changes, and which new settings `.env` needs. Suggest another time
if racing is under way, and a fresh backup if there is a migration.

**Deploy, on the server:** `cd /opt/scoring && sudo bash deploy/deploy.sh`. It pulls `main`, builds, restarts and runs
migrations.

**After:** follow the checks in `docs/RUNBOOK.md`. It is done when the results page opens, someone can sign in, and what
changed works. `docs/RUNBOOK.md` also covers restoring a backup. It has no steps for going back to an
earlier version, so agree those with the maintainer before deploying.
