"""Resolve immutable startup settings without importing optional components."""

import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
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
    policy_path: str | None = field(default=None, repr=False)

    @classmethod
    def resolve(
        cls, modes: list[str], env: Mapping[str, str], *, windows: bool | None = None
    ) -> "Settings":
        """Reject conflicting sources and never echo environment values."""
        requested = set(modes)

        if "POWER_AUTOMATE_MCP_MODE" in env:
            requested.add(env["POWER_AUTOMATE_MCP_MODE"])

        if not requested.issubset(Mode):
            raise ValueError("Invalid POWER_AUTOMATE_MCP_MODE. Use full, read-only or headless.")

        if windows is None:
            windows = sys.platform == "win32"

        env_remedy = "Unset POWER_AUTOMATE_MCP_MODE or set it to 'headless'."

        if len(requested) > 1:
            message = "Conflicting modes. Use the same --mode and POWER_AUTOMATE_MCP_MODE."

            if not windows:
                message += " Use '--mode headless'. " + env_remedy

            raise ValueError(message)

        default = Mode.FULL if windows else Mode.HEADLESS
        mode = Mode(requested.pop()) if requested else default

        if not windows and mode != Mode.HEADLESS:
            remedy = "Run 'power-automate-mcp --mode headless' instead."

            if "POWER_AUTOMATE_MCP_MODE" in env:
                remedy = env_remedy

                if modes:
                    remedy += " Remove --mode or use '--mode headless'."

            raise ValueError(
                f"Mode '{mode.value}' is only supported on Windows.\n\n"
                f"Available modes: headless.\n\n{remedy}"
            )

        desktop = env.get("POWER_AUTOMATE_MCP_DESKTOP", "enabled")
        locale = env.get("POWER_AUTOMATE_MCP_LOCALE")

        if desktop not in {"enabled", "disabled"}:
            raise ValueError("Use enabled or disabled for POWER_AUTOMATE_MCP_DESKTOP.")

        if locale is not None and not re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", locale):
            raise ValueError("Use a language tag such as en-US for POWER_AUTOMATE_MCP_LOCALE.")

        return cls(
            mode,
            desktop == "enabled" and mode != Mode.HEADLESS,
            locale,
            env.get("POWER_AUTOMATE_MCP_POLICY"),
        )
