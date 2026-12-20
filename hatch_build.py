"""Publish one native library for the build host and bind it to the wheel."""

import platform
import shutil
import subprocess
import sysconfig
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class NativeBuild(BuildHookInterface[Any]):
    """Use the same Release publication for editable and distribution builds."""

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        """Compile on the target OS. Linux release builds also require auditwheel."""
        targets = {
            "win-amd64": ("win-x64", "PadRegex.dll", "win_amd64"),
            "linux-x86_64": ("linux-x64", "PadRegex.so", "linux_x86_64"),
        }
        target = targets.get(sysconfig.get_platform())

        if target is None or (target[0] == "linux-x64" and platform.libc_ver()[0] != "glibc"):
            raise RuntimeError("Native regex builds require Windows or glibc Linux on x64")

        rid, name, tag = target
        project = Path(self.root) / "src/dotnet/RegexEngine"
        subprocess.run(
            [
                "dotnet",
                "publish",
                str(project),
                "-c",
                "Release",
                "-r",
                rid,
                "-p:RestoreLockedMode=true",
                "-warnaserror",
            ],
            cwd=self.root,
            check=True,
        )

        self.library = project / "bin/Release/net10.0" / rid / "publish" / name
        self.member = "power_automate_mcp/" + name
        build_data["pure_python"] = False
        build_data["tag"] = "py3-none-" + tag

        if version == "editable":
            shutil.copyfile(self.library, Path(self.root) / "src" / self.member)

        else:
            build_data["force_include"][str(self.library)] = self.member

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        """Compare against this exact publication, including when building from an sdist."""
        if version == "editable":
            return

        with ZipFile(artifact_path) as archive:
            if archive.read(self.member) != self.library.read_bytes():
                raise ValueError("Native wheel member differs from published library")
