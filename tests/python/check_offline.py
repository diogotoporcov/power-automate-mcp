"""Probe an installed server in a disposable consumer with no build toolchain."""

import json
import shutil
import subprocess
import tomllib
from importlib.util import find_spec
from pathlib import Path


def main() -> None:
    """Run after provisioning wheels and disconnecting the network."""
    for tool in ("dotnet", "cc", "gcc", "clang", "cl"):
        assert shutil.which(tool) is None

    for module in ("pythonnet", "clr_loader"):
        assert find_spec(module) is None

    assert not list(Path("/").rglob("libcoreclr.so"))
    executable = shutil.which("power-automate-mcp")
    assert executable
    exported = subprocess.check_output([executable, "export", "config", "--for", "codex"])
    config = tomllib.loads(exported.decode())["mcp_servers"]["power-automate"]
    assert config["args"] == ["--mode", "headless"] and "env" not in config
    assert Path(config["command"]).samefile(executable)

    calls = [
        ("regex_validate", {"pattern": "(?<id>abc)"}),
        ("regex_match", {"pattern": "ação", "text": "😀AÇÃO", "ignore_case": True}),
        ("regex_replace", {"pattern": ".", "text": "😀", "replacement": "$&"}),
        ("action_search", {"query": "replace"}),
    ]
    messages = []

    for index, (name, args) in enumerate(calls, 1):
        params = {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {"name": "wheel-consumer", "version": "1"},
                "io.modelcontextprotocol/clientCapabilities": {},
            },
            "name": "desktop_" + name,
            "arguments": args,
        }
        messages.append(dict(jsonrpc="2.0", id=index, method="tools/call", params=params))

    with subprocess.Popen(
        [config["command"], *config["args"]],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as server:
        assert server.stdin and server.stdout

        for message in messages:
            print(json.dumps(message), file=server.stdin, flush=True)
            reply = json.loads(server.stdout.readline())
            assert reply["id"] == message["id"]
            result = reply["result"]["structuredContent"]

            if message["id"] == 1:
                assert result["status"] == "OK" and result["valid"]

            elif message["id"] == 2:
                assert result["matches"][0]["index"] == 2

            elif message["id"] == 3:
                assert result["result"] == "😀"

            else:
                assert result

        server.stdin.close()
        assert server.wait(timeout=10) == 0


if __name__ == "__main__":
    main()
