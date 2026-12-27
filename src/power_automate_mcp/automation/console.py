"""Discover a local PAD Console and verify page transitions in the isolated MTA."""

import hashlib
from collections.abc import Callable, Mapping
from datetime import datetime
from enum import StrEnum
from functools import cache
from importlib import import_module
from pathlib import Path
from time import monotonic, sleep
from types import MappingProxyType
from typing import Any, Final, Protocol

from pydantic import TypeAdapter

from .. import deadlines
from ..console import (
    Blocked,
    Context,
    Job,
    Observation,
    Operation,
    Page,
    Result,
    Row,
    State,
    Status,
)
from ..resources import native_files, read_resource
from ..sessions import Scan, Window
from .navigation import _pattern
from .runtime import Runtime
from .uia import POPUP_CLASS, child_windows, elements
from .windows import desktop_session

_CLASS_PREFIX: Final[str] = "HwndWrapper[PAD.Console.Host;"
_WINDOW_CLASS: Final[str] = "WinAutomationWindow"
_CONSOLE: Final[str] = "pad.console.host.exe"
_STORE_FAMILY: Final[str] = "Microsoft.PowerAutomateDesktop_8wekyb3d8bbwe"
_STORE_KEY: Final[str] = (
    r"Software\Classes\Local Settings\Software\Microsoft"
    r"\Windows\CurrentVersion\AppModel\Repository\Packages"
)
_STARTUP_S: Final[float] = 30.0
_MESSAGE_TIMEOUT_MS: Final[int] = 500
_OPERATION_S: Final[float] = 8.5
_POLL_S: Final[float] = 0.1
_STATES: Final[tuple[State, ...]] = ("running", "editing", "stopped", "paused", "stopping")


@cache
def console_packs() -> Mapping[str, Mapping[str, tuple[str, ...]]]:
    """Freeze each surface separately and reject empty or repeated alternatives."""
    adapter = TypeAdapter(dict[str, list[str]])
    result: dict[str, Mapping[str, tuple[str, ...]]] = {}

    for language, path in native_files()["console"].items():
        data = adapter.validate_python(read_resource(path), strict=True)

        if not data or any(
            not key.strip()
            or not values
            or len(set(values)) != len(values)
            or any(not value.strip() for value in values)
            for key, values in data.items()
        ):
            raise ValueError("Invalid Console resource")

        result[language] = MappingProxyType({key: tuple(values) for key, values in data.items()})

    return MappingProxyType(result)


@cache
def state_index() -> Mapping[str, State]:
    """Accept shared spellings only when every interpretation agrees."""
    result: dict[str, State] = {}

    for pack in console_packs().values():
        for state in _STATES:
            for text in pack.get(state, ()):
                if result.setdefault(text, state) != state:
                    result[text] = "unknown"

    return MappingProxyType(result)


class Shell(StrEnum):
    """PAD shell controls observed in the English Console."""

    ROOT = "ConsoleMainWindow"
    ENVIRONMENT = "ActiveEnvironmentText"
    ACCOUNT = "AccountInfoButton"
    HOME = "HomeTab"
    FLOWS = "FlowsTab"
    TEMPLATES = "TemplatesTab"
    BANNER = "HomeBannerButton"
    BEGIN = "BeginItemControl"
    FLOW_VIEW = "FlowsView"
    TEMPLATE_VIEW = "TemplatesView"
    REFRESH = "RefreshFlowsButton"
    NEW = "CreateNewDropDownButton"
    SIGN_IN = "SignInButton"
    ENV_BUTTON = "EnvironmentsButton"
    PANEL = "EnvironmentsList"
    BOX = "EnvironmentsListBox"
    SEARCH = "EnvironmentSearchBox"
    EMPTY = "NoEnvironmentsText"
    CLOSE_PANEL = "SidePanelCollapseButton"


class LibraryControl(StrEnum):
    """IDs scoped to their active library and group."""

    FLOWS = "MyFlowsTab"
    SHARED = "SharedFlowsTab"
    TEMPLATES = "MyTemplatesTab"
    SHARED_TEMPLATES = "SharedTemplatesTab"
    FLOW_GRID = "MyFlowsListGrid"
    SHARED_GRID = "SharedFlowsListGrid"
    CARDS = "MyTemplatesCardList"
    SHARED_CARDS = "SharedTemplatesCardList"
    FLOW_SEARCH = "SearchFlowTextField"
    TEMPLATE_SEARCH = "SearchTemplatesTextField"
    NAME = "FlowNameTextBox"
    STATUS = "ProcessStateStatusLabel"
    PAUSE = "PauseFlowButton"
    RESUME = "ResumeFlowButton"
    PREMIUM = "SharedFlowsPremiumFeatureLabel"
    ISOLATED = "FlowsListPremiumFeatureLabel"
    PREMIUM_VIEW = "GoPremiumListView"
    PREMIUM_BUTTON = "FlowsListGoPremiumButton"
    EMPTY = "NoResultsView"
    NO_FLOWS = "NoMatchFoundFlowSearch"
    NO_TEMPLATES = "NoMatchFoundTemplateSearch"
    EMPTY_TEMPLATES = "EmptyTemplatesListLabel"
    SCROLLER = "TemplateCardsScrollViewer"


_PAGES: Final[dict[Page, tuple[Shell, tuple[Shell, ...]]]] = {
    "home": (Shell.HOME, (Shell.BANNER, Shell.BEGIN)),
    "flows": (Shell.FLOWS, (Shell.FLOW_VIEW,)),
    "templates": (Shell.TEMPLATES, (Shell.TEMPLATE_VIEW,)),
}


@cache
def state_languages() -> Mapping[str, str]:
    """Only a state unique to a single pack can narrow command evidence."""
    owners: dict[str, set[str]] = {}

    for language, pack in console_packs().items():
        for state in _STATES:
            for text in pack.get(state, ()):
                owners.setdefault(text, set()).add(language)

    return MappingProxyType(
        {
            text: next(iter(languages))
            for text, languages in owners.items()
            if len(languages) == 1 and state_index()[text] != "unknown"
        }
    )


@cache
def labels(key: str, language: str | None = None) -> tuple[str, ...]:
    """Require an unambiguous set of alternatives when the surface language is unknown."""
    packs = console_packs()

    if language is not None:
        return packs.get(language, {}).get(key, ())

    alternatives = {pack[key] for pack in packs.values() if key in pack}

    return alternatives.pop() if len(alternatives) == 1 else ()


def command_labels(desk: "Desktop", key: str) -> tuple[str, ...]:
    """Limit commands to evidence within this verified Console request."""
    if getattr(desk, "language_conflict", False) is True:
        return ()

    return labels(key, getattr(desk, "language", None))


def store_package() -> str | None:
    """Find the current user's PAD registration without starting the application."""
    reg = import_module("winreg")

    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, _STORE_KEY) as key:
            for index in range(reg.QueryInfoKey(key)[0]):
                package: str = reg.EnumKey(key, index)

                if package.startswith("Microsoft.PowerAutomateDesktop_") and package.endswith(
                    "__8wekyb3d8bbwe"
                ):
                    return package

    except FileNotFoundError:
        pass

    return None


def entry_point(*, local_only: bool = False) -> tuple[str, str] | None:
    """Resolve Store registration or machine installation without user paths."""
    if store_package():
        return "explorer.exe", rf"shell:AppsFolder\{_STORE_FAMILY}!PAD.Console"

    reg = import_module("winreg")
    candidates = []

    try:
        with reg.OpenKey(
            reg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\PAD.Console.Host.exe",
        ) as key:
            candidates.append(Path(reg.QueryValueEx(key, None)[0].strip('"')))

    except FileNotFoundError:
        pass

    api = import_module("win32api")

    for variable in ("%ProgramW6432%", "%ProgramFiles%", "%ProgramFiles(x86)%"):
        folder = Path(api.ExpandEnvironmentStrings(variable)) / "Power Automate Desktop"
        candidates.extend(
            (folder / "dotnet" / "PAD.Console.Host.exe", folder / "PAD.Console.Host.exe")
        )

    for candidate in candidates:
        if local_only:
            drive = import_module("win32file")

            if (
                not candidate.anchor
                or candidate.drive.startswith("\\\\")
                or (drive.GetDriveType(candidate.anchor) != drive.DRIVE_FIXED)
            ):
                continue

        if (
            candidate.is_absolute()
            and candidate.name.casefold() == _CONSOLE
            and candidate.is_file()
        ):
            return str(candidate), ""

    return None


class Dispatch(Protocol):
    """Cancellation and effect boundary shared by native commands."""

    sent: bool
    deadline: float
    check_cancelled: Callable[[], None] | None


def invoke(desk: Dispatch, action: Callable[[], object], *, effect: bool) -> None:
    """Cross the dispatch boundary only after resolving a usable provider method."""
    if not callable(action):
        raise Blocked("UNAVAILABLE")

    if desk.check_cancelled:
        desk.check_cancelled()

    if monotonic() >= desk.deadline or deadlines.expired():
        raise Blocked("LOADING")

    if effect:
        desk.sent = True

    try:
        action()

    except Exception:
        # A provider may accept the command before reporting failure.
        pass


class Desktop:
    """Scope all controls to one freshly verified Console identity."""

    def __init__(self, uia: Any, lib: Any, job: Job) -> None:
        """Keep native references local to a single worker request."""
        self.uia = uia
        self.lib = lib
        self.job = job
        self.language: str | None = None
        self.language_conflict = False
        self.gui = import_module("win32gui")
        self.api = import_module("win32api")
        self.con = import_module("win32con")
        self.proc = import_module("win32process")
        self.ts = import_module("win32ts")
        self.session = self.ts.ProcessIdToSessionId(self.api.GetCurrentProcessId())
        self.context = job.context
        self.page: Page | None = None
        self.check_cancelled: Callable[[], None] | None = None
        self.sent = False
        start = monotonic()
        self._startup_deadline = start + _STARTUP_S
        self.deadline = (
            self._startup_deadline
            if job.operation
            in (
                Operation.OPEN,
                Operation.TEMPLATE,
                Operation.RENAME,
                Operation.COPY,
                Operation.RUN,
                Operation.STOP,
            )
            else start + _OPERATION_S
        )

    def designer_starting(self) -> None:
        """Allow startup time only after dispatch, within the original worker budget."""
        if self.sent and self.job.operation in (
            Operation.EDIT,
            Operation.CREATE,
            Operation.TEMPLATE,
        ):
            self.deadline = self._startup_deadline

    def wait[T](
        self, read: Callable[[], T | None], failure: Status = "LOADING", limit: float | None = None
    ) -> T:
        """Stop on a witnessed state or a deadline, never infer success from time."""
        until = min(self.deadline, monotonic() + limit) if limit is not None else self.deadline

        while True:
            result = read()

            if result is not None:
                return result

            if monotonic() >= until:
                raise Blocked(failure)

            sleep(_POLL_S)

    def pattern(self, node: Any, kind: str) -> Any:
        """Use generated UIA interfaces rather than numeric pattern constants."""
        return _pattern(
            node,
            getattr(self.lib, f"UIA_{kind}PatternId"),
            getattr(self.lib, f"IUIAutomation{kind}Pattern"),
        )

    def nodes(self, parent: Any, kind: str) -> list[Any]:
        """Find only descendants of the named control type."""
        cond = self.uia.CreatePropertyCondition(
            self.lib.UIA_ControlTypePropertyId, getattr(self.lib, f"UIA_{kind}ControlTypeId")
        )

        return elements(parent, self.lib.TreeScope_Descendants, cond)

    def find(self, parent: Any, aid: str) -> Any:
        """Look up a singleton within its verified owner."""
        condition = self.uia.CreatePropertyCondition(self.lib.UIA_AutomationIdPropertyId, str(aid))

        if isinstance(aid, (Shell, LibraryControl)):
            return parent.FindFirst(self.lib.TreeScope_Descendants, condition)

        matches = elements(parent, self.lib.TreeScope_Descendants, condition)

        if len(matches) > 1:
            raise Blocked("BLOCKED")

        return matches[0] if matches else None

    def required(self, parent: Any, aid: str) -> Any:
        """Preserve the distinction between missing and disabled commands."""
        node = self.find(parent, aid)

        if not node:
            raise Blocked("NOT_MATERIALIZED")

        return node

    def windows(self) -> list[int]:
        """Enumerate top-level WPF windows only on the current desktop."""
        found = []

        def collect(hwnd: int, _: object) -> bool:
            name = self.gui.GetClassName(hwnd)

            if self.gui.IsWindowVisible(hwnd) and (
                name.startswith(_CLASS_PREFIX) or name == _WINDOW_CLASS
            ):
                found.append(hwnd)

            return True

        self.gui.EnumWindows(collect, None)

        return found

    def process(self, pid: int) -> str | None:
        """Verify executable, desktop session and lifetime."""
        if self.ts.ProcessIdToSessionId(pid) != self.session:
            return None

        handle = self.api.OpenProcess(
            self.con.PROCESS_QUERY_INFORMATION | self.con.PROCESS_VM_READ, False, pid
        )

        try:
            if Path(self.proc.GetModuleFileNameEx(handle, 0)).name.casefold() != _CONSOLE:
                return None

            return str(self.proc.GetProcessTimes(handle)["CreationTime"].isoformat())

        finally:
            handle.Close()

    def pending(self) -> bool:
        """Give a recently launched process time to materialize its window."""
        for pid in self.proc.EnumProcesses():
            try:
                created = self.process(pid)

            except self.api.error:
                continue

            if created:
                start = datetime.fromisoformat(created)

                if (datetime.now(start.tzinfo) - start).total_seconds() < _STARTUP_S:
                    return True

        return False

    def authentication(self, root: Any) -> bool:
        """Recognize a sign-in request without interacting with it."""
        return bool(self.find(root, Shell.SIGN_IN)) or any(
            n.CurrentName in labels("sign_in") for n in self.nodes(root, "Button")
        )

    def discover(self) -> int | None:
        """Detect concurrent roots instead of choosing a title match."""
        matches = []

        for hwnd in self.windows():
            pid = self.proc.GetWindowThreadProcessId(hwnd)[1]

            if not self.process(pid):
                continue

            node = self.uia.ElementFromHandle(hwnd)

            if node.CurrentProcessId != pid:
                raise Blocked("CONTEXT_CHANGED")

            if node.CurrentAutomationId == Shell.ROOT:
                matches.append(hwnd)

            elif self.authentication(node):
                raise Blocked("AUTH_REQUIRED")

        if len(matches) > 1:
            raise Blocked("AMBIGUOUS_CONSOLE")

        return matches[0] if matches else None

    def check(
        self, hwnd: int, *, popup: bool = False, form: Any = None, destination: str | None = None
    ) -> Any:
        """Reject replacement, environment drift and unrelated dialogs."""
        if not self.gui.IsWindow(hwnd) or not self.gui.IsWindowVisible(hwnd):
            raise Blocked("CONTEXT_CHANGED")

        pid = self.proc.GetWindowThreadProcessId(hwnd)[1]
        created = self.process(pid)
        root = (
            self.uia.root(hwnd, pid, created)
            if created and isinstance(self.uia, Runtime)
            else self.uia.ElementFromHandle(hwnd)
        )

        if not created or root.CurrentAutomationId != Shell.ROOT or root.CurrentProcessId != pid:
            raise Blocked("CONTEXT_CHANGED")

        if not form and not self.gui.IsWindowEnabled(hwnd):
            raise Blocked("AUTH_REQUIRED" if self.authentication(root) else "BLOCKED")

        for dialog in child_windows(self.uia, self.lib, root):
            if form and self.uia.CompareElements(dialog, form):
                continue

            if dialog.CurrentClassName != POPUP_CLASS or dialog.CurrentProcessId != pid:
                raise Blocked("BLOCKED")

            children = elements(dialog, self.lib.TreeScope_Children, self.uia.CreateTrueCondition())

            if not popup and (
                len(children) != 1
                or children[0].CurrentControlType != self.lib.UIA_ToolTipControlTypeId
            ):
                raise Blocked("BLOCKED")

        if destination:
            button = self.find(root, Shell.ENV_BUTTON)

            if button and not button.CurrentIsEnabled:
                raise Blocked("LOADING")

        env = self.find(root, Shell.ENVIRONMENT)
        account = self.find(root, Shell.ACCOUNT)

        if not env or not account or not env.CurrentName:
            if self.authentication(root):
                raise Blocked("AUTH_REQUIRED")

            raise Blocked("LOADING")

        context = Context(
            hwnd=hwnd,
            pid=pid,
            created=created,
            runtime=list(root.GetRuntimeId()),
            environment=env.CurrentName or None,
            account=hashlib.sha256(account.CurrentName.encode()).hexdigest(),
        )

        if self.context and context != self.context:
            if not destination or context != self.context.model_copy(
                update={"environment": destination}
            ):
                raise Blocked("CONTEXT_CHANGED")

        self.context = context

        return root

    def root(self, *, popup: bool = False) -> Any:
        """Reacquire the exact root at a transition boundary."""
        if not self.context:
            raise Blocked("INVALID_CONSOLE")

        return self.check(self.context.hwnd, popup=popup)

    def selected(self, node: Any) -> bool:
        """Read a selection flag from a materialized tab."""
        selection = self.pattern(node, "SelectionItem")

        return bool(selection and selection.CurrentIsSelected)

    def active(self, root: Any) -> Page | None:
        """Require selected navigation and independent content evidence."""
        for page, (tab, anchors) in _PAGES.items():
            node = self.find(root, tab)

            if node and self.selected(node) and any(self.find(root, item) for item in anchors):
                return page

        return None

    def ready(self, hwnd: int) -> Page | None:
        """Keep startup loading separate from authentication or access failure."""
        try:
            root = self.check(hwnd)
            button = self.find(root, Shell.ENV_BUTTON)

            page = self.active(root)

            if page and button and not button.CurrentIsEnabled:
                # During a switch PAD disables page content as well as the selector.
                anchors = _PAGES[page][1]

                if not any(
                    node.CurrentIsEnabled for aid in anchors if (node := self.find(root, aid))
                ):
                    return None

            return page

        except Blocked as reason:
            if reason.status != "LOADING":
                raise

            return None

    def open(self) -> Status:
        """Activate the registered app at most once, including tray-only reuse."""
        hwnd = self.discover()
        launched = False

        if hwnd is None:
            if not self.pending():
                entry = entry_point()

                if not entry:
                    raise Blocked("NOT_INSTALLED")

                if deadlines.expired():
                    raise Blocked("LOADING")

                self.sent = True
                self.api.ShellExecute(0, "open", entry[0], entry[1], None, self.con.SW_SHOWNORMAL)
                launched = True

            hwnd = self.wait(self.discover)

        if self.gui.IsIconic(hwnd):
            # A minimized WPF shell can defer its active page until restored.
            if self.context:
                self.check(hwnd)

            self.gui.ShowWindow(hwnd, self.con.SW_RESTORE)
            self.wait(lambda: True if not self.gui.IsIconic(hwnd) else None)

        # Account and environment controls can materialize several seconds
        # after the root. Only bind a fresh context once its page is ready.
        bound = self.context
        pid = self.proc.GetWindowThreadProcessId(hwnd)[1]
        lifetime = self.process(pid)

        def initialized() -> Page | None:
            try:
                page = self.ready(hwnd)

            except Blocked as issue:
                if bound or issue.status != "CONTEXT_CHANGED":
                    raise

                if (
                    not lifetime
                    or not self.gui.IsWindow(hwnd)
                    or self.proc.GetWindowThreadProcessId(hwnd)[1] != pid
                    or self.process(pid) != lifetime
                ):
                    raise

                page = None

            if not page:
                self.context = bound

            return page

        self.page = self.wait(initialized)

        if (
            self.discover() != hwnd
            or self.proc.GetWindowThreadProcessId(hwnd)[1] != pid
            or not lifetime
            or self.process(pid) != lifetime
        ):
            raise Blocked("CONTEXT_CHANGED")

        return "opened" if launched else "reused"

    def dispatch(self, node: Any, kind: str = "Invoke", *, effect: bool = False) -> None:
        """Bind one method before crossing the submission boundary."""
        if not node.CurrentIsEnabled:
            raise Blocked("COMMAND_DISABLED")

        pattern = self.pattern(node, kind)

        if not pattern:
            raise Blocked("UNAVAILABLE")

        action = getattr(pattern, "Select" if kind == "SelectionItem" else kind)

        invoke(self, action, effect=effect)

    def navigate(self, page: Page) -> bool:
        """Select a page and verify content after the transition."""
        root = self.root()
        previous = self.active(root)

        if previous != page:
            tab = self.required(root, _PAGES[page][0])

            if not self.selected(tab):
                self.dispatch(tab, "SelectionItem")

            assert self.context
            hwnd = self.context.hwnd
            self.wait(lambda: True if self.ready(hwnd) == page else None)

        self.page = page

        return previous != page

    def refresh(self) -> Status:
        """Require a new loading cycle and the return of the original page."""
        if self.page not in ("flows", "templates"):
            raise Blocked("UNAVAILABLE")

        button = self.required(self.root(), Shell.REFRESH)
        self.dispatch(button, effect=True)
        busy = False

        def finished() -> bool | None:
            nonlocal busy

            try:
                root = self.root()

            except Blocked as reason:
                if reason.status != "LOADING":
                    raise

                busy = True
                return None

            refresh = self.find(root, Shell.REFRESH)

            if not refresh or not refresh.CurrentIsEnabled:
                busy = True
                return None

            if busy and self.active(root) == self.page:
                return True

            return None

        self.wait(finished, "REFRESH_UNCONFIRMED")

        return "refreshed"

    def result(
        self,
        status: Status,
        *,
        windows: list[Window] | None = None,
        rows: list[Row] | None = None,
        **fields: Any,
    ) -> Scan:
        """Separate native evidence from the public projection."""
        result = Result(status=status, page=self.page, dispatched=self.sent, **fields)
        return Scan(
            console=Observation(result=result, context=self.context, rows=rows or []),
            windows=windows or [],
        )


def key_messages(
    d: Desktop, key: int
) -> tuple[Callable[..., Any], tuple[int, ...], tuple[int, ...]]:
    """Prepare both targeted messages before any operation marks a possible effect."""
    assert d.context
    hwnd = d.context.hwnd
    send = d.gui.SendMessageTimeout
    timeout = d.con.SMTO_ABORTIFHUNG
    flags = d.con.KF_REPEAT | d.con.KF_UP
    down = (hwnd, d.con.WM_KEYDOWN, key, d.api.MAKELONG(1, 0), timeout, _MESSAGE_TIMEOUT_MS)
    up = (hwnd, d.con.WM_KEYUP, key, d.api.MAKELONG(1, flags), timeout, _MESSAGE_TIMEOUT_MS)

    return send, down, up


def operate(uia: Any, lib: Any, job: Job) -> Scan:
    """Run one operation on the worker's MTA, with fixed diagnostics on failure."""
    from .commands import execute
    from .environments import environments
    from .library import Library

    desk = Desktop(uia, lib, job)

    try:
        if not desktop_session():
            raise Blocked("DESKTOP_UNAVAILABLE")

        if job.operation == Operation.OPEN:
            status = desk.open()
            return desk.result(status, changed=status == "opened")

        if not job.context or not job.context.environment:
            raise Blocked("CONTEXT_CHANGED")

        if desk.discover() != job.context.hwnd:
            raise Blocked("CONTEXT_CHANGED")

        if desk.gui.IsIconic(job.context.hwnd):
            desk.open()

        hwnd = job.context.hwnd
        desk.page = desk.wait(lambda: desk.ready(hwnd))

        if job.operation == Operation.NAVIGATE and job.page:
            changed = desk.navigate(job.page)
            return desk.result("navigated", changed=changed)

        if job.operation == Operation.REFRESH:
            return desk.result(desk.refresh())

        if job.operation == Operation.CURRENT:
            return desk.result("current")

        if job.operation in (Operation.ENVIRONMENTS, Operation.SWITCH):
            return environments(desk, job)

        library = Library(desk)

        if job.operation in (Operation.FLOWS, Operation.TEMPLATES):
            view = library.read(job.operation == Operation.TEMPLATES, job.group, job.query)
            return desk.result(
                "listed" if view.complete else "partial", rows=view.rows, complete=view.complete
            )

        return execute(library, job)

    except Blocked as issue:
        return desk.result(issue.status)

    except Exception:
        if desk.sent:
            return desk.result("EFFECT_UNKNOWN")

        # Preserve the worker's native access and window replacement diagnostics.
        raise
