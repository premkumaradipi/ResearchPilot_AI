"""Generate the three sample run transcripts in samples/.

By default the REAL agent code runs against a SYNTHETIC search function (fake
example.com results), because it can be run offline and gives repeatable output.
The transcripts are therefore labeled "synthetic search data".

To produce transcripts from LIVE DuckDuckGo searches instead (needs internet and
`pip install ddgs`):
    python scripts/generate_sample_logs.py --live
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent import ResearchAgent  # noqa: E402
from tools import duckduckgo_search  # noqa: E402

SAMPLES_DIR = ROOT / "samples"
GOAL = "Research the latest developments in Agentic AI, identify the top three important developments, compare them, and generate a report with reliable source links."


def synthetic_search(query: str, max_results: int) -> list[dict]:
    """Fake search results for repeatable offline samples. Not real research data."""
    return [
        {"title": "Synthetic result A about agentic AI (2026)", "href": "https://example.com/synthetic-a",
         "body": "Synthetic snippet A describes agentic AI planning in 2026. It is placeholder text."},
        {"title": "Synthetic result B: agentic AI tool use", "href": "https://example.org/synthetic-b",
         "body": "Synthetic snippet B describes tool use in 2025. It is placeholder text."},
        {"title": f"Synthetic result C for query '{query}'", "href": f"https://example.net/{abs(hash(query)) % 1000}",
         "body": "Synthetic snippet C. It is placeholder text."},
        {"title": "Synthetic result A about agentic AI (2026)", "href": "https://www.example.com/synthetic-a/",
         "body": "Duplicate of A, used to show duplicate removal."},
    ][:max_results]


def outage_for_second_query(query: str, max_results: int) -> list[dict]:
    """Synthetic outage: the second query always fails; the first works."""
    if "comparison" in query or "key trends" in query:
        raise ConnectionError("Synthetic network outage (sample 3 simulation)")
    return synthetic_search(query, max_results)


def live_with_simulated_outage(query: str, max_results: int) -> list[dict]:
    """LIVE search for the first query; the second query fails on purpose (test simulation)."""
    if "comparison" in query or "key trends" in query:
        raise ConnectionError("Simulated network outage (sample 3 TEST SIMULATION, not a real failure)")
    return duckduckgo_search(query, max_results)


def render_transcript(title: str, note: str, agent: ResearchAgent, goal: str, mode_label: str) -> str:
    lines = [f"# {title}", "", f"> **{mode_label}**", f"> {note}", "", "## User goal", "", goal, "", "## Execution plan", ""]
    interp = agent.interpretation
    lines += [f"_Interpreted topic:_ **{interp['topic']}** | _Expected output:_ {interp['expected_output']}", ""]
    lines += [f"{t.id}. {t.title}" for t in agent.tasks]
    lines += ["", "## Execution log (events recorded by the agent)", "", "```"]
    lines += [f"[{e['time']}] {e['message']}" for e in agent.events]
    lines += ["```", "", "## Tool calls and results", "", "| Tool | Input | Status | Attempts | Result / Error |", "|---|---|---|---|---|"]
    for t in agent.tool_log:
        lines.append(f"| {t['tool']} | {t['input']} | {t['status']} | {t['attempts']} | {(t['result'] or t['error']).replace('|', '/')} |")
    lines += ["", "## Error handling", ""]
    if agent.errors:
        for e in agent.errors:
            tag = " (TEST SIMULATION)" if e["simulated"] else ""
            lines.append(f"- Error{tag} in {e['tool']}, attempt {e['attempt']}: {e['error']}")
        lines += [f"- Recovery: {a['action']}" for a in agent.recovery_actions]
    else:
        lines.append("- No errors occurred.")
    report = agent.report
    lines += ["", "## Final report summary", "", f"- **Execution status:** {report['execution_status']}",
              f"- **Findings:** {len(report['findings'])}", f"- **Sources:** {len(report['sources'])}"]
    lines += [f"  - {s['url']}" for s in report["sources"]]
    lines += [f"- **Executive summary:** {report['executive_summary']['text']}", ""]
    files = ", ".join(f"`{Path(p).name}`" for p in agent.saved_files.values())
    lines += [f"_Report files: {files}; run log: `{Path(agent.log_path).name}`_", ""]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="use live DuckDuckGo search instead of synthetic data")
    args = parser.parse_args()

    live = args.live
    mode_label = "LIVE web search run" if live else "SYNTHETIC search data - the real agent code ran, but the search results are fake placeholders"
    note = ("Produced by running scripts/generate_sample_logs.py --live."
            if live else "Produced by running scripts/generate_sample_logs.py. Search results are synthetic (example.com) so the run is repeatable offline; they are not real research findings.")
    mode3 = ("LIVE search for the first query. The second query's failure is a SIMULATED outage (test simulation, not a real failure)"
             if live else mode_label)
    note3 = ("Produced by running scripts/generate_sample_logs.py --live. The simulated outage makes the second search fail on purpose so the partial-report path is shown."
             if live else note)

    scenarios = [
        ("sample_1_success.md", "Sample 1: Successful research execution",
         dict(search_fn=None if live else synthetic_search), mode_label, note),
        ("sample_2_simulated_timeout_recovery.md", "Sample 2: Simulated timeout and successful recovery",
         dict(search_fn=None if live else synthetic_search, demo_failure=True), mode_label, note),
        ("sample_3_partial_report.md", "Sample 3: Tool failures and a partial report",
         dict(search_fn=live_with_simulated_outage if live else outage_for_second_query), mode3, note3),
    ]
    SAMPLES_DIR.mkdir(exist_ok=True)
    for filename, title, options, label, scenario_note in scenarios:
        agent = ResearchAgent(GOAL, reports_dir=SAMPLES_DIR / "reports", logs_dir=SAMPLES_DIR / "logs", retry_delay=0.2, **options)
        agent.prepare()
        agent.execute()
        text = render_transcript(title, scenario_note, agent, GOAL, label)
        (SAMPLES_DIR / filename).write_text(text, encoding="utf-8")
        print(f"{filename}: {agent.status}")


if __name__ == "__main__":
    main()