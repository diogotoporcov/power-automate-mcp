"""Load and query a small offline catalog without a transport dependency."""

import json
import re
from importlib.resources import files

from pydantic import TypeAdapter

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
        self, actions: list[ActionDefinition], locales: dict[str, dict[str, Labels]]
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


def load_catalog() -> Catalog:
    """Read packaged JSON, rejecting duplicate keys before model validation."""
    data = files(__package__).joinpath("data")

    actions = [
        ActionDefinition.model_validate(
            json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        )
        for path in data.joinpath("actions").iterdir()
        if path.name.endswith(".json")
    ]

    packs = {
        path.name.removesuffix(".json"): TypeAdapter(dict[str, Labels]).validate_python(
            json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique), strict=True
        )
        for path in data.iterdir()
        if path.name.endswith(".json")
    }

    return Catalog(actions, packs)
