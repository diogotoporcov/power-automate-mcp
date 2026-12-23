"""Read packaged JSON without allowing duplicate keys or implicit language fallback."""

import json
import re
from collections.abc import Mapping
from functools import cache
from importlib.resources import files
from importlib.resources.abc import Traversable
from types import MappingProxyType
from typing import Final, Literal

ENGLISH_LOCALE: Final[str] = "en-US"


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate properties at every depth of a JSON document."""
    result = dict(pairs)

    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")

    return result


def read_resource(path: Traversable) -> object:
    """Decode one UTF-8 resource for validation by its owner."""
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


type Surface = Literal["console", "designer"]


@cache
def native_files() -> Mapping[Surface, Mapping[str, Traversable]]:
    """Index bundled surface files independently of catalog search packs."""
    result: dict[Surface, dict[str, Traversable]] = {"console": {}, "designer": {}}

    for directory in files(__package__).joinpath("data", "locales").iterdir():
        if not directory.is_dir() or not re.fullmatch(r"[a-z]{2}(?:-[A-Z]{2})?", directory.name):
            raise ValueError("Unexpected native locale directory")

        for surface, paths in result.items():
            path = directory.joinpath(f"{surface}.json")

            if path.is_file():
                if directory.name in paths:
                    raise ValueError("Duplicate native locale")

                paths[directory.name] = path

    return MappingProxyType({key: MappingProxyType(paths) for key, paths in result.items()})
