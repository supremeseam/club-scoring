---
name: scoring-change
description: Change or fix how races or series are scored, with hand-checked tests. Use for anything that affects corrected times, points, ties, discards, penalties, redress, ratings or pursuit starts.
---

# Scoring change

1. Name the rule: the Racing Rules of Sailing number, or the club option. If you cannot, stop and ask.
2. Find the code in `backend/scoring/` (`phrf_tod.py`, `low_point.py`, `pursuit.py`) and its tests. Keep Django out of it.
3. Work out an example by hand before changing code. Show the arithmetic in the conversation, and in a test comment.
4. Add that example as a failing test in `backend/tests/test_scoring.py` (pursuit: `test_pursuit.py`). Run
   `npm run test:py -- -k <name>` and see it fail for the right reason.
5. Make the change, then run `npm run test:py:fast`. If an existing expected value changes, stop and explain why
   before editing that test.
6. Say which existing races or series would score differently once rescored. Never let published results change silently.
7. Do no scoring maths in the front end. Update "Scoring rules implemented" in `README.md` if behaviour changed.
