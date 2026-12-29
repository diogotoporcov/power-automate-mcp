"""Read the local Classic repository subset without interpreting arbitrary Robin."""

import base64
import json
import re
import struct
import zlib
from dataclasses import dataclass, field
from typing import Any

MARKER = "# [ControlRepository][PowerAutomateDesktop]"
_MAX_IMAGE_PIXELS = 1024 * 1024
type Record = dict[str, Any]

_HEADER = re.compile(r"(?m)^" + re.escape(MARKER) + r"(?=\r?$)")
_INDEX = r"\['((?:\\.|[^'\\])*)'\]"
_PATH = re.compile(r"(?<!\w)appmask" + _INDEX + "(?:" + _INDEX + r")?(?!\[)")
_IMAGE = re.compile("imgrepo" + _INDEX + r"(?!\[)")
_MAX_CHARS = 1048576
type Path = tuple[str, str]


def check_png(value: str) -> str:
    """Accept bounded, non-interlaced RGB or RGBA PNG data without file access."""
    data = base64.b64decode(value, validate=True)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Expected PNG")

    offset = 8
    compressed = bytearray()
    height = stride = 0

    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset : offset + 4], "big")
        kind = data[offset + 4 : offset + 8]
        payload = data[offset + 8 : offset + 8 + size]
        end = offset + 8 + size

        if end + 4 > len(data) or zlib.crc32(data[offset + 4 : end]) != int.from_bytes(
            data[end : end + 4], "big"
        ):
            raise ValueError("Invalid PNG chunk")

        if offset == 8:
            if kind != b"IHDR" or size != 13:
                raise ValueError("Invalid PNG header")

            width, height, depth, color, method, filters, interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            if (
                not 0 < width * height <= _MAX_IMAGE_PIXELS
                or depth != 8
                or color not in (2, 6)
                or method
                or filters
                or interlace
            ):
                raise ValueError("Unsupported PNG layout")

            stride = 1 + width * (3 if color == 2 else 4)

        elif kind == b"IDAT":
            compressed.extend(payload)

        elif kind == b"IEND" and not size and end + 4 == len(data):
            decoder = zlib.decompressobj()
            try:
                pixels = decoder.decompress(compressed, stride * height + 1)
            except zlib.error:
                raise ValueError("Invalid PNG stream") from None

            if (
                not decoder.eof
                or decoder.unused_data
                or len(pixels) != stride * height
                or any(x > 4 for x in pixels[::stride])
            ):
                raise ValueError("Invalid PNG pixels")

            return value

        elif kind not in (b"pHYs", b"sRGB", b"gAMA", b"cHRM"):
            raise ValueError("Unsupported PNG chunk")

        offset = end + 4

    raise ValueError("Incomplete PNG")


def _object(pairs: list[tuple[str, Any]]) -> Record:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate repository field")

    return obj


def _json(source: str) -> Record:
    data = json.loads(source, object_pairs_hook=_object)
    if not isinstance(data, dict):
        raise ValueError("Invalid repository object")

    return data


def _canonical(node: Record) -> str:
    # Only native identity and generated storage paths may vary. Keep the PNG itself.
    content = {
        k: v for k, v in node.items() if k not in ("InstanceId", "ScreenshotPath", "Controls")
    }
    selectors = content["Selectors"]
    if (
        not isinstance(selectors, list)
        or not selectors
        or len(selectors) > 128
        or node.get("SelectorCount", len(selectors)) != len(selectors)
    ):
        raise ValueError("Invalid selector list")

    for selector in selectors:
        if not isinstance(selector, dict) or not isinstance(selector["Elements"], list):
            raise ValueError("Invalid selector")

        if selector.get("IsCustom") and not (
            isinstance(selector.get("CustomSelector"), str) and selector["CustomSelector"].strip()
        ):
            raise ValueError("Missing custom selector")

        if selector.get("IsCustom") is True and selector.get("Properties") == ["UserModified"]:
            selector["Properties"] = []

    return json.dumps(content, allow_nan=False, sort_keys=True)


@dataclass(repr=False)
class Repository:
    """Evidence indexed by the actual names used in the action body."""

    controls: dict[Path, tuple[str, str]] = field(default_factory=dict)
    images: dict[str, str] = field(default_factory=dict)
    image_metadata: str = ""
    metadata: str = ""

    def include(self, other: "Repository") -> None:
        """Reject a changed definition during a compound observation."""
        if other.metadata:
            if self.metadata and self.metadata != other.metadata:
                raise ValueError("Repository metadata changed")

            self.metadata = other.metadata

        if other.image_metadata:
            if self.image_metadata and self.image_metadata != other.image_metadata:
                raise ValueError("Image repository metadata changed")

            self.image_metadata = other.image_metadata

        for name, value in other.images.items():
            if self.images.setdefault(name, value) != value:
                raise ValueError("Functional image changed")

        for path, pair in other.controls.items():
            if self.controls.setdefault(path, pair) != pair:
                raise ValueError("Repository content changed")


def _decode(source: str) -> Repository:
    envelope = _json(source)
    symbols = envelope.pop("ControlRepositorySymbols")
    image_symbol = envelope["ImageRepositorySymbol"]
    images = _json(image_symbol.pop("Repository"))
    if (
        image_symbol["Name"] != "imgrepo"
        or images["Version"] != 1
        or images["Folders"] != []
        or not isinstance(images["Images"], list)
        or envelope.get("ConnectionReferences")
    ):
        raise ValueError("Unsupported repository dependencies")

    result = Repository()
    names_seen: set[str] = set()
    image_ids: set[str] = set()
    for image in images.pop("Images"):
        key, uid = image["Name"], image["Id"]
        if not key or not uid or key.casefold() in names_seen or uid.casefold() in image_ids:
            raise ValueError("Ambiguous functional image")

        names_seen.add(key.casefold())
        image_ids.add(uid.casefold())
        check_png(image["Screenshot"])
        # Preserve the entire record including storage path, ID and unknown metadata.
        result.images[key] = json.dumps(image, allow_nan=False, sort_keys=True)

    result.image_metadata = json.dumps([images, envelope], allow_nan=False, sort_keys=True)
    if symbols == [] and result.images:
        return result

    (symbol,) = symbols
    if symbol["Name"] != "appmask" or symbol["ImportMetadata"]["Type"] != "Local":
        raise ValueError("Unsupported repository")

    meta = symbol["ImportMetadata"]
    if meta.get("ConnectionString") or meta.get("DesktopType") != "local":
        raise ValueError("Expected a local desktop")

    # The Designer substitutes the local display language.
    meta.pop("DisplayName", None)
    repo = _json(symbol.pop("Repository"))
    if repo["Version"] != 1:
        raise ValueError("Unsupported control repository version")

    seen: set[str] = set()

    identities: set[str] = set()

    def identify(node: Record) -> None:
        if "InstanceId" not in node:
            return

        identity = node["InstanceId"]
        if not isinstance(identity, str) or not identity or identity.casefold() in identities:
            raise ValueError("Invalid or repeated native identity")

        identities.add(identity.casefold())

    for screen in repo.pop("Screens"):
        identify(screen)
        name = screen["Name"]
        if (
            not isinstance(name, str)
            or not name
            or name.casefold() in seen
            or not isinstance(screen["Controls"], list)
        ):
            raise ValueError("Invalid screen")

        seen.add(name.casefold())
        parent = _canonical(screen)
        if not screen["Controls"]:
            result.controls[name, ""] = parent, ""

        names: set[str] = set()
        for element in screen["Controls"]:
            identify(element)
            if element.get("Controls"):
                raise ValueError("Unsupported nested control")

            leaf = element["Name"]
            if not isinstance(leaf, str) or not leaf or leaf.casefold() in names:
                raise ValueError("Invalid control")

            names.add(leaf.casefold())
            result.controls[name, leaf] = parent, _canonical(element)

    if not result.controls:
        raise ValueError("Missing controls")

    result.metadata = json.dumps([symbol, repo, envelope], allow_nan=False, sort_keys=True)
    return result


def references(body: str, *, images: set[str] | None = None) -> set[Path]:
    """Scan unquoted appmask paths, skipping comments and literal text."""
    paths: set[Path] = set()
    i = 0
    while i < len(body):
        if body.startswith("/#", i):
            end = body.find("#/", i + 2)
            if end < 0:
                raise ValueError("Incomplete comment")

            i = end + 2

        elif body[i] == "#":
            i = body.find("\n", i) + 1
            if not i:
                break

        elif body[i] in "'\"":
            quote = body[i] * 3 if body.startswith(body[i] * 3, i) else body[i]
            i += len(quote)
            while i < len(body) and not body.startswith(quote, i):
                i += 2 if body[i] == "\\" else 1

            i += len(quote)

        elif body.startswith("imgrepo[", i) and (
            i == 0 or not (body[i - 1].isalnum() or body[i - 1] == "_")
        ):
            image = _IMAGE.match(body, i)
            if not image or not image[1] or images is None:
                raise ValueError("Unresolved image reference")

            images.add(re.sub(r"\\(['\\])", r"\1", image[1]))
            i = image.end()

        elif body.startswith("appmask[", i) and (
            i == 0 or not (body[i - 1].isalnum() or body[i - 1] == "_")
        ):
            match = _PATH.match(body, i)
            if not match or match[2] == "":
                raise ValueError("Invalid control reference")

            screen, leaf = (re.sub(r"\\(['\\])", r"\1", part) for part in match.groups(""))
            paths.add((screen, leaf))
            i = match.end()

        else:
            i += 1

    return paths


def split(text: str) -> tuple[str, Repository]:
    """Recognize only a complete terminal envelope outside multiline literals."""
    if MARKER not in text:
        return text, Repository()

    from .robin import _units

    if len(text) > _MAX_CHARS:
        raise ValueError("Repository exceeds the transport limit")

    for index, match in enumerate(_HEADER.finditer(text)):
        if index > 8:
            raise ValueError("Ambiguous repository headers")

        body = text[: match.start()]
        try:
            list(_units(body))
        except ValueError:
            continue

        try:
            repo = _decode(text[match.end() :])
            images: set[str] = set()
            if (
                references(body, images=images) != repo.controls.keys()
                or images != repo.images.keys()
            ):
                raise ValueError("Unresolved repository reference")

        except (AttributeError, KeyError, IndexError, TypeError, ValueError, RecursionError):
            raise ValueError("Invalid local control repository") from None

        return body, repo

    return text, Repository()
