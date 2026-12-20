"""Compose Designer observations and copy operations inside a single verified worker."""

from ..explore import (
    Errors,
    Job,
    Observation,
    Result,
    Search,
    Usages,
    Variables,
)
from .panels import Panels, Refused


class Workspace(Panels):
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

            return Observation(result=result)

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

        raise Refused("INVALID_REQUEST")
