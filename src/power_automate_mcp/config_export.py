"""Render one validated local stdio configuration for supported clients."""

import json
import os
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Self

import tomli_w
from pydantic import BaseModel, ConfigDict, FilePath, ValidationError, model_validator

from .access import load_policy
from .installation import InstallationError, resolve_executable
from .modes import Mode, Settings


class ConfigFormat(StrEnum):
    """Group clients by the structure they consume."""

    MCP_JSON = "mcpServers"
    CODEX_TOML = "mcp_servers"
    VSCODE_JSON = "servers"


def export_config(settings: Settings, target: ConfigFormat, *, complete: bool) -> str:
    """Serialize the current installation and its effective startup settings."""
    env = {}

    if settings.policy_path is not None:
        load_policy(settings.policy_path)
        env["POWER_AUTOMATE_MCP_POLICY"] = settings.policy_path

    if settings.mode != Mode.HEADLESS:
        if not settings.desktop:
            # Dropping this veto would re-enable desktop access in the client.
            env["POWER_AUTOMATE_MCP_DESKTOP"] = "disabled"

        if complete and settings.desktop and settings.locale is not None:
            env["POWER_AUTOMATE_MCP_LOCALE"] = settings.locale

    try:
        config = StdioServerConfig(
            command=resolve_executable(), args=("--mode", settings.mode), env=env or None
        )

    except ValidationError:
        raise InstallationError(
            "The installed launcher is no longer available. Run 'where' again."
        ) from None

    entry = config.model_dump(mode="json", exclude_none=True)

    if target == ConfigFormat.VSCODE_JSON:
        entry = {"type": "stdio", **entry}

    document = {target.value: {"power-automate": entry}}
    return (
        tomli_w.dumps(document)
        if target == ConfigFormat.CODEX_TOML
        else json.dumps(document, indent=2) + "\n"
    )


def write_config(destination: Path, content: bytes) -> None:
    """Publish a complete UTF-8 export without replacing any existing entry."""
    temporary: Path | None = None
    published = False

    try:
        if os.path.lexists(destination):
            raise FileExistsError

        with NamedTemporaryFile(
            dir=destination.parent, prefix=".mcp-config-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())

        if os.name == "nt":
            temporary.rename(destination)
            temporary = None

        else:
            os.link(temporary, destination)

        published = True

    except FileExistsError:
        raise InstallationError("Output already exists. Choose a new file.") from None

    except OSError:
        raise InstallationError(
            "Cannot save the configuration. Check that the output directory exists, "
            "is writable, and supports publishing a new file."
        ) from None

    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)

            except OSError:
                state = "Configuration saved" if published else "Configuration not saved"
                raise InstallationError(
                    f"{state}. A temporary .mcp-config- file could not be removed."
                ) from None


class StdioServerConfig(BaseModel):
    """Validated command and arguments for stdio startup."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    command: FilePath
    args: tuple[str, Mode]
    env: dict[str, str] | None = None

    @model_validator(mode="after")
    def validate_launch(self) -> Self:
        """Require the console launcher and a pinned startup mode."""
        if not Path(self.command).is_absolute() or self.args[0] != "--mode":
            raise ValueError("Expected an absolute launcher and an explicit mode.")

        return self
