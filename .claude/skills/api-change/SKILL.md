---
name: api-change
description: Add or change an API endpoint, schema or database model, including roles, migrations and generated types. Use when editing backend api, models or schemas.
---

# API or model change

1. Decide who may call it: public, `crew`, `skipper`, or the race committee roles. Declare it the way nearby endpoints do
   (`backend/api/permissions.py`), and check ownership of every ID the client sends.
2. For a model change, create the migration with
   `python -m uv run --project backend python backend/manage.py makemigrations`, and read it. It must be safe on a
   database with real results: defaults for new fields, and nothing dropped without asking. Try it with `DATA_DIR` set
   to a throwaway folder, never on `data/`.
3. Write tests: it works for the right role, 403 for the other roles, 401 signed out, and no contact details in public
   output.
4. Run `npm run gen:api` and keep `openapi.json` and `frontend/src/api/schema.d.ts` in the same commit.
5. Check that `python -m uv run --project backend python backend/manage.py makemigrations --check` is clean, then run
   `npm run test:py:fast` and `npm run test:web`.
6. Update the rows it touches in the `asvs` checklist. For a new way in, use the `threat-model` skill first.
7. Update the matching file in `docs/`. New settings go in `.env.example` and `docs/CONFIGURATION.md`.
