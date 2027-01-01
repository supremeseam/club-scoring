---
description: Independent review of the current branch, including uncommitted work, before it is pushed. Changes nothing.
argument-hint: "[what the change is meant to do]"
---

Get an independent review of the current branch from the `reviewer` agent and pass on what it finds.

What the change is meant to do, if given: $ARGUMENTS

Tell the reviewer the scope and the purpose, but not your own view of the work, so that it reaches its own. When it
answers, check each critical or high finding against the code and say so if one is wrong, with the reason. Report whether
the branch is ready, the findings worst first, the test results, and what nobody checked. If the review did not finish,
say that instead of filling the gap yourself.

Offer to fix what was found, and wait for a yes.
