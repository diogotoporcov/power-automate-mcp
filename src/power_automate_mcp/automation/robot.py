"""Associate a Console start with one local PAD execution without retaining arguments."""

from hashlib import sha256
from importlib import import_module
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from .console import Desktop


def _key(flow: str, environment: str) -> str:
    identity = UUID(flow)

    if not identity.int or not environment:
        raise ValueError("Missing flow identity")

    return sha256(identity.bytes + environment.casefold().encode()).hexdigest()


def flow_key(flow: str, url: str) -> str:
    """Require agreement between both controls in the selected Details tab."""
    parts = urlsplit(url)
    params = parse_qs(parts.query, strict_parsing=True)
    (environment,) = params["environmentid"]
    (workflow,) = params["workflowid"]

    if (parts.scheme, parts.netloc, parts.path) != (
        "ms-powerautomate",
        "",
        "/console/flow/run",
    ) or UUID(workflow) != UUID(flow):
        raise ValueError("Inconsistent flow identity")

    return _key(flow, environment)


def execution_key(argv: list[str], flow: str) -> str | None:
    """Parse only the identity switches of a Windows-tokenized argument vector."""
    required = {"--trigger", "--mode", "--flowid", "--runid", "--environmentname"}
    fields: dict[str, str] = {}

    for index, argument in enumerate(argv):
        key = argument.casefold()

        if key in required:
            if key in fields or index + 1 >= len(argv):
                return None

            fields[key] = argv[index + 1]

    if (
        fields.keys() != required
        or fields["--mode"] != "Run"
        or fields["--trigger"] != "PadConsole"
    ):
        return None

    if _key(fields["--flowid"], fields["--environmentname"]) != flow:
        return None

    run = UUID(fields["--runid"])
    return sha256(run.bytes).hexdigest() if run.int else None


def current(d: Desktop, flow: str) -> str | None:
    """Require one same-user child of this Store Console in its installation and session."""
    assert d.context

    try:
        client = import_module("win32com.client")
        security = import_module("win32security")
        token = security.OpenProcessToken(d.api.GetCurrentProcess(), d.con.TOKEN_QUERY)
        try:
            user = security.GetTokenInformation(token, security.TokenUser)[0]
        finally:
            token.Close()

        owners = {
            pid: sid
            for session, pid, name, sid in d.ts.WTSEnumerateProcesses()
            if session == d.session
            and name.casefold() in ("pad.robotv2.exe", "pad.console.host.exe")
        }

        if owners.get(d.context.pid) != user:
            return None

        handle = d.api.OpenProcess(
            d.con.PROCESS_QUERY_INFORMATION | d.con.PROCESS_VM_READ, False, d.context.pid
        )
        try:
            console = Path(d.proc.GetModuleFileNameEx(handle, 0))
        finally:
            handle.Close()

        package = console.parent.parent
        apps = Path(d.api.ExpandEnvironmentStrings("%ProgramW6432%")) / "WindowsApps"

        if (
            package.parent != apps
            or not package.name.startswith("Microsoft.PowerAutomateDesktop_")
            or not package.name.endswith("__8wekyb3d8bbwe")
            or console != package / "dotnet" / "PAD.Console.Host.exe"
        ):
            return None

        query = (
            "SELECT ProcessId, ExecutablePath, CommandLine FROM Win32_Process "
            f"WHERE Name='PAD.RobotV2.exe' AND SessionId={d.session} "
            f"AND ParentProcessId={d.context.pid}"
        )
        (process,) = client.GetObject("winmgmts:").ExecQuery(query)
        expected = package / "PAD.RobotV2.exe"

        if owners.get(process.ProcessId) != user or Path(process.ExecutablePath) != expected:
            return None

        argv = d.api.CommandLineToArgv(process.CommandLine)

        if Path(argv[0]) != expected:
            return None

        return execution_key(argv, flow)

    except Exception:
        # Inaccessible metadata and ambiguous candidates never authorize Stop.
        return None
