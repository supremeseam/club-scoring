---
name: prd
description: Plan a feature before it is built - a one-page brief, or a fuller PRD with the technical approach. Use when asked for a brief, PRD, spec, requirements or design, or when a change crosses several files, adds data or is hard to undo.
---

# Plan a feature

The plan lets a maintainer agree to something before the work is done, and gives whoever builds and
reviews it the same idea of finished. Write what those people need to decide, and no more.

**How much to write.** A small fix needs no plan; say so and list the files. Most features need the brief, on one page.
Add the rest when the change is large, costs money, adds personal data or is hard to undo.

Describe what really exists: read the code and docs it touches, and name the files. Ask the person only what you cannot
find out and what would change the scope, all at once. Everything else goes under open questions.

Use plain language. Mark anything unknown `[VERIFY]` rather than guessing a number, date or quote. Examples use
`seed_demo` boats and made-up people, with no club names or addresses, because this repository is public. A scoring
feature includes an example worked out by hand.

For a feature going through Spec Kit, this is the input to `/speckit-specify`.

Save it as `docs/prd/<short-name>.md`, then let the person agree before you build.

## Template

```markdown
# <Feature>

Status: draft | agreed by <role> on <date>

## Brief
**Problem:** who has it, and what happens today.
**Outcome:** what they can do afterwards, and how we will tell.
**Not included:** what is left out, and why.

**Done when:** (each one something a person can try and see pass or fail, including the empty case, the error case and a
phone-sized screen where they apply)
1.

**Personal data and access:** what is collected, shown or sent, who can see it, and how long it is kept. "None" is an
answer.
**Open questions:** each with who can answer it.

## Approach
(for larger changes)
**Options:** the real ones, including the smallest, with cost and risk. Then the choice, and what would change it.
**Changes:** each file or service, in an order that keeps the tests passing.
**Existing records:** what happens to them. Whether any published result changes.
**Misuse:** what the `threat-model` skill turned up, and the ASVS requirements that apply.
**Release and undo:** migrations, new settings in `.env.example`, and how to go back.
**Upkeep:** what volunteers will have to do, and how often.
```
