"""What the narrower committee logins may change. Race committee ("rc") may do everything under /api/manage; a
"viewer" may only read; a "scorer" may read and may make the few writes that scoring an existing race needs.

Deny by default: a new endpoint is closed to both until it is listed here.
"""
import re

from ninja.errors import HttpError

READ_METHODS = ("GET", "HEAD", "OPTIONS")
SCORER_WRITES = [
    ("PUT", r"/races/\d+"),                    # status and "results final" only (checked in the view)
    ("PUT", r"/races/\d+/starts"),             # start time and course
    ("PUT", r"/starts/\d+/finishes"),
    ("DELETE", r"/finishes/\d+"),
    ("POST", r"/starts/\d+/reresolve"),        # re-read the boats' stored ratings
    ("POST", r"/starts/\d+/move-boat"),        # this race only (checked in the view)
    ("DELETE", r"/starts/\d+/boats/\d+"),      # clear a result; not the series entry (checked in the view)
    ("POST", r"/series/\d+/entries/add"),      # a registered boat joining; no edits (checked in the view)
]


def check(role: str, request, also_viewer: bool = False) -> None:
    if role not in ("viewer", "scorer") or request.method in READ_METHODS:
        if role == "scorer" and not also_viewer and "/manage/crew/" in request.path:
            raise HttpError(403, "This account cannot do that")          # skippers' and crew contact details
        return
    path = request.path.split("/manage", 1)[-1].rstrip("/")
    if role == "scorer" and any(request.method == m and re.fullmatch(p, path) for m, p in SCORER_WRITES):
        return
    raise HttpError(403, "This account cannot do that")


def is_scorer(request) -> bool:
    from accounts.models import account_role
    return account_role(request.user) == "scorer"


def refuse_for_scorer(request, condition: bool, what: str) -> None:
    if condition and is_scorer(request):
        raise HttpError(403, f"A race scorer cannot {what}")
