"""Interpret passive Designer evidence without inferring authoring permissions."""

import re
from typing import Final, Literal, Self

from pydantic import Field

from .designer import designers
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

_MIN_ANCHORS: Final[int] = 2


class Evidence(Contract):
    """Private observations from a single verified window."""

    build: str | None = None
    mode: Mode = "unknown"
    anchors: dict[str, str] = Field(default_factory=dict)


class Language(Contract):
    """Observed language for one verified window, separate from any preference."""

    observed: str | None = None
    conflict: bool = False

    def update(self, observed: str | None, *, conflict: bool = False) -> Self:
        """Preserve absent evidence. Invalidate a disagreement until fresh evidence arrives."""
        if conflict or (observed and self.observed and self.observed != observed):
            return type(self)(conflict=True)

        if observed:
            return type(self)(observed=observed)

        return self

    def reconcile(
        self, evidence: Evidence, counters: Self, discovery: Evidence | None = None
    ) -> Self:
        """Combine compatible anchors only after checking overlapping observations."""
        current = _anchors(evidence)

        if discovery:
            prior = _anchors(discovery)

            if any(current[key] != prior[key] for key in current.keys() & prior.keys()):
                return type(self)(conflict=True)

            current = prior | current

        if not current:
            return self.update(counters.observed, conflict=counters.conflict)

        if self.observed:
            pack = designers().get(self.observed)

            if pack and any(current.get(key, text) != text for key, text in pack.anchors.items()):
                return type(self)(conflict=True)

        detected = identify(Evidence(anchors=current), None, None)

        if counters.conflict or "LOCALE_CONFLICT" in detected.diagnostics:
            return type(self)(conflict=True)

        observation = counters.update(detected.locale)

        return self.update(observation.observed, conflict=observation.conflict)


def _anchors(evidence: Evidence) -> dict[str, str]:
    return {key: value.strip() for key, value in evidence.anchors.items() if value.strip()}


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


def identify(
    evidence: Evidence,
    configured: str | None,
    preference: str | None,
    *,
    resolved: Language | None = None,
) -> Environment:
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

    observed = _anchors(evidence)
    packs = designers()
    matches = {
        language: [key for key, text in pack.anchors.items() if observed.get(key) == text]
        for language, pack in packs.items()
    }
    candidates = [lang for lang, keys in matches.items() if len(keys) >= _MIN_ANCHORS]
    detected = candidates[0] if len(candidates) == 1 else None
    if resolved is not None:
        detected = None if resolved.conflict else resolved.observed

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
    elif locale not in packs:
        diagnostics.append("UNSUPPORTED_LOCALE")

    expected = (
        packs[locale].anchors if locale and locale in packs else packs[ENGLISH_LOCALE].anchors
    )
    conflicts = [key for key, text in expected.items() if key in observed and observed[key] != text]

    compatible = any(
        keys
        and all(
            key not in observed or observed[key] == text
            for key, text in packs[lang].anchors.items()
        )
        for lang, keys in matches.items()
    )

    if (
        (resolved and resolved.conflict)
        or (locale in packs and conflicts)
        or (any(matches.values()) and not compatible)
        or (detected and locale != detected)
    ):
        diagnostics.append("LOCALE_CONFLICT")

    return Environment(
        build=evidence.build,
        version=version,
        mode=evidence.mode,
        locale=locale,
        locale_source=source,
        english_anchors=matches[ENGLISH_LOCALE],
        conflicting_anchors=conflicts,
        diagnostics=diagnostics,
    )
