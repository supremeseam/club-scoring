---
name: setup
description: Get a fresh clone of this repository running - tools, packages, git hooks, demo data and the local app. Use when someone has just cloned the repo or a command fails for a missing tool or package.
---

# Set up this repository

Finished means the app opens with demo data, the tests pass and the git hooks are on.

1. Check the tools: `git`, `node` 22 or newer, `python` 3.12 or newer and [uv](https://docs.astral.sh/uv/), which the
   scripts call through Python: `python -m uv --version`. Say what is missing and ask before installing anything.
2. `npm install` creates `.env`, installs both halves and turns on the git hooks. `git config --get core.hooksPath`
   should then say `.githooks`.
3. `npm run seed` loads demo data, and `npm run dev` serves http://localhost:5173. Both use `data/`. If that folder already
   holds a club's database, set `DATA_DIR` to a temporary folder first so it is left alone.
4. Check: `npm run lint`, `npm run test:py:fast` (about 20 seconds) and `npm run test:web`. The proxy tests are skipped
   unless Docker is running; CI always runs them.

The hooks warn and carry on without these:
- Semgrep runs through uv at each commit. The first run downloads it, which takes a minute or two.
- One signed-in AI tool (Claude Code, Codex or Gemini) reviews each push. It receives the branch's code.
  `git config review.tool gemini` picks one, and the top of `.githooks/pre-push.mjs` shows how to use another. The person
  signs in themselves.

`README.md` has a Docker-only way to run the app, and `npm run setup` helps a club fill in its own `.env`.
