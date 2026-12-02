"""Command-line entry point for ResearchPilot AI.

Examples:
    python main.py "Research the latest developments in cybersecurity"
    python main.py "Research quantum computing" --demo-failure
"""

from __future__ import annotations

import argparse
import sys

from agent import ResearchAgent, load_env_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ResearchPilot AI - research agent (CLI)")
    parser.add_argument("goal", nargs="?", help="Research goal in plain English")
    parser.add_argument("--demo-failure", action="store_true",
                        help="Simulate one timeout on the first tool call to demonstrate recovery")
    args = parser.parse_args(argv)

    load_env_file()
    goal = args.goal or input("Enter your research goal: ")

    agent = ResearchAgent(
        goal,
        demo_failure=args.demo_failure,
        on_event=lambda e: print(f"[{e['time']}] {e['message']}"),
    )
    try:
        tasks = agent.prepare()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    print("\nExecution plan:")
    for task in tasks:
        print(f"  {task.id}. {task.title}")
    print()

    agent.execute()

    print(f"\nStatus: {agent.status}")
    print(f"Log file: {agent.log_path}")
    for kind, path in agent.saved_files.items():
        print(f"Report ({kind}): {path}")
    return 0 if agent.status != "Failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
