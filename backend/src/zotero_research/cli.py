"""Agent for Research command line and client connection configuration."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from . import VERSION
from .tool_client import ToolClient
from .tool_contracts import TOOLS


def connection_config(client: ToolClient, target: str) -> str:
    namespace = client.selected_profile()
    command = str(Path(sys.executable).resolve())
    args = ["-m", "zotero_research.cli", "--profile", namespace, "mcp", "serve"]
    if client.task_id:
        args[4:4] = ["--task", client.task_id]
    environment = {"ZRA_HOME": str(client.root.resolve()), "PYTHONUTF8": "1"}
    if target == "codex":
        return "\n".join(
            [
                "[mcp_servers.agent_for_research]",
                "command = " + json.dumps(command, ensure_ascii=False),
                "args = " + json.dumps(args, ensure_ascii=False),
                "",
                "[mcp_servers.agent_for_research.env]",
                *[
                    key + " = " + json.dumps(value, ensure_ascii=False)
                    for key, value in environment.items()
                ],
            ]
        )
    return json.dumps(
        {
            "mcpServers": {
                "agent_for_research": {
                    "command": command,
                    "args": args,
                    "env": environment,
                }
            }
        },
        ensure_ascii=False,
        indent=2,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-for-research", description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument(
        "--home", type=Path, help="Runtime data directory (also used by ZRA_HOME)"
    )
    parser.add_argument(
        "--profile", help="Zotero profile ID; required when more than one exists"
    )
    parser.add_argument("--task", help="Restrict tool access to an active Zotero task")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Compact JSON output; default is indented JSON",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "serve", help="Start the authenticated local backend in the foreground"
    )
    sub.add_parser("profiles", help="List synchronized Zotero profile IDs")
    sub.add_parser(
        "doctor",
        help="Check backend compatibility and profile selection without exposing credentials",
    )

    tools = sub.add_parser("tools", help="Inspect and call the shared research tools")
    operations = tools.add_subparsers(dest="operation", required=True)
    operations.add_parser("list")
    call = operations.add_parser("call")
    call.add_argument("name", choices=tuple(TOOLS))
    call.add_argument(
        "--arguments", default="{}", help="JSON object matching the tool's inputSchema"
    )

    library = sub.add_parser(
        "library", help="Search and read the synchronized Zotero library locally"
    )
    operations = library.add_subparsers(dest="operation", required=True)
    listing = operations.add_parser("list")
    listing.add_argument("--offset", type=int, default=0)
    listing.add_argument("--limit", type=int, default=20)
    operations.add_parser("status")
    search = operations.add_parser("search")
    search.add_argument("query")
    search.add_argument(
        "--mode", choices=("all", "metadata", "fulltext"), default="all"
    )
    search.add_argument("--document-id")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--offset", type=int, default=0)
    read = operations.add_parser("read")
    read.add_argument("document_id")
    read.add_argument("--offset", type=int, default=0)
    read.add_argument("--limit", type=int, default=5)
    chunk = operations.add_parser("chunk")
    chunk.add_argument("chunk_id")
    chunk.add_argument("--offset", type=int, default=0)
    chunk.add_argument("--max-chars", type=int, default=12000)
    cite = operations.add_parser("cite")
    cite.add_argument("document_id")

    mcp = sub.add_parser("mcp", help="Expose research tools to external MCP clients")
    operations = mcp.add_subparsers(dest="operation", required=True)
    operations.add_parser(
        "serve", help="Run the MCP stdio server (stdout is protocol-only)"
    )
    config = operations.add_parser(
        "config", help="Print connection configuration; does not edit client settings"
    )
    config.add_argument(
        "--client",
        choices=("codex", "claude", "antigravity", "deepseek", "workbuddy"),
        required=True,
    )
    for name, help_text in (
        (
            "rag",
            "Standalone corpus commands (legacy phd-rag); may call configured embedding APIs",
        ),
        (
            "research",
            "Standalone research agent (legacy phd-research); uses configured model APIs",
        ),
        ("chunk", "Standalone PDF parsing (legacy rag-chunk)"),
    ):
        command = sub.add_parser(name, add_help=False, help=help_text)
        command.add_argument("legacy_args", nargs=argparse.REMAINDER)
    return parser


def _legacy(name: str, argv: list[str]) -> int:
    if name == "rag":
        from thesis_rag.cli import main
    elif name == "research":
        from thesis_research.cli import main
    else:
        from rag_chunking.cli import main
    return main(argv) or 0


def main(argv: list[str] | None = None) -> int:
    # Machine-readable Unicode output must be UTF-8 on Windows too.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    parser = build_parser()
    args, remaining = parser.parse_known_args(argv)
    if remaining and args.command not in {"rag", "research", "chunk"}:
        parser.error("unrecognized arguments: " + " ".join(remaining))
    if args.home is not None:
        os.environ["ZRA_HOME"] = str(args.home.expanduser().resolve())
    try:
        if args.command in {"rag", "research", "chunk"}:
            if args.profile or args.home or args.task:
                raise ValueError(
                    "standalone_commands_use_their_own_configuration: --profile and --home apply to Zotero library commands"
                )
            return _legacy(args.command, remaining + args.legacy_args)
        if args.command == "serve":
            from .launcher import main as launch

            launch()
            return 0
        client = ToolClient(args.profile, task_id=args.task)
        if args.command == "mcp":
            if args.operation == "config":
                print(connection_config(client, args.client))
            else:
                from .mcp_server import serve

                asyncio.run(serve(client))
            return 0
        if args.command == "profiles":
            value = {"profiles": client.profiles()}
        elif args.command == "doctor":
            value = {
                "backend": asyncio.run(client.health()),
                "profile": client.selected_profile(),
                "read_only_tools": True,
            }
        elif args.command == "tools" and args.operation == "list":
            value = {"tools": [tool.schema() for tool in TOOLS.values()]}
        else:
            if args.command == "tools":
                name, arguments = args.name, json.loads(args.arguments)
                if not isinstance(arguments, dict):
                    raise ValueError("arguments_must_be_a_json_object")
            else:
                names = {
                    "list": "library_list",
                    "status": "library_status",
                    "search": "library_search",
                    "read": "document_read",
                    "chunk": "chunk_read",
                    "cite": "citation_get",
                }
                name = names[args.operation]
                fields = TOOLS[name].arguments.model_fields
                arguments = {key: getattr(args, key) for key in fields}
            value = asyncio.run(client.call(name, arguments))
        print(json.dumps(value, ensure_ascii=False, indent=None if args.json else 2))
        return 0
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def legacy_main() -> int:
    # Existing installers expect the old command without arguments to serve.
    return main(sys.argv[1:] or ["serve"])


if __name__ == "__main__":
    raise SystemExit(main())
