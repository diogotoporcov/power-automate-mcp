"""Read packaged JSON without allowing duplicate keys or implicit language fallback."""

import json
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Final, Literal

ENGLISH_LOCALE: Final = "en-US"


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate properties at every depth of a JSON document."""
    result = dict(pairs)

    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")

    return result


def read_resource(path: Traversable) -> object:
    """Decode one UTF-8 resource for validation by its owner."""
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def english_labels(surface: Literal["console", "designer"]) -> object:
    """Read only the requested native label pack, independently of offline search."""
    locale = files(__package__).joinpath("data", "locales", ENGLISH_LOCALE)

    return read_resource(locale.joinpath(f"{surface}.json"))
