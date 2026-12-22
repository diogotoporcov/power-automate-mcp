"""Resolve immutable startup settings without importing optional components."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class Mode(StrEnum):
    """Choose the tools exposed for the lifetime of a connection."""

    FULL = "full"
    READ_ONLY = "read-only"
    HEADLESS = "headless"


@dataclass(frozen=True)
class Settings:
    """Keep the legacy desktop switch independent of tool visibility."""

    mode: Mode
    desktop: bool
    locale: str | None

    @classmethod
    def resolve(cls, modes: list[str], env: Mapping[str, str]) -> "Settings":
        """Reject conflicting sources and never echo environment values."""
        requested = set(modes)

        if "POWER_AUTOMATE_MCP_MODE" in env:
            requested.add(env["POWER_AUTOMATE_MCP_MODE"])

        if not requested.issubset(Mode):
            raise ValueError("Invalid POWER_AUTOMATE_MCP_MODE. Use full, read-only or headless.")

        if len(requested) > 1:
            raise ValueError("Conflicting modes. Use the same --mode and POWER_AUTOMATE_MCP_MODE.")

        mode = Mode(requested.pop()) if requested else Mode.FULL
        desktop = env.get("POWER_AUTOMATE_MCP_DESKTOP", "enabled")
        locale = env.get("POWER_AUTOMATE_MCP_LOCALE")

        if desktop not in {"enabled", "disabled"}:
            raise ValueError("Use enabled or disabled for POWER_AUTOMATE_MCP_DESKTOP.")

        if locale is not None and not re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", locale):
            raise ValueError("Use a language tag such as en-US for POWER_AUTOMATE_MCP_LOCALE.")

        return cls(mode, desktop == "enabled" and mode != Mode.HEADLESS, locale)
