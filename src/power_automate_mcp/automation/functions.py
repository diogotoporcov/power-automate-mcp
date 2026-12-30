"""Operate on the Designer dropdown, owned subflow forms and visual tabs."""

from collections.abc import Callable
from contextlib import suppress
from functools import partial
from typing import Any, Final

from .. import management as m
from ..designer import WORKSPACE as LABEL
from ..designer import Control as C
from ..designer import SubflowControl as S
from ..designer import subflow_count
from ..explore import Job, Managed, Result
from .clipboard import Clipboard
from .navigation import NativeSurface, tab_name, tabs
from .panels import Refused, dispatch, require, wait
from .trees import Trees

_MOVES: Final[dict[m.Direction, C]] = {"up": C.UP, "down": C.DOWN, "top": C.TOP, "bottom": C.BOTTOM}
_SORT: Final[dict[str, C]] = {
    "original_order": C.ORIGINAL,
    "name": C.NAME,
    "ascending": C.ASC,
    "descending": C.DESC,
}


def moved(names: list[str], name: str, direction: m.Direction) -> list[str]:
    """Move within the manual list, preserving Main and every other relative order."""
    require(names and names[0] == LABEL["main"] and name != names[0], "MAIN_PROTECTED")
    index = names.index(name)
    position = {
        "up": max(1, index - 1),
        "down": min(len(names) - 1, index + 1),
        "top": 1,
        "bottom": len(names) - 1,
    }[direction]
    result = names.copy()
    result.insert(position, result.pop(index))

    return result


class Functions(Trees):
    """Reconcile every authoring command against independent native observations."""

    dropdown: NativeSurface | None = None
    modal_document: Callable[[], Any] | None = None

    def _strip(self) -> tuple[list[str], list[Any], str | None]:
        strip, nodes, records = tabs(self.uia, self.lib, self.front())
        require(strip, "CONTROL_UNAVAILABLE")
        names = []
        active = None

        for node, record in zip(nodes, records, strict=True):
            name = tab_name(self.uia, self.lib, node, self.pid)

            if not name or name in names or record.selected is None:
                raise Refused("RESULTS_UNCONFIRMED")

            names.append(name)

            if record.selected:
                require(active is None)
                active = name

        require(not names or active)

        return names, nodes, active

    def _close_tabs(self, r: m.Close) -> Managed:
        names, nodes, active = self._strip()
        require(r.subflow in names, "TARGET_NOT_FOUND")
        expected = m.remaining(names, r.subflow, r.scope)

        if expected == names:
            return Managed(status="confirmed", changed=False, tabs=names, subflow=active)

        if r.scope == "left":
            # The English menu offers only the right-hand command. Close each earlier
            # tab through its own button, never a keyboard shortcut on the active tab.
            prefix = names[: names.index(r.subflow)]

            for index, target in enumerate(prefix):
                require(self._strip()[0] == names[index:], "VIEW_CHANGED")
                self._close_tabs(m.Close(session_id=r.session_id, subflow=target))

            final, _, active = self._strip()
            require(final == expected, "EFFECT_UNKNOWN")

            return Managed(
                status="confirmed", changed=True, dispatched=True, tabs=final, subflow=active
            )

        node = nodes[names.index(r.subflow)]

        if r.scope == "current":
            buttons = self.find(node, "AutomationId", C.CLOSE_TAB.value, direct=True)

            if not buttons:
                self.switch(r.subflow)
                current, live, _ = self._strip()
                require(current == names)
                node = live[names.index(r.subflow)]
                node.SetFocus()
                buttons = wait(
                    lambda: self.find(node, "AutomationId", C.CLOSE_TAB.value, direct=True),
                    "COMMAND_UNAVAILABLE",
                )

            require(len(buttons) == 1 and buttons[0].CurrentClassName == "Button")
            command = self.invoke(buttons[0])

        else:
            self._observe_language()
            menu = self.context(node)
            commands = [
                x
                for x in self.find(menu, "ClassName", "MenuItem", direct=True)
                if x.CurrentName == self._localized(r.scope)
            ]
            require(len(commands) == 1, "COMMAND_UNAVAILABLE")
            command = self.invoke(commands[0])

        current, live, _ = self._strip()
        require(current == names and self.uia.CompareElements(node, live[names.index(r.subflow)]))
        self.send(command)
        wait(lambda: self._strip()[0] == expected, "EFFECT_UNKNOWN")
        after, _, active = self._strip()
        require(after == expected)

        return Managed(
            status="confirmed", changed=True, dispatched=True, tabs=after, subflow=active
        )

    def dismiss(self) -> None:
        """Close only the menu and dropdown opened by this request."""
        super().dismiss()

        if self.dropdown:
            self.dropdown.restore()
            self.dropdown = None

    def _list(self, target: str | None = None) -> tuple[list[str], Any]:
        self.front()
        surface = NativeSurface(self.uia, self.lib, self.root, self.hwnd, self.pid)
        self.dropdown = surface
        button = self.one(S.DROPDOWN_BUTTON, self.one(S.TAB_CONTROL))
        counter = subflow_count(button.CurrentName or "")

        if not counter:
            raise Refused("COUNT_UNKNOWN")

        count = int(counter[1])
        pattern = self._pattern(button, "ExpandCollapse")
        require(pattern.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Collapsed)
        surface.opened = True
        dispatch(pattern.Expand)
        box = surface._wait_popup(True)
        require(box, "CONTROL_UNAVAILABLE")
        surface.popup_id = list(box.GetRuntimeId())
        rows = surface._inventory(box, count)
        names = [x.name for x, _ in rows]
        require(
            len(names) == count and button.CurrentName == counter[0],
            "RESULTS_UNCONFIRMED",
        )
        require(len(set(names)) == count, "AMBIGUOUS_TARGET")

        if not target:
            self.dismiss()

            return names, None

        require(target in names, "TARGET_NOT_FOUND")
        visible = surface._inventory(box, count, target)
        items = [node for row, node in visible if row.name == target]
        require(len(items) == 1, "TARGET_NOT_FOUND")

        return names, items[0]

    def _command(
        self,
        name: str,
        key: C,
        before: list[str] | None = None,
    ) -> Callable[[], object]:
        names, node = self._list(name)
        require(before is None or names == before)
        selection = self._pattern(node, "SelectionItem")

        if not selection.CurrentIsSelected:
            dispatch(selection.Select)
            wait(lambda: selection.CurrentIsSelected)

        node.SetFocus()
        wait(
            lambda: (
                node.CurrentHasKeyboardFocus
                and self.by_id(C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS, node)
            )
        )
        button = self.one(C.SUB_FLOW_ITEM_CONTEXT_BUTTON_MORE_ACTIONS, node)
        self.front()
        require(self.one(S.NAME_TEXT, node).CurrentName == name and node.CurrentHasKeyboardFocus)
        dispatch(self.invoke(button))
        menu = self.context_popup()
        items = self.by_id(key, menu)
        require(len(items) == 1, "COMMAND_UNAVAILABLE")
        self.front()
        require(self.one(S.NAME_TEXT, node).CurrentName == name)
        action = self.invoke(items[0])

        # Only the bound provider method may cross the dispatch boundary.
        self.front()
        require(self.one(S.NAME_TEXT, node).CurrentName == name and selection.CurrentIsSelected)
        require(
            items[0].CurrentProcessId == self.pid and items[0].CurrentIsEnabled, "COMMAND_DISABLED"
        )

        return action

    def function_usages(self, name: str) -> Result:
        """Run the dropdown command and read the scoped R5.2 results grid."""
        self.usage_heading = C.FUNCTION_TITLE, C.FUNCTION_KEY, LABEL["function_usage"]

        if page := self.usage_page(name):
            return page

        dispatch(self._command(name, C.FIND))
        self.dismiss()

        return self._results(name, True)

    def _settings(
        self, r: m.Sort | None = None
    ) -> tuple[m.SortBy | None, m.SortOrder | None, bool]:
        self._list(LABEL["main"])
        button = self.one(C.SORT)
        pattern = self._pattern(button, "ExpandCollapse")
        dispatch(pattern.Expand)

        try:
            wait(lambda: self.by_id(C.ORIGINAL))
            items = {key: self.one(control) for key, control in _SORT.items()}

            def checked(key: str) -> bool:
                state = self._pattern(items[key], "Toggle").CurrentToggleState
                require(state in (self.lib.ToggleState_On, self.lib.ToggleState_Off))

                return bool(state == self.lib.ToggleState_On)

            def observe() -> tuple[m.SortBy | None, m.SortOrder | None]:
                original, named = checked("original_order"), checked("name")
                ascending, descending = checked("ascending"), checked("descending")
                require(not (original and named or ascending and descending))

                return (
                    "original_order" if original else "name" if named else None,
                    "ascending" if ascending else "descending" if descending else None,
                )

            by, order = observe()
            known = True

            if r and (r.sort_by or r.sort_order):
                wanted = r.sort_by or by, r.sort_order or order

                for index, key in enumerate(wanted):
                    if not key or checked(key):
                        continue

                    known = known and (by, order)[index] is not None
                    self.front()
                    self.send(self.invoke(items[key]))
                    wait(partial(checked, key), "EFFECT_UNKNOWN")

                by, order = observe()
                require(all(not key or key in (by, order) for key in wanted), "EFFECT_UNKNOWN")

            return by, order, known

        finally:
            with suppress(Exception):
                if pattern.CurrentExpandCollapseState == self.lib.ExpandCollapseState_Expanded:
                    dispatch(pattern.Collapse)
                    wait(lambda: not self.by_id(C.ORIGINAL))

            self.dismiss()

    def _sort(self, r: m.Sort) -> Managed:
        by, order, known = self._settings(r)
        require(by and order, "RESULTS_UNCONFIRMED")
        names, _ = self._list()

        return Managed(
            status="confirmed",
            changed=self.sent if known else None,
            dispatched=self.sent,
            sort_by=by,
            sort_order=order,
            inventory=names,
        )

    def _move(self, r: m.Move) -> Managed:
        by, order, _ = self._settings()
        require(
            (by, order) in (("original_order", "ascending"), (None, None)), "MANUAL_ORDER_REQUIRED"
        )
        names, _ = self._list()
        require(r.subflow in names, "TARGET_NOT_FOUND")
        expected = moved(names, r.subflow, r.direction)

        if expected != names:
            # In custom order both checks can be absent. An enabled manual command
            # and a complete unique list are then required before attempting the move.
            self.send(self._command(r.subflow, _MOVES[r.direction], names))
            self.dismiss()

            # Manual moves clear the menu checks. Only the verified permutation survives.
            wait(lambda: self._list()[0] == expected, "EFFECT_UNKNOWN")
            by, order = None, None

        return Managed(
            status="confirmed",
            inventory=expected,
            changed=self.sent,
            dispatched=self.sent,
            sort_by=by,
            sort_order=order,
        )

    def _save(self, r: m.Create | m.Edit, dialog: Any, name: str) -> None:
        title = "add_subflow" if isinstance(r, m.Create) else "edit_subflow"
        handle = dialog.CurrentNativeWindowHandle
        field = self._pattern(self.one(C.SUBFLOW_FIELD, dialog), "Value")

        if isinstance(r, m.Edit):
            require(field.CurrentValue == r.subflow)
            require(
                self.one(C.FIXED_SCOPE, dialog).CurrentName in (LABEL["local"], LABEL["global"])
            )

        elif r.scope:
            scope = self.one(C.SCOPE, dialog)
            pattern = self._pattern(scope, "ExpandCollapse")
            dispatch(pattern.Expand)
            choices = wait(lambda: self.find(scope, "ClassName", "ListBoxItem", direct=True))
            option = [x for x in choices if x.CurrentName == self._localized(r.scope)]
            require(len(option) == 1 and option[0].CurrentIsEnabled, "SCOPE_UNAVAILABLE")
            selected = self._pattern(option[0], "SelectionItem")
            dispatch(selected.Select)
            wait(lambda: selected.CurrentIsSelected)
            dispatch(pattern.Collapse)
            actual = self._pattern(scope, "Selection").GetCurrentSelection()
            require(
                actual.Length == 1 and actual.GetElement(0).CurrentName == self._localized(r.scope),
                "SCOPE_UNAVAILABLE",
            )

        dispatch(lambda: field.SetValue(name))
        wait(lambda: field.CurrentValue == name, "INVALID_NAME")
        current = self._owned(title)
        require(current and current.CurrentNativeWindowHandle == handle)
        save = self.one(C.SAVE, current)
        require(save.CurrentIsEnabled, "INVALID_NAME")
        require(field.CurrentValue == name)
        self.send(self.invoke(save))

    def _form(self, r: m.Create | m.Edit | m.Delete, name: str, before: list[str]) -> None:
        if isinstance(r, m.Create):
            title = "add_subflow"
            self._observe_language()
            self._localized(title)
            if r.scope:
                self._localized(r.scope)

            action = self.invoke(self.one(C.NEW, self.one(S.TAB_CONTROL)))

        else:
            deleting = isinstance(r, m.Delete)
            title = "delete_subflow" if deleting else "edit_subflow"
            action = self._command(r.subflow, C.DELETE if deleting else C.EDIT, before)

        if isinstance(r, m.Delete):
            self.recheck_usage()
            require(self.gui.GetForegroundWindow() == self.hwnd, "FOCUS_CHANGED")
            self.send(action)

        else:
            dispatch(action)

        dialog = wait(lambda: self._owned(title))
        handle = dialog.CurrentNativeWindowHandle

        try:
            if isinstance(r, m.Delete):
                self.confirm_delete(dialog, title, LABEL["delete_message"].format(name=name))

            else:
                self._save(r, dialog, name)

            wait(
                lambda: (
                    self.gui.GetForegroundWindow() == self.hwnd
                    and not self.gui.IsWindowVisible(handle)
                ),
                "EFFECT_UNKNOWN",
            )

        finally:
            with suppress(Exception):
                if (
                    self.gui.IsWindowVisible(handle)
                    and self._owned(title).CurrentNativeWindowHandle == handle
                ):
                    if isinstance(r, m.Delete):
                        (cancel,) = [
                            x
                            for x in self.by_id(C.BUTTON, dialog)
                            if x.CurrentName == LABEL["cancel"]
                        ]

                    else:
                        cancel = self.one(C.CANCEL, dialog)

                    dispatch(self.invoke(cancel))
                    wait(lambda: not self.gui.IsWindowVisible(handle))

            self.dismiss()

    def _author(self, r: m.Create | m.Edit | m.Delete) -> Managed:
        names, _ = self._list()
        expected = names.copy()
        name = (
            r.name
            if isinstance(r, m.Create)
            else r.new_name
            if isinstance(r, m.Edit)
            else r.subflow
        )

        if not isinstance(r, m.Create):
            require(r.subflow in names, "TARGET_NOT_FOUND")
            require(r.subflow != LABEL["main"], "MAIN_PROTECTED")
            expected.remove(r.subflow)

            if isinstance(r, m.Edit) and name == r.subflow:
                return Managed(status="confirmed", changed=False, name=name, inventory=names)

        if isinstance(r, m.Delete):
            self.lookup = None
            self.limit = 1
            self.page = ""
            usage = self.function_usages(name)
            require(usage.complete and usage.total == 0, "DECISION_REQUIRED")

        else:
            require(not any(c.isspace() for c in name), "INVALID_NAME")
            require(all(x.casefold() != name.casefold() for x in expected), "NAME_CONFLICT")
            expected.append(name)

        self._form(r, name, names)
        after = wait(lambda: self._verified(expected), "EFFECT_UNKNOWN")
        opened, _, active = self._strip()

        if isinstance(r, m.Create):
            require(name in opened)

        elif isinstance(r, m.Delete) or r.subflow != name:
            require(r.subflow not in opened)

        return Managed(
            status="confirmed",
            changed=True,
            dispatched=True,
            inventory=after,
            name=None if isinstance(r, m.Delete) else name,
            tabs=opened,
            subflow=active,
        )

    def _verified(self, expected: list[str]) -> list[str] | None:
        names, _ = self._list()

        return names if sorted(names) == sorted(expected) else None

    def _transfer(self, r: m.Copy | m.Paste, receipt: m.Receipt | None) -> Managed:
        clipboard = Clipboard(self.pid)

        if isinstance(r, m.Copy):
            before = clipboard.generation()
            action = self._command(r.subflow, C.SUB_FLOW_ITEM_CONTEXT_MENU_COPY)
            require(clipboard.generation() == before, "CLIPBOARD_CHANGED")
            self.send(action)
            generation, owner = clipboard.copied(before, r.subflow)
            self.receipt = m.Receipt(generation=generation, owner=owner, name=r.subflow)

            return Managed(status="confirmed", changed=True, dispatched=True)

        if not receipt:
            raise Refused("STALE_REFERENCE")

        def current() -> None:
            require(
                clipboard.generation() == (receipt.generation, receipt.owner), "CLIPBOARD_CHANGED"
            )

        current()
        before_names, _ = self._list()
        current()
        paste = self._command(receipt.name, C.PASTE, before_names)

        current()
        self.send(paste)
        self.dismiss()

        def pasted() -> list[str] | None:
            after, _ = self._list()

            return after if after != before_names else None

        after: list[str] = wait(pasted, "EFFECT_UNKNOWN")
        added = set(after) - set(before_names)
        require(
            len(after) == len(before_names) + 1 and added == {receipt.paste_name},
            "EFFECT_UNKNOWN",
        )

        return Managed(
            status="confirmed",
            changed=True,
            dispatched=True,
            name=receipt.paste_name,
            inventory=after,
        )

    def manage(self, r: m.Browse | m.Mutation, job: Job) -> Managed:
        """Route typed requests without exposing native command names."""
        if isinstance(r, m.VariableCommand):
            from .variables import change

            return change(self, r, job.variable, job.peer)

        if isinstance(r, m.Browse):
            return self.browse(r, job.entry)

        if isinstance(r, m.Favorite):
            return self.favorite(r, job)

        if isinstance(r, m.RenameElement | m.DeleteElement):
            if not job.entry:
                raise Refused("STALE_REFERENCE")

            return self.change_element(r, job.entry)

        if isinstance(r, m.Close):
            return self._close_tabs(r)

        if isinstance(r, m.Sort):
            return self._sort(r)

        if isinstance(r, m.Move):
            return self._move(r)

        if isinstance(r, m.Copy | m.Paste):
            return self._transfer(r, job.receipt)

        return self._author(r)
