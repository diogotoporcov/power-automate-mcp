"""Read bounded ranges and validate continuation against the last confirmed viewport."""

from collections.abc import Callable
from dataclasses import dataclass
from time import monotonic, sleep
from typing import Final, Protocol

from ..canvas import (
    Action,
    CanvasOutcome,
    CanvasPage,
    CanvasRequest,
    Interval,
    ReadProblem,
    Restoration,
)
from ..designer import BLOCKS
from .uia import NO_SCROLL_PERCENT

_MAX_EXPANSIONS: Final[int] = 2
_MAX_ADVANCE: Final[int] = 15
_VERIFY_S: Final[float] = 3.0
_EXIT_S: Final[float] = 0.5
_SETTLE_S: Final[float] = 0.7
_POLL_S: Final[float] = 0.04


class Changed(Exception):
    """A canvas, navigation or interaction witness became incompatible."""


class _Stale(Exception):
    """Previously observed structural evidence is no longer current."""


class Inactive(Exception):
    """The requested plain tab is not uniquely active."""


@dataclass(frozen=True)
class Row:
    """One materialized margin with separate projection and visibility evidence."""

    action: Action
    ordinal: int | None
    visible: bool


@dataclass(frozen=True)
class Frame:
    """One scoped observation. Focus zero denotes the canvas, positive denotes a toggle."""

    rows: dict[int, Row]
    size: int | None
    total: int | None
    scroll: float
    foreground: bool
    focus: int | None
    unselected: bool
    tab: tuple[int, ...]
    canvas: tuple[int, ...]
    indexed: bool = True

    def visible(self) -> list[Row]:
        """Exclude incidental offscreen cache entries from viewport comparisons."""
        return [row for row in self.rows.values() if row.visible]

    def same_view(self, other: "Frame") -> bool:
        """Ignore focus and cache occupancy, but keep projection and confirmed endpoints."""
        return (
            self.tab == other.tab
            and self.canvas == other.canvas
            and self.scroll == other.scroll
            and self.size == other.size
            and self.indexed == other.indexed
            and self.visible() == other.visible()
            and self.total == other.total
        )


class Surface(Protocol):
    """Reacquire controls on every observation and check immediately before dispatch."""

    def observe(self) -> Frame:
        """Confirm the exact active tab, target and current visible evidence."""
        ...

    def activate(self) -> None:
        """Attempt guarded foreground recovery once."""
        ...

    def prepare_toggle(self, position: int) -> Callable[[], None]:
        """Bind a command to an observed opener."""
        ...

    def prepare_travel(self, ordinal: int | None) -> Callable[[], None]:
        """Materialize a nearby projected candidate or go to the terminal viewport."""
        ...

    def prepare_top(self) -> Callable[[], None]:
        """Seek earlier rows when the requested interval starts above the viewport."""
        ...

    def prepare_focus_canvas(self) -> Callable[[], None]:
        """Restore focus from the owned button."""
        ...


def _checked(frame: Frame) -> Frame:
    positions = list(frame.rows)

    if positions != sorted(positions) or any(
        i != r.action.position or frame.total is not None and i > frame.total
        for i, r in frame.rows.items()
    ):
        raise Changed

    return frame


def _candidate(frame: Frame, missing: list[int]) -> int | None:
    for n, row in frame.rows.items():
        block = row.action.block

        if not block or block.expanded is not False or not row.visible or not block.end_position:
            continue

        end = block.end_position
        close = frame.rows.get(end)

        if (
            close
            and close.visible
            and block.action_count == end - n - 1
            and row.ordinal
            and close.ordinal == row.ordinal + 1
            and close.action.name == BLOCKS.get(row.action.name or "")
            and not any(n < k < end for k in frame.rows)
            and any(n < i < end for i in missing)
        ):
            return n

    return None


def _advance(frame: Frame, distance: int) -> int:
    # Realize can place the target at the bottom. A larger step may skip unseen margins.
    return min(distance, _MAX_ADVANCE, max(1, len(frame.visible())))


class _Read:
    def __init__(self, surface: Surface, request: CanvasRequest) -> None:
        self.surface = surface
        self.deadline = request.deadline
        self.previous = request.previous
        self.requested = request.interval
        # Only fresh observations in this worker can establish the logical endpoint.
        self.total: int | None = None
        self.highest = 0
        self.encountered: dict[int, Action] = {}
        self.restoration: Restoration = "unnecessary"
        self.diagnostics: list[ReadProblem] = []
        self.touched = False
        self.boundary: Frame | None = None
        self.target: tuple[tuple[int, ...], tuple[int, ...]] | None = None

    def _budget(self) -> bool:
        if monotonic() + _VERIFY_S + _EXIT_S < self.deadline:
            return True

        if "BUDGET_EXHAUSTED" not in self.diagnostics:
            self.diagnostics.append("BUDGET_EXHAUSTED")

        return False

    def _observe(self) -> Frame:
        frame = _checked(self.surface.observe())
        key = frame.tab, frame.canvas

        if self.target is not None and self.target != key:
            raise Changed

        self.target = key
        return frame

    def _dispatch(self, call: Callable[[], None], ready: Callable[[Frame], bool]) -> Frame:
        # An exception can follow acceptance. Journal uncertainty before entering COM.
        self.touched = True
        self.restoration = "unknown"

        try:
            call()

        except (Changed, Inactive):
            raise

        except Exception:
            pass

        until = min(self.deadline - _EXIT_S, monotonic() + _SETTLE_S)

        while True:
            try:
                current = self._observe()

            except (Changed, Inactive):
                raise

            except Exception:
                current = None

            if current is not None:
                if not current.unselected or not current.foreground:
                    raise Changed

                if ready(current):
                    return current

            if monotonic() >= until:
                raise Changed

            sleep(_POLL_S)

    def _focus(self, frame: Frame, position: int) -> Frame:
        if frame.focus == 0:
            return frame

        if frame.focus != position:
            raise Changed

        restored = self._dispatch(self.surface.prepare_focus_canvas(), lambda f: f.focus == 0)

        if not restored.same_view(frame):
            raise Changed

        return restored

    def _expand(self, frame: Frame, n: int) -> Frame:
        original = frame.rows[n].action
        block = original.block
        assert block is not None

        def ready(current: Frame) -> bool:
            if current.focus not in (0, n):
                raise Changed

            if frame.scroll in (0, NO_SCROLL_PERCENT) and current.scroll not in (
                0,
                NO_SCROLL_PERCENT,
            ):
                raise Changed

            row = current.rows.get(n)

            if not row or not row.action.block or row.action.block.expanded is not True:
                return False

            if (
                row.ordinal != frame.rows[n].ordinal
                or row.action.name != original.name
                or row.action.block.action_count != block.action_count
            ):
                raise Changed

            return True

        return self._dispatch(self.surface.prepare_toggle(n), ready)

    def _travel(self, frame: Frame, ordinal: int | None, *, top: bool = False) -> Frame:
        def arrived(view: Frame) -> bool:
            if view.focus != 0 or view.size != frame.size or not view.indexed:
                raise Changed

            if top:
                return view.scroll == 0

            if ordinal is None:
                return view.total is not None or any(
                    row.ordinal == view.size for row in view.rows.values()
                )

            return any(r.ordinal == ordinal for r in view.rows.values())

        command = self.surface.prepare_top() if top else self.surface.prepare_travel(ordinal)
        moved = self._dispatch(command, arrived)
        again = self._observe()

        if (
            not moved.same_view(again)
            or not again.unselected
            or not again.foreground
            or again.focus != 0
        ):
            raise Changed

        return again

    def _ready(self, frame: Frame) -> Frame | None:
        if not frame.unselected or not frame.indexed:
            self.diagnostics.append("CONTROL_UNAVAILABLE")
            return None

        if not frame.foreground:
            try:
                self.surface.activate()

            except Exception:
                self.diagnostics.append("FOCUS_REQUIRED")
                return None

            active = self._observe()

            if not frame.same_view(active):
                raise Changed

            frame = active

        if not frame.foreground or not frame.unselected or frame.focus != 0:
            self.diagnostics.append("FOCUS_REQUIRED")
            return None

        return frame if self._budget() else None

    def _start(self, replay: bool) -> Frame:
        frame = self._observe()
        previous = self.previous

        # Validate the saved endpoint before moving, even when replay needs earlier rows.
        if (
            replay
            and previous
            and (
                previous.tab != list(frame.tab)
                or previous.canvas != list(frame.canvas)
                or previous.visible != [r.action for r in frame.visible()]
                or previous.visible_ordinals != [r.ordinal for r in frame.visible()]
                or previous.projected_size != frame.size
                or previous.scroll != frame.scroll
                or previous.indexed != frame.indexed
                or previous.terminal_visible != (frame.total is not None)
            )
        ):
            raise _Stale

        if self.boundary and not self.boundary.same_view(frame):
            if self.total is not None and max(frame.rows, default=0) > self.total:
                raise Changed

            raise _Stale

        return frame

    def page(self, interval: Interval, *, replay: bool = False) -> CanvasPage:
        initial = self._start(replay)
        expanded: list[int] = []
        # Reuse requested margins exposed while verifying the preceding page in this worker.
        found: dict[int, Action] = dict(self.encountered) if interval == self.requested else {}
        positions = range(interval.start, interval.end + 1)

        def collect(frame: Frame) -> None:
            self.highest = max(self.highest, max(frame.rows, default=0))

            if frame.total is not None:
                if self.total is not None and self.total != frame.total:
                    if self.previous and interval == self.requested:
                        raise _Stale

                    raise Changed

                self.total = frame.total

            if self.total is not None and self.highest > self.total:
                raise Changed

            for n, row in frame.rows.items():
                if n in positions:
                    destination = found

                elif self.requested.start <= n <= self.requested.end:
                    destination = self.encountered

                else:
                    continue

                action = row.action
                previous = destination.get(n)

                if previous is not None and previous.name != action.name:
                    raise Changed

                destination.setdefault(n, action)

        collect(initial)

        current = initial

        # The preceding call may have seen the endpoint before leaving that viewport.
        # Reconfirm it independently. Never import a stored total into this read.
        if replay and self.previous and self.previous.total is not None and self.total is None:
            ready = self._ready(current) if self._budget() else None
            if ready is None:
                raise _Stale

            current = self._travel(ready, None)
            if current.total != self.previous.total:
                raise _Stale

            collect(current)

        seeking_back = True
        while current.rows:
            missing = [
                n for n in positions if n not in found and (self.total is None or n <= self.total)
            ]

            if not missing:
                break

            first, last = min(current.rows), max(current.rows)
            opener = _candidate(current, missing)
            backward = seeking_back and missing[0] < first and current.scroll > 0
            top = False
            ordinal = None

            if backward:
                # Walk back only for missing earlier positions. Never rewind after a read.
                head = current.rows[first].ordinal
                top = (
                    head is None
                    or head <= len(current.visible()) + 1
                    or missing[0] <= len(current.visible())
                )
                ordinal = None if top or head is None else head - 1

            elif opener is not None:
                if replay or len(expanded) >= _MAX_EXPANSIONS or opener in expanded:
                    break

            else:
                seeking_back = False
                tail = current.rows[last].ordinal
                if (
                    current.scroll == NO_SCROLL_PERCENT
                    or missing[0] <= last
                    or not tail
                    or not current.size
                    or tail >= current.size
                ):
                    break

                if missing[0] <= current.size:
                    ordinal = min(current.size, tail + _advance(current, missing[-1] - last))

            if not self._budget():
                break

            ready = self._ready(current)
            if ready is None:
                break

            if opener is not None and not backward:
                opened = self._expand(ready, opener)
                expanded.append(opener)
                current = self._focus(opened, opener)

            else:
                current = self._travel(ready, ordinal, top=top)
                if not current.rows or (
                    min(current.rows) >= first if backward else max(current.rows) <= last
                ):
                    raise Changed

            collect(current)

        final = self._observe()

        if not final.same_view(current):
            raise Changed

        if self.touched:
            if not final.unselected or final.focus != 0 or not final.foreground:
                raise Changed

            self.restoration = "not_restored"

        collect(final)
        self.boundary = final

        return CanvasPage(
            interval=interval,
            items=[found[n] for n in sorted(found)],
            total=self.total,
            tab=list(final.tab),
            canvas=list(final.canvas),
            projected_size=final.size,
            visible=[r.action for r in final.visible()],
            visible_ordinals=[r.ordinal for r in final.visible()],
            scroll=final.scroll,
            indexed=final.indexed,
            terminal_visible=final.total is not None,
            expanded=expanded,
        )


def _matches(previous: CanvasPage, replay: CanvasPage) -> bool:
    # Public items describe first sight. Replay must see the expansions we confirmed.
    expected = []
    for item in previous.items:
        if item.position in previous.expanded and item.block:
            block = item.block.model_copy(update={"expanded": True, "end_position": None})
            item = item.model_copy(update={"block": block})

        expected.append(item)

    return (
        replay.items == expected
        and replay.total == previous.total
        and replay.projected_size == previous.projected_size
    )


def read(surface: Surface, request: CanvasRequest) -> CanvasOutcome:
    """Reobserve the preceding page, reject drift and never expose native exceptions."""
    operation = _Read(surface, request)
    page = None
    problems = operation.diagnostics

    try:
        previous = request.previous

        if previous and not _matches(previous, operation.page(previous.interval, replay=True)):
            problems.append("STALE_CURSOR")

        else:
            page = operation.page(request.interval)

    except _Stale:
        problems.append("STALE_CURSOR")

    except Inactive:
        problems.append("SELECT_SUBFLOW_FIRST")

    except Changed:
        problems.append("VIEW_CHANGED")

    except Exception:
        problems.append("CANVAS_UNAVAILABLE")

    if operation.restoration == "unknown":
        problems.append("RESTORATION_UNCONFIRMED")

    return CanvasOutcome(
        page=page, restoration=operation.restoration, diagnostics=list(dict.fromkeys(problems))
    )
