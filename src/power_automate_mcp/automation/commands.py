"""Check name availability before Console changes."""

from ..console import Blocked
from .library import View


def _available(view: View, name: str) -> None:
    if any(r.name.casefold() == name.casefold() for r in view.rows):
        raise Blocked("NAME_CONFLICT")

    if not view.complete:
        raise Blocked("INCOMPLETE_VIEW")
