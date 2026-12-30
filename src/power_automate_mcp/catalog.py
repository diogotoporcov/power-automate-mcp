"""Load and query the local catalog without a transport dependency."""

import re
from collections.abc import Iterator
from importlib.resources import files
from importlib.resources.abc import Traversable

from pydantic import TypeAdapter

from .emission import Emission
from .models import (
    ActionDefinition,
    AuthoringInputs,
    Describe,
    Description,
    Labels,
    Match,
    Search,
    SearchResult,
)
from .resources import ENGLISH_LOCALE, read_resource


class QueryError(ValueError):
    """Report a fixed, safe diagnostic for a rejected catalog request."""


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

        native_ids: set[str] = set()

        for action in actions:
            if action.id in self._actions:
                raise ValueError(f"Duplicate action {action.id}")

            if action.automation_id.casefold() in native_ids:
                raise ValueError("Duplicate AutomationId")

            native_ids.add(action.automation_id.casefold())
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

                if locale == ENGLISH_LOCALE:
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

    def inventory(self) -> tuple[int, int, int]:
        """Count definitions, native variants and validated Robin emission policies."""
        return (
            len(self._actions),
            sum(len(action.variants) for action in self._actions.values()),
            sum(map(len, self._emission.values())),
        )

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

            elif folded == key.partition(".")[0]:
                rank = 3

            elif tokens and tokens <= _tokens(" ".join([*technical, *terms])):
                rank = 4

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

        # Project each copied signature independently. A switch can be an emitted
        # argument even when changing it does not select another signature.
        for variant in variants.values():
            variant.parameter_order[:] = [
                key
                for key in variant.parameter_order
                if action.available(key, variant, inputs, partial=True)
            ]

        fields = [set(v.parameter_order).union(v.when) for v in variants.values()]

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
            references=action.references,
            name=labels.name or action.id,
            parameters=active,
            authoring={
                key: AuthoringInputs(
                    references=[k for k in policy.references if k in variants[key].parameter_order],
                    compositions=[k for k in policy.editors if k in variants[key].parameter_order],
                    access_only=[
                        k
                        for k in policy.references
                        if k in variants[key].parameter_order and policy.access_only(action, k)
                    ],
                    modifies=[k for k in policy.modifies if k in variants[key].parameter_order],
                )
                for key, policy in self._emission.get(action.id, {}).items()
                if key in variants
            },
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


def _entries(parent: Traversable) -> list[Traversable]:
    entries = sorted(parent.iterdir(), key=lambda entry: entry.name)

    if len({entry.name.casefold() for entry in entries}) != len(entries):
        raise ValueError("Ambiguous resource path")

    return entries


def _component(name: str) -> str:
    if (
        len(name) > 250
        or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*", name)
        or re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9]", name)
    ):
        raise ValueError("Unsafe catalog component")

    return name


def _stem(entry: Traversable) -> str:
    if not entry.is_file() or not entry.name.endswith(".json"):
        raise ValueError("Expected catalog JSON")

    return _component(entry.name.removesuffix(".json"))


def _label_stem(name: str) -> str:
    words = name.lower().replace("(s)", "s")
    return _component(re.sub("[^a-z0-9]+", "_", words).strip("_"))


def _read_action(path: Traversable) -> tuple[ActionDefinition, dict[str, Emission]]:
    # Only the package reader may split out executable policies. Public and imported
    # definitions still reject emission as an unknown field.
    record = read_resource(path)
    variants = record.get("variants") if isinstance(record, dict) else None
    policies: dict[str, Emission] = {}

    if isinstance(variants, dict):
        for key, variant in variants.items():
            if isinstance(variant, dict) and "emission" in variant:
                policies[key] = Emission.model_validate(variant.pop("emission"))

    return ActionDefinition.model_validate(record), policies


def _definitions(parent: Traversable, category: str) -> Iterator[tuple[str, str, Traversable]]:
    entries = _entries(parent)

    if not entries:
        raise ValueError("Empty catalog directory")

    for entry in entries:
        if entry.is_dir():
            child = _component(entry.name)
            yield from _definitions(entry, category or child)

        elif category:
            yield category, _stem(entry), entry

        else:
            raise ValueError("Expected catalog category")


def _action_packs(locale: Traversable) -> Iterator[Traversable]:
    for entry in _entries(locale):
        if entry.is_dir() and entry.name == "actions":
            yield from _entries(entry)

        elif not entry.is_file() or entry.name not in {"console.json", "designer.json"}:
            raise ValueError("Unexpected locale resource")


def _load_resources(data: Traversable) -> Catalog:
    actions = []
    locations: dict[str, tuple[str, str]] = {}
    emission: dict[str, dict[str, Emission]] = {}

    for category, stem, path in _definitions(data.joinpath("actions"), ""):
        action, policies = _read_action(path)

        if action.id in locations:
            raise ValueError(f"Duplicate action {action.id}")

        locations[action.id] = category, stem
        actions.append(action)
        emission[action.id] = policies

    packs: dict[str, dict[str, Labels]] = {}
    adapter = TypeAdapter(dict[str, Labels])

    for locale in _entries(data.joinpath("locales")):
        if not locale.is_dir() or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", locale.name):
            raise ValueError("Expected locale directory")

        pack: dict[str, Labels] = {}
        packs[locale.name] = pack

        for path in _action_packs(locale):
            category = _stem(path)
            labels = adapter.validate_python(read_resource(path), strict=True)

            if not labels or pack.keys() & labels.keys():
                raise ValueError("Empty or duplicate locale entries")

            for key, label in labels.items():
                if key not in locations or locations[key][0] != category:
                    raise ValueError("Locale category disagrees with action location")

                if locale.name == ENGLISH_LOCALE and (
                    not label.name or locations[key][1] != _label_stem(label.name)
                ):
                    raise ValueError("Action path disagrees with English name")

            pack.update(labels)

    if locations.keys() != packs.get(ENGLISH_LOCALE, {}).keys():
        raise ValueError("Missing English action labels")

    return Catalog(actions, packs, emission)


def load_catalog() -> Catalog:
    """Read reviewed definitions and locale packs from installed resources."""
    return _load_resources(files(__package__).joinpath("data"))
