"""Command-line entry point: interactive chat, one-shot, web UI and diagnostics."""

from __future__ import annotations

import argparse
import json
import os
import sys
import textwrap

from hwqa import __version__
from hwqa.assistant import Assistant, Session
from hwqa.demo import DemoHost
from hwqa.host import COMMANDS, Host
from hwqa.llm import OllamaClient
from hwqa.tools import Toolbox

CHAT_HELP = """Commands:
  /tools   list the allow-listed tools
  /raw     show the structured data behind the last answer
  /reset   forget the conversation
  /quit    exit"""


def _shared_flags(suppress: bool) -> argparse.ArgumentParser:
    """Flags accepted before or after the sub-command.

    The sub-command copy uses SUPPRESS so it can't overwrite a value already set.
    """
    default = lambda value: argparse.SUPPRESS if suppress else value
    flags = argparse.ArgumentParser(add_help=False)
    flags.add_argument("--demo", action="store_true", default=default(False),
                       help="use a fictional laptop instead of this machine")
    flags.add_argument("--no-llm", action="store_true", default=default(False),
                       help="use the built-in rules only")
    flags.add_argument("--model", default=default(os.environ.get("HWQA_MODEL", "qwen2.5:3b")),
                       help="Ollama model name")
    flags.add_argument("--ollama-url", default=default(os.environ.get("HWQA_OLLAMA_URL", "http://127.0.0.1:11434")))
    return flags


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hwqa", description="Ask questions about this computer's hardware.",
                                     parents=[_shared_flags(suppress=False)])
    parser.add_argument("--version", action="version", version=__version__)
    after = [_shared_flags(suppress=True)]
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("chat", help="interactive chat (default)", parents=after)
    ask = sub.add_parser("ask", help="answer one question and exit", parents=after)
    ask.add_argument("question", nargs="+")
    ask.add_argument("--json", action="store_true", help="print the answer and tool data as JSON")
    web = sub.add_parser("web", help="start the local web interface", parents=after)
    web.add_argument("--port", type=int, default=8765)
    sub.add_parser("doctor", help="show what can be read on this machine", parents=after)
    return parser


def make_assistant(args) -> tuple[Assistant, str]:
    host = DemoHost() if args.demo else Host()
    llm, status = None, "built-in rules"
    if not args.no_llm:
        client = OllamaClient(args.ollama_url, args.model)
        if client.available():
            llm, status = client, f"local model {args.model}"
        else:
            status = "built-in rules (no local model found)"
    return Assistant(Toolbox(host), llm), status


def doctor(assistant: Assistant, status: str) -> int:
    host = assistant.toolbox.host
    print(f"Answer engine: {status}\n\nCommands:")
    for command_id, command in COMMANDS.items():
        path = host.find_binary(command_id)
        print(f"  {command.binary:<12} {path or 'not found (a fallback is used where possible)'}")
    print("\nTools:")
    for name, result in assistant.toolbox.call_many(assistant.toolbox.names()).items():
        state = "ok" if result.ok else "no data"
        print(f"  {name:<22} {state:<8} {result.note}")
    return 0


def chat(assistant: Assistant, status: str) -> int:
    color = sys.stdout.isatty() and "NO_COLOR" not in os.environ
    paint = lambda code, text: f"\033[{code}m{text}\033[0m" if color else text
    session, last = Session(), None
    if assistant.toolbox.host.is_demo:
        print(paint("33", "DEMO MODE: the hardware below is fictional."))
    print(paint("1", "hwqa") + f"  ·  {status}  ·  nothing leaves this computer")
    print("Ask about your hardware, or type /help.\n")
    while True:
        try:
            line = input(paint("36", "you › ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line in ("/quit", "/exit"):
            return 0
        if line == "/help":
            print(CHAT_HELP)
        elif line == "/tools":
            print("\n".join(assistant.toolbox.names()))
        elif line == "/reset":
            session, last = Session(), None
            print("Conversation cleared.")
        elif line == "/raw":
            print(json.dumps([t.to_dict() for t in last.tools], indent=2) if last else "Ask something first.")
        else:
            try:
                last = assistant.ask(line, session)
            except KeyboardInterrupt:  # Ctrl+C cancels a slow model reply, not the chat
                print("\n  cancelled")
                continue
            for paragraph in last.text.split("\n"):
                print(textwrap.fill(paragraph, width=88, initial_indent="  ", subsequent_indent="  "))
            if last.notice:
                print(paint("33", f"  note: {last.notice}"))
            if last.tools:
                print(paint("2", "  checked: " + ", ".join(sorted({t.source for t in last.tools if t.source}))))
            print()


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not args.demo and not sys.platform.startswith("linux"):
        print("hwqa reads Linux interfaces. On this system, try it with --demo.", file=sys.stderr)
        return 2
    if not args.demo and getattr(os, "geteuid", lambda: 1)() == 0:
        print("Warning: don't run hwqa as root. See README for the scoped dmidecode setup.", file=sys.stderr)
    try:
        assistant, status = make_assistant(args)
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2

    if args.command == "doctor":
        return doctor(assistant, status)
    if args.command == "ask":
        answer = assistant.ask(" ".join(args.question), Session())
        print(json.dumps(answer.to_dict(), indent=2) if args.json else answer.text)
        if answer.notice and not args.json:
            print(f"note: {answer.notice}", file=sys.stderr)
        return 0
    if args.command == "web":
        from hwqa.server import serve
        return serve(assistant, status, args.port)
    return chat(assistant, status)
