"""Read bounded WPF grid projections without walking preceding rows."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from .. import debugging as api
from .panels import require
from .runtime import Runtime
from .workspace import Workspace


class Unavailable(Exception):
    """Report a public reason without including provider text."""

    def __init__(
        self,
        reason: Literal[
            "index", "column", "ambiguous", "property", "unsupported", "width", "budget"
        ],
    ) -> None:
        """Keep provider exceptions out of diagnostics."""
        self.reason = reason


@dataclass
class Grid:
    """Pin shape and validate each cell across materialization and value access."""

    ui: Workspace
    field: Any
    provider: Any
    height: int
    width: int
    check: Callable[[], None]
    editable: bool = False

    def stable(self) -> None:
        """Recheck shape, focus and sensitivity."""
        self.check()
        require(
            self.provider.CurrentRowCount == self.height
            and self.provider.CurrentColumnCount == self.width
        )

    def cell(self, row: int, col: int) -> Any:
        """Reacquire a virtualized cell after realization."""
        self.stable()
        cell = self.provider.GetItem(row, col)
        virtual = self.ui._pattern(cell, "VirtualizedItem")

        if virtual:
            virtual.Realize()
            self.stable()
            cell = self.provider.GetItem(row, col)

        self.validate(cell, row, col)
        return cell

    def validate(self, cell: Any, row: int, col: int) -> None:
        """Confirm position and grid identity."""
        ui = self.ui
        position = ui._pattern(cell, "GridItem")

        if isinstance(ui.uia, Runtime):
            request = ui.uia.properties(
                "ProcessId",
                "ClassName",
                "ControlType",
                "IsPassword",
                "IsVirtualizedItemPatternAvailable",
                "GridItemRow",
                "GridItemColumn",
            )
            snapshot = cell.BuildUpdatedCache(request)
            prop = snapshot.GetCachedPropertyValue
            require(
                snapshot.CachedProcessId == ui.pid
                and snapshot.CachedClassName == "DataGridCell"
                and snapshot.CachedControlType == ui.lib.UIA_CustomControlTypeId
                and not snapshot.CachedIsPassword
                and not prop(ui.lib.UIA_IsVirtualizedItemPatternAvailablePropertyId)
                and prop(ui.lib.UIA_GridItemRowPropertyId) == row
                and prop(ui.lib.UIA_GridItemColumnPropertyId) == col
            )

        else:
            require(
                cell.CurrentProcessId == ui.pid
                and cell.CurrentClassName == "DataGridCell"
                and cell.CurrentControlType == ui.lib.UIA_CustomControlTypeId
                and not ui._pattern(cell, "VirtualizedItem")
                and not cell.CurrentIsPassword
                and position.CurrentRow == row
                and position.CurrentColumn == col
            )

        require(ui.uia.CompareElements(position.CurrentContainingGrid, self.field))

    def read(self, row: int, col: int, *, key: bool = False) -> str:
        """Read one pinned cell between checks."""
        cell = self.cell(row, col)
        value = self.ui._pattern(cell, "Value")
        require(bool(value.CurrentIsReadOnly) == (key or not self.editable))
        self.stable()
        text: str = value.CurrentValue
        self.validate(cell, row, col)
        require(self.ui.uia.CompareElements(cell, self.provider.GetItem(row, col)))
        self.validate(cell, row, col)
        require(bool(value.CurrentIsReadOnly) == (key or not self.editable))
        self.stable()

        return text

    def headers(self, gutter: int, positions: list[int] | None = None) -> list[str]:
        """Limit metadata work even when the provider returns a wider array."""
        self.stable()
        headers = self.ui._pattern(self.field, "Table").GetCurrentColumnHeaders()
        require(headers.Length == self.width)

        if gutter:
            require(headers.GetElement(0).CurrentName.startswith("#"))

        names = []

        if positions is None:
            positions = list(range(min(self.width - gutter, api.MAX_HEADERS)))

        for position in positions:
            index = position + gutter
            header = headers.GetElement(index)
            name = header.CurrentName

            if not name:
                virtual = self.ui._pattern(header, "VirtualizedItem")

                if virtual:
                    virtual.Realize()
                    self.stable()
                    header = headers.GetElement(index)
                    name = header.CurrentName

                require(header.CurrentClassName == "DataGridColumnHeader")

            names.append(name)

        return names

    def table(self, job: api.Inspection, record: bool) -> api.Table:
        """Separate the index gutter from public field positions."""
        gutter = int(not record and not self.editable)
        count = self.width - gutter
        require(count >= 0 and (not record or self.height == 1))
        wanted = [job.column] if job.column is not None else job.columns
        positions = None

        if wanted and all(isinstance(k, int) for k in wanted):
            positions = [k for k in wanted if isinstance(k, int)]

            if any(i >= count for i in positions):
                raise Unavailable("column")

        elif not job.metadata and count > api.MAX_HEADERS:
            raise Unavailable("width")

        headers = self.headers(gutter, positions)
        kind: Literal["datatable", "datarow"] = "datarow" if record else "datatable"
        columns = [
            api.Column(index=positions[i] if positions is not None else i, name=k)
            for i, k in enumerate(headers)
        ]
        info = api.Table(
            type=kind,
            row_count=self.height,
            column_count=count,
            columns=columns,
            truncated=count > len(columns),
        )

        if job.metadata:
            result = info

        else:
            if (
                job.operation == "cell"
                and (job.row is None) != record
                or record
                and job.row is not None
            ):
                raise Unavailable("unsupported")

            selected = columns if positions is not None else select(job, columns, count)
            result = self.page(job, info, selected, gutter)

        require(headers == self.headers(gutter, positions))
        self.stable()

        return result

    def page(
        self, job: api.Inspection, info: api.Table, columns: list[api.Column], gutter: int
    ) -> api.Table:
        """Keep only complete rows that fit the byte budget."""
        start, stop = job.span(self.height)

        if start > stop or (start == stop and job.operation in ("row", "cell")):
            raise Unavailable("index")

        rows: list[list[str]] = []
        clipped: list[tuple[int, int]] = []

        def result() -> api.Table:
            end = start + len(rows)
            more = end < self.height and job.operation not in ("cell", "row")

            return api.Table(
                type=info.type,
                row_count=self.height,
                column_count=info.column_count,
                columns=columns,
                offset=start,
                rows=rows,
                clipped=clipped,
                truncated=bool(clipped or end < stop),
                has_more=more,
                next_offset=end if more else None,
            )

        for index in range(start, stop):
            if gutter:
                require(self.read(index, 0) == str(index))

            values = []
            mark = len(clipped)

            for column in columns:
                text = self.read(index, column.index + gutter)

                if len(text) > api.MAX_PREVIEW:
                    clipped.append((index, column.index))

                values.append(text[: api.MAX_PREVIEW])

            rows.append(values)

            # Reserve the actual selector and worst-case escaped context envelope.
            if (
                len(result().model_dump_json().encode())
                + len(job.model_dump_json().encode())
                + api.CONTEXT_BYTES
                > api.MAX_BYTES
            ):
                rows.pop()
                del clipped[mark:]

                if not rows:
                    raise Unavailable("budget")

                break

        return result()


def select(job: api.Inspection, columns: list[api.Column], count: int) -> list[api.Column]:
    """Resolve names exactly, preserving order and rejecting aliases."""
    wanted = [job.column] if job.column is not None else job.columns

    if not wanted:
        if not 0 < count <= api.MAX_COLUMNS:
            raise Unavailable("width")

        return columns

    selected = []

    for key in wanted:
        if isinstance(key, int):
            if key >= len(columns):
                raise Unavailable("column" if key >= count else "width")

            column = columns[key]

        else:
            if count > len(columns):
                raise Unavailable("width")

            matches = [c for c in columns if c.name == key]

            if not matches:
                raise Unavailable("column")

            if len(matches) > 1:
                raise Unavailable("ambiguous")

            column = matches[0]

        if column in selected:
            raise Unavailable("ambiguous")

        selected.append(column)

    return selected
