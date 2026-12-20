"""Compose Designer observations and copy operations inside a single verified worker."""

from ..explore import (
    Errors,
    Expand,
    Goto,
    Job,
    Observation,
    Result,
    Search,
    Select,
    Usages,
    Variables,
)
from .panels import Refused, require
from .selection import Selection


class Workspace(Selection):
    """Own native state only for one compound operation."""

    def run_job(self, job: Job) -> Observation:
        """Keep uncertain outcomes private and never replay an uncertain dispatch."""
        try:
            self.window.restore()
            if not isinstance(job.request, Search):
                self.activate()
            self._root()
            result = self._execute(job)
            if isinstance(job.request, Search):
                self.search_root()

            else:
                self.front()

            revision = (
                self.fingerprint() if result.status == "selected" and result.selected else None
            )

            count = None

            if isinstance(job.request, Select) and job.request.mode == "all" and result.selected:
                # all_positions already compared the last margin with the live subflow total.
                count = self._logical_count(result.selected)

            return Observation(result=result, revision=revision, logical_count=count)

        except Refused as problem:
            return Observation(result=Result(status=str(problem)))

    def _inventory(self, job: Job) -> Result:
        r = job.source or job.request
        self.lookup = job.hit
        self.offset = job.offset

        if isinstance(r, Search | Usages):
            self.page = r.model_copy(update={"cursor": None}).model_dump_json()
            self.limit = r.limit

        if isinstance(r, Search):
            return self.search(r)

        if isinstance(r, Variables):
            return self.variables(r)

        if isinstance(r, Usages) and job.variable:
            return self.usages(job.variable)

        if isinstance(r, Errors):
            return self.diagnostics(r)

        raise Refused("INVALID_REQUEST")

    def _execute(self, job: Job) -> Result:
        r = job.request

        if isinstance(r, Search | Variables | Usages | Errors):
            return self._inventory(job)

        if isinstance(r, Goto):
            name = r.subflow
            n = r.position

            if job.hit:
                result = self._inventory(job)
                require(result.items.count(job.hit) == 1, "STALE_REFERENCE")
                name = job.hit.subflow
                n = job.hit.position

            if not name or not n:
                raise Refused("UNKNOWN_LOCATION")

            self.switch(name)
            return self.goto(n)

        if not isinstance(r, Select | Expand):
            raise Refused("INVALID_REQUEST")

        self.switch(r.subflow)

        if isinstance(r, Expand):
            return self.expand(r)

        if isinstance(r, Select):
            selected = self.choose(r)
            return Result(status="selected", subflow=self.name, selected=selected)

        raise Refused("INVALID_REQUEST")

    def _logical_count(self, selected: list[int]) -> int:
        expected = len(selected)

        for n in selected:
            block = self.selection_rows[n].action.block

            if block and block.expanded is False and block.end_position:
                expected += block.end_position - n - 1

        return expected
