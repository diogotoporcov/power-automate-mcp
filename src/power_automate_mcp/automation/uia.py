"""Share UI Automation queries and values absent from the generated type library."""

from enum import IntEnum
from typing import Any, Final

NO_SCROLL_PERCENT: Final[float] = -1.0
POPUP_CLASS: Final[str] = "Popup"


class UiaError(IntEnum):
    """Signed HRESULTs reported by comtypes for UI Automation provider errors."""

    ELEMENT_NOT_AVAILABLE = -2147220991
    NOT_SUPPORTED = -2147220988


def elements(parent: Any, scope: int, condition: Any) -> list[Any]:
    """Materialize matching controls without filtering offscreen items."""
    found = parent.FindAll(scope, condition)

    return [found.GetElement(i) for i in range(found.Length)]


def child_windows(uia: Any, lib: Any, parent: Any) -> list[Any]:
    """Find direct child windows, including owned popups and modal dialogs."""
    condition = uia.CreatePropertyCondition(
        lib.UIA_ControlTypePropertyId, lib.UIA_WindowControlTypeId
    )

    return elements(parent, lib.TreeScope_Children, condition)
