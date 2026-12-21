"""Interpret passive Designer evidence without inferring authoring permissions."""

import re
from typing import Final, Literal

from pydantic import Field

from .designer import ENGLISH_ANCHORS
from .models import Contract
from .resources import ENGLISH_LOCALE

type Mode = Literal["unknown", "classic_sequence", "power_fx", "flowchart"]

type Diagnostic = Literal[
    "UNKNOWN_MODE",
    "UNSUPPORTED_MODE",
    "UNKNOWN_LOCALE",
    "UNSUPPORTED_LOCALE",
    "LOCALE_CONFLICT",
    "UNKNOWN_BUILD",
]

_MIN_ENGLISH_ANCHORS: Final = 2


class Evidence(Contract):
    """Private observations from a single verified window."""

    build: str | None = None
    mode: Mode = "unknown"
    anchors: dict[str, str] = Field(default_factory=dict)


class Environment(Contract):
    """Report observations independently of the selected language resources."""

    build: str | None = Field(description="Original executable version string when available.")
    version: list[int] | None = Field(description="Four numeric build components when reliable.")
    mode: Mode = Field(description="Verified flow mode or unknown without sufficient evidence.")
    locale: str | None = Field(description="Requested or detected resource locale, if resolved.")
    locale_source: Literal["explicit", "configured", "detected", "unknown"] = Field(
        description="Highest priority source of the locale decision."
    )
    english_anchors: list[str] = Field(description="Stable IDs with matching English labels.")
    conflicting_anchors: list[str] = Field(description="IDs with unexpected nonempty labels.")
    diagnostics: list[Diagnostic] = Field(
        description="Reasons to restrict use or review the environment."
    )


def identify(evidence: Evidence, configured: str | None, preference: str | None) -> Environment:
    """Prefer explicit and configured locales while retaining conflicting evidence."""
    version = None
    diagnostics: list[Diagnostic] = []

    if evidence.build and re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){3}", evidence.build):
        version = [int(part) for part in evidence.build.split(".")]

    else:
        diagnostics.append("UNKNOWN_BUILD")

    if evidence.mode == "unknown":
        diagnostics.append("UNKNOWN_MODE")
    elif evidence.mode != "classic_sequence":
        diagnostics.append("UNSUPPORTED_MODE")

    matches = []
    conflicts = []

    for key, expected in ENGLISH_ANCHORS.items():
        label = evidence.anchors.get(key, "").strip()

        if label == expected:
            matches.append(key.value)
        elif label:
            conflicts.append(key.value)

    detected = ENGLISH_LOCALE if len(matches) >= _MIN_ENGLISH_ANCHORS else None
    locale = preference or configured or detected
    source: Literal["explicit", "configured", "detected", "unknown"] = "unknown"

    if preference:
        source = "explicit"
    elif configured:
        source = "configured"
    elif detected:
        source = "detected"

    if locale is None:
        diagnostics.append("UNKNOWN_LOCALE")
    elif locale != ENGLISH_LOCALE:
        diagnostics.append("UNSUPPORTED_LOCALE")

    if (conflicts and (matches or locale == ENGLISH_LOCALE)) or (detected and locale != detected):
        diagnostics.append("LOCALE_CONFLICT")

    return Environment(
        build=evidence.build,
        version=version,
        mode=evidence.mode,
        locale=locale,
        locale_source=source,
        english_anchors=matches,
        conflicting_anchors=conflicts,
        diagnostics=diagnostics,
    )
