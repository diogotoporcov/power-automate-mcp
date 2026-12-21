"""Load and query a small offline catalog without a transport dependency."""

import json
import re
from importlib.resources import files
from importlib.resources.abc import Traversable

from pydantic import TypeAdapter

from .emission import Emission
from .models import ActionDefinition, Describe, Description, Labels, Match, Search, SearchResult


class QueryError(ValueError):
    """Report a fixed, safe diagnostic for a rejected catalog request."""


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)

    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")

    return result


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", value.casefold()))


class Catalog:
    """Index action records and search terms while retaining English display labels."""

    def __init__(
        self,
        actions: list[ActionDefinition],
        locales: dict[str, dict[str, Labels]],
        emission: dict[str, dict[str, Emission]] | None = None,
    ) -> None:
        """Take ownership of copies and reject ambiguous identities and broken label references."""
        self._actions: dict[str, ActionDefinition] = {}
        self._english: dict[str, Labels] = {}
        self._terms: dict[str, dict[str, int]] = {}

        for action in actions:
            if action.id in self._actions:
                raise ValueError(f"Duplicate action {action.id}")

            self._actions[action.id] = action.model_copy(deep=True)
            self._terms[action.id] = {}

        self._emission: dict[str, dict[str, Emission]] = {}

        for owner, policies in (emission or {}).items():
            definition = self._actions.get(owner)

            if not definition or policies.keys() - definition.variants.keys():
                raise ValueError("Unknown emission target")

            self._emission[owner] = {
                key: policy.checked(definition, key) for key, policy in policies.items()
            }

        aliases: dict[str, str] = {}

        for locale, pack in locales.items():
            for key, labels in pack.items():
                path = f"{locale}.{key}"

                if key not in self._actions:
                    raise ValueError(f"{path} missing action")

                params = self._actions[key].parameters

                for field in labels.parameters.keys() | labels.options.keys():
                    if field not in params:
                        raise ValueError(f"{path}.parameters.{field} unknown field")

                    for option in labels.options.get(field, {}):
                        if option not in params[field].options:
                            raise ValueError(f"{path}.options.{field}.{option} unknown option")

                if locale == "en-US":
                    self._english[key] = labels.model_copy(deep=True)

                terms = self._terms[key]

                if labels.name:
                    terms[labels.name.casefold()] = 1

                for alias in labels.aliases:
                    folded = alias.casefold()

                    if aliases.setdefault(folded, key) != key:
                        raise ValueError(f"{path}.aliases ambiguous alias")

                    terms[folded] = min(2, terms.get(folded, 2))

                for keyword in labels.keywords:
                    terms.setdefault(keyword.casefold(), 3)

    def native_identities(self) -> dict[str, str]:
        """Map only unique, case-sensitive native identities to reviewed records."""
        matches: dict[str, list[str]] = {}

        for key, action in self._actions.items():
            matches.setdefault(action.automation_id, []).append(key)

        return {native: keys[0] for native, keys in matches.items() if len(keys) == 1}

    def search(self, request: Search) -> SearchResult:
        """Rank exact technical matches first and break ties by canonical ID."""
        query = request.query.strip()
        folded = query.casefold()
        tokens = _tokens(query)
        ranked: list[tuple[int, str, Match]] = []

        for key, action in self._actions.items():
            signatures = {v.signature: k for k, v in action.variants.items()}
            technical = [key, action.automation_id, *signatures]
            terms = self._terms[key]

            if query in technical:
                rank = 0

            elif folded in terms:
                rank = terms[folded]

            elif tokens and tokens <= _tokens(" ".join([*technical, *terms])):
                rank = 3

            else:
                continue

            name = self._english.get(key, Labels()).name or key
            ranked.append(
                (
                    rank,
                    key,
                    Match(
                        id=key,
                        name=name,
                        automation_id=action.automation_id,
                        variant=signatures.get(query),
                    ),
                )
            )

        return SearchResult(
            matches=[m for _, _, m in sorted(ranked)[: request.limit]], total=len(ranked)
        )

    def authoring(self, key: str) -> tuple[ActionDefinition, dict[str, Emission]] | None:
        """Return isolated definition and emission rules for an exact canonical ID."""
        if key not in self._actions:
            return None

        policies = self._emission.get(key, {})

        return self._actions[key].model_copy(deep=True), {
            name: policy.model_copy(deep=True) for name, policy in policies.items()
        }

    def describe(self, request: Describe) -> Description:
        """Resolve explicit choices only.

        Raises:
            QueryError: The action, value or combination is unsupported.
        """
        if request.action not in self._actions:
            raise QueryError("UNKNOWN_ACTION: Search for a canonical action ID.")

        action = self._actions[request.action].model_copy(deep=True)
        labels = self._english.get(action.id, Labels())
        inputs = request.inputs

        for key, value in inputs.items():
            field = action.parameters.get(key)

            if not field or not field.accepts(value):
                raise QueryError(
                    "INVALID_INPUT: Check parameter IDs, Boolean types and option IDs."
                )

        variants = {
            k: v
            for k, v in action.variants.items()
            if all(key not in inputs or inputs[key] == value for key, value in v.when.items())
        }

        if not variants:
            raise QueryError("NO_VARIANT: Remove conflicting selectors and describe again.")

        fields = [
            {k for k, p in action.parameters.items() if p.available_when.items() <= v.when.items()}
            for v in variants.values()
        ]

        if not any(inputs.keys() <= available for available in fields):
            raise QueryError("INACTIVE_INPUT: Remove inactive fields or change the selector.")

        # Keep exploration independent of choices the caller has not made.
        visible = set().union(*fields)
        active = {k: p for k, p in action.parameters.items() if k in visible}
        outputs = {key: action.outputs[key] for v in variants.values() for key in v.outputs}

        return Description(
            id=action.id,
            automation_id=action.automation_id,
            description=action.description,
            reference=action.reference,
            name=labels.name or action.id,
            parameters=active,
            variants=variants,
            outputs=outputs,
            parameter_names={k: labels.parameters.get(k, k) for k in active},
            option_names={
                k: {o: labels.options.get(k, {}).get(o, o) for o in p.options}
                for k, p in active.items()
                if p.options
            },
            status="resolved" if len(variants) == 1 else "multiple_variants",
        )


def _children(parent: Traversable, *, directories: bool) -> list[Traversable]:
    entries = sorted(parent.iterdir(), key=lambda entry: entry.name)
    seen: set[str] = set()

    for entry in entries:
        folded = entry.name.casefold()

        if folded in seen:
            raise ValueError("Ambiguous resource path")

        seen.add(folded)

        if directories:
            if not entry.is_dir() or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", entry.name):
                raise ValueError("Expected catalog directory")

        elif not entry.is_file() or not entry.name.endswith(".json"):
            raise ValueError("Expected catalog JSON")

    return entries


def _load_resources(data: Traversable) -> Catalog:
    actions = []
    packs: dict[str, dict[str, Labels]] = {}
    adapter = TypeAdapter(dict[str, Labels])

    for namespace in _children(data.joinpath("actions"), directories=True):
        for path in _children(namespace, directories=False):
            action = ActionDefinition.model_validate(
                json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
            )

            if action.id.split(".") != [namespace.name, path.name.removesuffix(".json")]:
                raise ValueError("Action path disagrees with canonical ID")

            actions.append(action)

    for locale in _children(data.joinpath("locales"), directories=True):
        pack: dict[str, Labels] = {}
        packs[locale.name] = pack

        for path in _children(locale, directories=False):
            labels = adapter.validate_python(
                json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique), strict=True
            )

            if not labels or any(key.split(".")[0] + ".json" != path.name for key in labels):
                raise ValueError("Locale namespace disagrees with canonical ID")

            pack.update(labels)

    policy = data.joinpath("emission.json")
    emission = {}

    if policy.is_file():
        emission = TypeAdapter(dict[str, dict[str, Emission]]).validate_python(
            json.loads(policy.read_text(encoding="utf-8"), object_pairs_hook=_unique), strict=True
        )

    return Catalog(actions, packs, emission)


def load_catalog() -> Catalog:
    """Read reviewed definitions and locale packs from installed resources."""
    return _load_resources(files(__package__).joinpath("data"))
