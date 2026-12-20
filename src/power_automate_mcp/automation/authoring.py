"""Plan and verify one draft operation inside the existing Designer worker."""

from collections.abc import Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Final

from .. import editing as ed
from ..designer import Control
from ..explore import Edited, Errors, Expand, Hit, Job, Observation, Select
from ..robin import OpenBlock, actions, balanced, boundary
from .clipboard import Clipboard
from .functions import Functions
from .panels import Refused, dispatch, require, wait
from .properties import inspect_or_update
from .reading import Row
from .selection import exact

_BLOCK_WINDOW: Final = 8
_DISPATCH_BUDGET_S: Final = 34.0
_COMPOUND_RESERVE_S: Final = 10.0


def compare(
    before: list[Hit], after: list[Hit], start: int, removed: int, inserted: int, move: int = 0
) -> tuple[list[Hit], list[Hit]]:
    """Match repeated diagnostic rows after remapping original logical margins."""
    added = after.copy()
    resolved = []

    for hit in before:
        n = hit.position

        if n and move:
            if start <= n < start + removed:
                n += move

            elif n == (start - 1 if move < 0 else start + removed):
                n -= move * removed

        elif n and n >= start + removed:
            n += inserted - removed

        elif n and n >= start:
            resolved.append(hit)
            continue

        match = next(
            (
                other
                for other in added
                if (other.position, other.severity, other.label) == (n, hit.severity, hit.label)
            ),
            None,
        )

        if match:
            added.remove(match)

        else:
            resolved.append(hit)

    return added, resolved


def issues(rows: list[Hit] | None) -> list[ed.Issue] | None:
    """Exclude descriptions and native row identities from mutation results."""
    if rows is None:
        return None

    return [ed.Issue(position=x.position, severity=x.severity) for x in rows if x.severity]


@dataclass(frozen=True)
class BlockScope:
    """Bind one opener to the exact Robin and identities through its first closer."""

    first: int
    rows: tuple[str, ...]
    identities: tuple[tuple[int, ...], ...]

    @property
    def last(self) -> int:
        """Return the authorized logical endpoint."""
        return self.first + len(self.rows) - 1

    def verify(
        self, rows: list[str], identities: dict[int, tuple[int, ...]], *, shift: int = 0
    ) -> None:
        """Reject a balanced prefix followed by unrelated actions."""
        try:
            length = balanced(rows, first_block=True)

        except ValueError:
            raise Refused("SOURCE_CHANGED") from None

        require(
            length == len(rows)
            and tuple(rows) == self.rows
            and tuple(identities.get(n + shift) for n in range(self.first, self.last + 1))
            == self.identities,
            "SOURCE_CHANGED",
        )


class Editor:
    """Retain observations only through one serialized worker request."""

    def __init__(self, surface: Functions, job: Job, request: ed.Request) -> None:
        """Start with no dispatch or clipboard attribution."""
        self.ui = surface
        self.job = job
        self.request = request
        self.clip = Clipboard(surface.pid)
        self.started = perf_counter()
        self.deadline = self.started + _DISPATCH_BUDGET_S
        self.first_dispatch: float | None = None
        self.command_s = 0.0
        self.cleanup_s = 0.0
        self.initial: int | None = None
        self.current: int | None = None
        self.sent = False
        self.inserted = False
        self.start = 0
        self.count = 0
        self.removed = 0
        self.move = 0
        self.before: list[Hit] | None = None
        self.after: list[Hit] | None = None
        self.copy: ed.Receipt | None = None
        self.reference: tuple[object, ...] | None = None
        self.revision = ""
        self.details: ed.Details | None = None
        self.modified: list[int] | None = None
        self.satisfied: list[int] | None = None
        self.incompatible: list[int] | None = None
        self.inconclusive: list[int] | None = None
        self.scope: BlockScope | None = None

    def identity(self, row: Row, identifier: tuple[int, ...]) -> tuple[object, ...]:
        """Exclude projected ordinals and expansion from the original authorization."""
        block = row.action.block

        return (
            self.ui.key,
            identifier,
            row.action.name,
            bool(block),
            block.action_count if block else None,
        )

    def occurrence(self, position: int) -> tuple[object, ...]:
        """Resolve the current element even during a deliberate neighbor selection."""
        ui = self.ui

        try:
            node = ui.node(position)
            row = ui._row(node)
            require(row and row.action.position == position, "STALE_REFERENCE")
            assert row

            return self.identity(row, tuple(node.GetRuntimeId()))

        except Exception:
            raise Refused("STALE_REFERENCE") from None

    def check_reference(self) -> None:
        """Only a confirmed insertion permits displacement of the original source."""
        if self.job.selection and len(self.job.selection) > 1:
            require(
                self.ui.selected() == self.job.selection
                and self.ui.fingerprint() == self.job.revision,
                "STALE_REFERENCE",
            )
            return

        if self.reference is None:
            return

        assert self.job.selection
        position = self.job.selection[0] + (self.count if self.inserted else 0)
        require(self.occurrence(position) == self.reference, "STALE_REFERENCE")

    def dispatch(self, action: Callable[[], object], revision: str, *, effect: bool = True) -> None:
        """Cross the attribution boundary only with a fully prepared provider call."""
        ui = self.ui

        require(callable(action), "COMMAND_UNAVAILABLE")
        self.clip.unchanged()
        require(ui.fingerprint() == revision, "SELECTION_CHANGED")
        require(self.clip.generation() == self.clip.before, "CLIPBOARD_CHANGED")
        require(ui.gui.GetForegroundWindow() == ui.hwnd, "FOCUS_CHANGED")

        if not effect:
            dispatch(action)
            return

        start = self.begin_effect()
        dispatch(action)
        self.command_s += perf_counter() - start

    def begin_effect(self) -> float:
        """Record only a prepared native effect, including clipboard publication."""
        start = perf_counter()
        require(start < self.deadline, "BUDGET_EXHAUSTED")

        if not isinstance(self.request, ed.Copy):
            self.current = None

        self.revision = ""
        self.first_dispatch = self.first_dispatch or start
        self.sent = True

        return start

    def timing(self) -> ed.Timing:
        """Account for the complete operation through the last native observation."""
        finish = perf_counter()
        first = self.first_dispatch or finish
        preparation = first - self.started
        confirmation = finish - first - self.command_s

        if self.sent:
            confirmation -= self.cleanup_s

        else:
            preparation -= self.cleanup_s

        return ed.Timing(
            prepare=round(preparation * 1000),
            dispatch=round(self.command_s * 1000),
            confirm=round(confirmation * 1000),
            cleanup=round(self.cleanup_s * 1000),
        )

    def diagnostics(self) -> list[Hit] | None:
        """Only compare complete, scoped observations."""
        ui = self.ui

        try:
            root = ui.front()

            if ui.idle(root) == Control.FLOW_STATUS_READY:
                bar = ui.one(Control.STATUS_BAR, root)

                if not any(
                    not button.CurrentIsOffscreen for button in ui.by_id(Control.SHOW_ERRORS, bar)
                ):
                    return []

            result = ui.diagnostics(
                Errors(session_id=self.request.session_id, subflow=self.request.subflow)
            )

            if result.complete:
                return [x for x in result.items if isinstance(x, Hit)]

        except Exception:
            return None

        return None

    def run(self) -> Observation:
        """Reconcile provider errors without repeating a possibly accepted mutation."""
        ui = self.ui
        r = self.request
        explicit = isinstance(r, ed.Copy)
        diagnostics = not isinstance(r, ed.Copy | ed.Inspection)
        reason = None
        added = resolved = None

        try:
            ui.window.restore()
            ui.activate()
            ui._root()
            ui.switch(r.subflow)
            self.initial = self.current = ui.total()
            position = r.position

            if r.ref:
                selection = self.job.selection
                assert selection
                require(
                    ui.selected() == selection and ui.fingerprint() == self.job.revision,
                    "STALE_REFERENCE",
                )
                self.revision = self.job.revision or ""
                position = selection[0]

                if len(selection) == 1:
                    self.reference = self.identity(
                        ui.selection_rows[position], ui.selection_ids[position]
                    )

            if diagnostics:
                self.before = self.diagnostics()
                self.check_reference()

            with self.clip.transaction(explicit=explicit and r.target != "block"):
                status = self.edit(position, self.initial)
                cleanup = perf_counter()

            self.cleanup_s = perf_counter() - cleanup

            if isinstance(r, ed.Copy | ed.Paste):
                try:
                    self.receipt()

                except Exception:
                    self.copy = None
                    self.clip.outcome = "external"

                    if explicit:
                        raise Refused("CLIPBOARD_CHANGED") from None

            if diagnostics:
                self.after = self.diagnostics()

                if self.before is not None and self.after is not None:
                    inserted = 0 if isinstance(r, ed.Delete | ed.Move) else self.count
                    added, resolved = compare(
                        self.before,
                        self.after,
                        self.start - self.move,
                        self.count if self.move else self.removed,
                        inserted,
                        self.move,
                    )

        except Exception as error:
            self.copy = None
            reason = str(error) if isinstance(error, Refused) else "AUTOMATION_FAILED"
            status = (
                "partial"
                if (self.modified and self.inconclusive)
                or (self.inserted and isinstance(r, ed.Replace))
                else "EFFECT_UNKNOWN"
                if self.sent
                else reason
            )

        finally:
            ui.dismiss()

        confirmed = status.islower()
        report = ed.Report(
            timing_ms=self.timing(),
            status=status,
            subflow=r.subflow,
            dispatched=self.sent,
            changed=self.sent and not explicit if confirmed else None if self.sent else False,
            previous_total=self.initial,
            current_total=self.current,
            start=self.start if confirmed else None,
            count=self.count if confirmed else None,
            removed=self.removed if confirmed and status != "partial" else None,
            reason=reason,
            clipboard=getattr(self.clip, "outcome", "unused"),
            before=issues(self.before),
            after=issues(self.after),
            added=issues(added),
            resolved=issues(resolved),
        )

        if isinstance(r, ed.Inspection):
            report = ed.PropertyReport(
                **report.model_dump(),
                properties=self.details if confirmed else None,
                incompatible=self.incompatible,
                inconclusive=self.inconclusive,
                modified=self.modified,
                satisfied=self.satisfied,
            )

        return Observation(
            result=Edited(status=status, report=report),
            command_digest=self.job.digest(),
            action_copy=self.copy,
        )

    def receipt(self) -> None:
        """Bind the receipt after Windows releases the temporary owner window."""
        mark = self.clip.generation()
        expected = self.copy or self.job.action_copy
        assert expected
        self.copy = None
        self.clip.handle = 0

        if isinstance(self.request, ed.Copy):
            require(self.clip.outcome == "published", "CLIPBOARD_CHANGED")

        if self.clip.outcome in ("published", "restored"):
            require(
                mark[0] == self.clip.before[0] and mark[1] in (0, self.clip.before[1]),
                "CLIPBOARD_CHANGED",
            )
            self.clip.before = mark
            observed = ed.Receipt.observe(mark, self.clip.text(), expected.count)
            require(observed.digest == expected.digest, "CLIPBOARD_CHANGED")
            self.copy = observed

    def check_transition(self) -> None:
        """Refuse interference before deliberately replacing a verified selection."""
        if self.revision:
            require(self.ui.fingerprint() == self.revision, "SELECTION_CHANGED")

    def choose(
        self, first: int, last: int, total: int, positions: list[int] | None = None
    ) -> list[int]:
        """Expand only folded boundaries intersecting the requested selection."""
        ui = self.ui
        r = self.request
        self.check_transition()
        ui.verify_canvas()
        node = ui._reveal(last)
        row = ui._row(node)
        flat = (
            ui._property(node, "SizeOfSet") == total
            and row
            and row.ordinal == last
            and row.action.position == last
        )

        if row and row.action.block and row.action.block.expanded is False:
            flat = False
            ui.expand(
                Expand(session_id=r.session_id, subflow=r.subflow, position=last, expanded=True)
            )

        if first == 1 and not positions and last > _BLOCK_WINDOW and last == total and flat:
            request = Select(session_id=r.session_id, subflow=r.subflow, mode="all")

        elif positions:
            request = Select(
                session_id=r.session_id, subflow=r.subflow, mode="positions", positions=positions
            )

        else:
            request = Select(
                session_id=r.session_id, subflow=r.subflow, mode="range", start=first, end=last
            )

        selected = ui.choose(request, projected=total if flat else None)
        exact(selected, positions or list(range(first, last + 1)))

        return selected

    def guard(
        self,
        total: int,
        wanted: list[int],
        revision: str,
        *,
        menu: bool = False,
        tail: bool = False,
        auxiliary: bool = False,
    ) -> None:
        """Check current binding, margin membership, focus and clipboard before dispatch."""
        ui = self.ui

        if auxiliary:
            ui.verify_canvas()

        elif not menu:
            ui._locate()

        require(ui.total() == total, "COUNT_CHANGED")
        ui._selected()

        if tail:
            ui.check_tail(total)

        else:
            exact(ui.selected(), wanted)

        require(ui.fingerprint() == revision, "SELECTION_CHANGED")

        if not menu:
            if wanted:
                ui._focus_selection()

            else:
                require(ui.canvas.CurrentHasKeyboardFocus, "FOCUS_CHANGED")

    def read(
        self,
        first: int,
        last: int,
        total: int,
        positions: list[int] | None = None,
        *,
        explicit: bool = False,
    ) -> list[str]:
        """Verify exact membership before and after native Copy, including hidden scope."""
        if first > last:
            return []

        ui = self.ui
        tail = (
            self.sent
            and isinstance(self.request, ed.Insert | ed.Duplicate | ed.Paste)
            and last == total
            and last > first
            and ui.select_tail(first, total)
        )
        selected = (
            list(range(first, last + 1)) if tail else self.choose(first, last, total, positions)
        )
        revision = ui.fingerprint()

        press = ui.prepare_key(ord("C"))

        def copy() -> None:
            if explicit:
                ui.verify_environment()
                self.check_reference()

            self.guard(total, selected, revision, tail=tail, auxiliary=not explicit)
            self.dispatch(press, revision, effect=explicit and self.scope is None)

        text = self.clip.capture(lambda: ui.modified(ui.window.con.VK_CONTROL, copy))
        self.guard(total, selected, revision, tail=tail, auxiliary=True)
        self.clip.unchanged()
        self.revision = revision
        rows = self.parse(text)
        require(len(rows) == len(selected), "COPY_UNCONFIRMED")

        if explicit:
            if self.scope:
                self.scope.verify(rows, ui.selection_ids)

            self.check(rows)

            if positions:
                require(not any(boundary(row) for row in rows), "INCOMPLETE_STRUCTURE")

            if self.scope:
                ui.verify_environment()
                self.check_reference()
                self.guard(total, selected, revision, tail=tail)
                self.check_transition()

                def publish() -> float:
                    require(ui.gui.GetForegroundWindow() == ui.hwnd, "FOCUS_CHANGED")

                    return self.begin_effect()

                self.clip.put(text, before_write=publish)
                assert self.first_dispatch is not None
                self.command_s += perf_counter() - self.first_dispatch

            else:
                self.clip.put(text)

            self.clip.published = True
            self.copy = ed.Receipt.observe(self.clip.before, text, len(rows))

        return rows

    @staticmethod
    def parse(text: str) -> list[str]:
        """Reject uncertain lexical boundaries without reflecting source."""
        try:
            return actions(text)

        except ValueError:
            raise Refused("INVALID_ROBIN") from None

    @staticmethod
    def check(rows: list[str]) -> None:
        """Reject a partial or unsupported control structure."""
        try:
            balanced(rows)

        except ValueError:
            raise Refused("INCOMPLETE_STRUCTURE") from None

    def block(self, first: int, total: int) -> int:
        """Widen a bounded source read only until the opener's own matching closer."""
        rows: list[str] = []
        identities: list[tuple[int, ...]] = []

        while first + len(rows) <= total:
            n = first + len(rows)
            end = min(total, n + _BLOCK_WINDOW - 1)
            rows.extend(self.read(n, end, total))
            identities.extend(self.ui.selection_ids[i] for i in range(n, end + 1))

            try:
                length = balanced(rows, first_block=True)
                self.scope = BlockScope(first, tuple(rows[:length]), tuple(identities[:length]))

                return self.scope.last

            except OpenBlock:
                continue

            except ValueError:
                break

        raise Refused("UNRESOLVED_BLOCK")

    def edit(self, position: int | None, total: int) -> str:
        """Resolve source and destination in the same preimage."""
        r = self.request
        first = last = position or 0
        rows: list[str] = []

        if isinstance(r, ed.Insert | ed.Replace):
            rows = self.parse(r.robin)
            self.check(rows)

        elif isinstance(r, ed.Paste):
            expected = self.job.action_copy
            assert expected
            text = self.clip.text()
            require(
                ed.Receipt.observe(self.clip.before, text, expected.count) == expected,
                "CLIPBOARD_CHANGED",
            )
            rows = self.parse(text)
            self.check(rows)
            require(len(rows) == expected.count, "COPY_UNCONFIRMED")

        if position:
            require(position <= total, "POSITION_UNAVAILABLE")

            if r.target == "block":
                last = self.block(position, total)

        if isinstance(r, ed.Inspection):
            if isinstance(r, ed.State):
                positions = r.positions or self.job.selection

                if positions and r.target == "line":
                    first, last = min(positions), max(positions)

                elif r.start and r.end:
                    first, last = r.start, r.end

            require(1 <= first <= last <= total, "POSITION_UNAVAILABLE")
            self.start = first

            return inspect_or_update(self, r, first, last, total)

        if isinstance(r, ed.Range):
            if r.start and r.end:
                first, last = r.start, r.end

            elif isinstance(r, ed.Copy) and r.all:
                first, last = 1, total

            elif isinstance(r, ed.Copy) and r.positions:
                first, last = min(r.positions), max(r.positions)

            require(1 <= first <= last <= total, "POSITION_UNAVAILABLE")
            self.start = first

            if isinstance(r, ed.Copy):
                rows = self.read(first, last, total, r.positions, explicit=True)
                self.check(rows)
                self.count = len(rows)

                return "copied"

            if isinstance(r, ed.Delete | ed.Move | ed.Replace):
                return self.change(r, first, last, total, rows)

            if not self.scope:
                rows = self.read(first, last, total)
                self.check(rows)

            if r.destination:
                first = last = r.destination

        self.start = {"start": 1, "end": total + 1, "before": first, "after": last + 1}[r.placement]
        require(1 <= self.start <= total + 1 and last <= total, "POSITION_UNAVAILABLE")
        left = max(1, self.start - 1)
        right = min(total, self.start)

        if self.scope:
            scope = self.scope

            if right >= scope.first and left <= scope.last:
                # One recopy proves the block and both destination neighbors.
                begin = min(left, scope.first)
                observed = self.read(begin, max(right, scope.last), total)
                source = observed[scope.first - begin : scope.last - begin + 1]
                nearby = observed[left - begin : right - begin + 1]

            else:
                nearby = self.read(left, right, total)
                source = self.read(scope.first, scope.last, total)

            scope.verify(source, self.ui.selection_ids)

            if isinstance(r, ed.Duplicate):
                rows = source

        else:
            nearby = self.read(left, right, total)

        self.paste(rows, total, left, nearby)

        return (
            "duplicated"
            if isinstance(r, ed.Duplicate)
            else "pasted"
            if isinstance(r, ed.Paste)
            else "inserted"
        )

    def observe(self, expected: int) -> None:
        """Wait for an independently observed delta without repeating the command."""

        def matches() -> bool:
            self.ui._locate()
            self.current = self.ui.total()

            return self.current == expected

        wait(matches, "COUNT_UNCONFIRMED")

    def paste(self, rows: list[str], total: int, left: int, nearby: list[str]) -> None:
        """Use one successor or clear and focus the list at the endpoint."""
        ui = self.ui
        r = self.request
        offset = self.start - left
        expected = nearby[:offset] + rows + nearby[offset:]
        self.count = len(rows)
        self.check_transition()

        if self.start <= total:
            ui._anchor(self.start)
            wanted = [self.start]

        else:
            ui.choose(
                Select(session_id=r.session_id, subflow=r.subflow, mode="clear"), projected=total
            )
            ui.canvas.SetFocus()
            wanted = []

        exact(ui.selected(), wanted)
        revision = ui.fingerprint()
        self.clip.put(r.robin if isinstance(r, ed.Insert | ed.Replace) else "\r\n".join(rows))

        press = ui.prepare_key(ord("V"))

        def send() -> None:
            ui.verify_environment()
            self.check_reference()
            self.guard(total, wanted, revision)
            self.dispatch(press, revision)

        ui.modified(ui.window.con.VK_CONTROL, send, canvas=not wanted)
        self.observe(total + self.count)
        require(
            self.read(left, left + len(expected) - 1, total + self.count) == expected,
            "CONTENT_UNCONFIRMED",
        )
        self.inserted = True

    def change(
        self,
        r: ed.Delete | ed.Move | ed.Replace,
        first: int,
        last: int,
        total: int,
        rows: list[str],
    ) -> str:
        """Verify both neighbors and the displaced source before a destructive step."""
        left = max(1, first - 1)
        right = min(total, last + 1)
        prior = self.read(left, right, total)
        prefix = prior[: first - left]
        source = prior[first - left : last - left + 1]
        suffix = prior[last - left + 1 :]

        if self.scope:
            self.scope.verify(source, self.ui.selection_ids)

        self.check(source)
        self.count = len(source)
        final = prefix + suffix

        if isinstance(r, ed.Replace):
            require(perf_counter() + _COMPOUND_RESERVE_S < self.deadline, "BUDGET_EXHAUSTED")
            self.paste(rows, total, left, prior)
            total += len(rows)
            first += len(rows)
            last += len(rows)
            final = prefix + rows + suffix

        elif isinstance(r, ed.Move):
            up = r.direction == "up"
            self.check(prefix if up else suffix)
            self.move = -1 if up else 1
            self.start += self.move
            final = source + prefix + suffix if up else prefix + suffix + source
            require(final != prior, "AMBIGUOUS_TARGET")

        if prefix or suffix or isinstance(r, ed.Replace):
            selection = self.read(first, last, total)
            require(selection == source, "SOURCE_CHANGED")

            if self.scope:
                self.scope.verify(
                    selection, self.ui.selection_ids, shift=len(rows) if self.inserted else 0
                )

        self.command(first, last, total)
        self.observe(total if self.move else total - len(source))
        require(
            self.read(left, left + len(final) - 1, self.current or 0) == final,
            "CONTENT_UNCONFIRMED",
        )

        if self.move:
            return "moved"

        self.removed = len(source)
        return "replaced" if isinstance(r, ed.Replace) else "deleted"

    def command(self, first: int, last: int, total: int) -> None:
        """Issue one targeted Delete or native adjacent Move."""
        ui = self.ui
        wanted = list(range(first, last + 1))
        revision = self.revision
        ui.unmodified()

        if self.move:
            self.guard(total, wanted, revision)
            self.clip.unchanged()
            ui.key_message(ui.window.con.VK_APPS)
            menu = ui.context_popup()
            key = Control.MOVE_ACTIONS_UP if self.move < 0 else Control.MOVE_ACTIONS_DOWN
            item = ui.one(key, menu)
            action = ui.invoke(item)
            ui.verify_environment()
            self.check_reference()
            self.guard(total, wanted, revision, menu=True)
            require(item.CurrentIsEnabled, "COMMAND_DISABLED")

        else:
            action = ui.prepare_key(ui.window.con.VK_DELETE)
            ui.verify_environment()
            self.check_reference()
            self.guard(total, wanted, revision)

        self.dispatch(action, revision)
