"""ResearchPilot AI - Streamlit web interface.

Run with:  streamlit run app.py
"""

from __future__ import annotations

import streamlit as st

from agent import ResearchAgent, load_env_file
from planner import COMPLETED, FAILED, SKIPPED
from report_generator import report_to_json

load_env_file()

EXAMPLE_GOALS = [
    "Research the latest developments in Agentic AI, identify the top three important developments, "
    "compare them, and generate a report with reliable source links.",
    "Research the latest developments in cybersecurity and summarize the top three trends.",
    "Research recent advances in renewable energy storage and compare the top two technologies.",
]

PROGRESS_LABELS = {
    "understand": "Planning research",
    "search": "Searching the web",
    "collect": "Collecting and validating results",
    "calculate": "Running calculations",
    "analyze": "Analyzing findings",
    "report": "Generating report",
    "save": "Saving report",
}

st.set_page_config(page_title="ResearchPilot AI", page_icon=None, layout="centered")
st.markdown(
    """
    <style>
      .block-container {max-width: 900px; padding-top: 2rem;}
      h1 {margin-bottom: 0;}
      .subtitle {color: #4b5563; font-size: 1.1rem; margin-bottom: 0.5rem;}
      .description {color: #374151; margin-bottom: 1.5rem;}
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------
# Rendering helpers
# --------------------------------------------------------------------------


def render_plan(container, tasks) -> None:
    """Show the plan as a table with the current status of each task."""
    rows = "| Step | Task | Status |\n|---|---|---|\n"
    for task in tasks:
        rows += f"| {task.id} | {task.title} | {task.status} |\n"
    container.markdown(rows)


def render_tool_activity(container, tool_log: list[dict]) -> None:
    """Show real tool inputs, status and results."""
    if not tool_log:
        container.caption("No tools have been called yet.")
        return
    with container.container():
        for entry in tool_log:
            result = entry["result"] or entry["error"] or "-"
            simulated = " (includes a TEST SIMULATION failure)" if entry["simulated_failure"] else ""
            st.markdown(
                f"**Tool:** {entry['tool']}  \n"
                f"**Input:** {entry['input']}  \n"
                f"**Status:** {entry['status']}{simulated} (attempts: {entry['attempts']})  \n"
                f"**Result:** {result}"
            )
            st.divider()


def render_recovery(container, events: list[dict], demo_failure: bool, errors: list[dict]) -> None:
    """Show the failure and recovery sequence from the real event log."""
    shown = {"tool_start", "error_detected", "error_recorded", "retry", "tool_success", "agent_continued", "gave_up"}
    relevant_calls = [e for e in events if e["kind"] in shown]
    if not errors:
        container.info(
            "No tool errors occurred in this run."
            + ("" if demo_failure else " Enable the Demo Failure Test to see error recovery.")
        )
        return
    if demo_failure:
        container.warning(
            "Demo Failure Test was enabled. The first timeout below is a TEST SIMULATION, "
            "not a real service failure."
        )
    # Show events from the first error onward (the recovery sequence).
    first_error = next((i for i, e in enumerate(relevant_calls) if e["kind"] == "error_detected"), None)
    if first_error is None:  # error came from the agent itself, not a tool call
        container.caption(f"{len(errors)} error(s) recorded; see the report for details.")
        return
    start = max(0, first_error - 1)  # include the "Tool call started" that failed
    sequence = relevant_calls[start : start + 8]
    container.code("\n".join(f"[{e['time']}] {e['message']}" for e in sequence), language="text")
    container.caption(f"{len(errors)} error(s) recorded during this run.")


def render_report(report: dict, markdown: str) -> None:
    """Show the final report and the download buttons."""
    st.header("Final Research Report")
    status = report["execution_status"]
    if status == "Completed":
        st.success(f"Completion status: {status}")
    elif status == "Partial":
        st.warning(f"Completion status: {status} (some tasks failed; this is a partial report)")
    else:
        st.error(f"Completion status: {status}")

    st.subheader("Research topic")
    st.write(report["research_topic"])

    st.subheader("Executive summary")
    st.caption(f"{report['executive_summary']['type']} - mode: {report['summary_mode']}")
    st.write(report["executive_summary"]["text"])

    st.subheader("Important findings")
    st.caption("Snippets are text returned by the search engine and are not independently verified.")
    if not report["findings"]:
        st.write("No findings were collected.")
    for f in report["findings"]:
        st.markdown(f"**{f['rank']}. {f['title']}**  \n[{f['url']}]({f['url']})")
        st.markdown(f"- Source snippet: {f['source_snippet'] or 'n/a'}\n- Agent summary: {f['agent_summary']}")

    st.subheader("Source links")
    for s in report["sources"]:
        st.markdown(f"- [{s['title']}]({s['url']})")
    if not report["sources"]:
        st.write("None")

    st.subheader("Calculations")
    for c in report["calculations"]:
        st.markdown(f"- {c['label']}: `{c['expression']}` = **{c['result']}**")
    if not report["calculations"]:
        st.write("No calculations were completed.")

    st.subheader("Analysis")
    for note in report["analysis"]:
        st.markdown(f"- {note}")

    st.subheader("Tool execution summary")
    st.table(
        [
            {"Tool": t["tool"], "Input": t["input"], "Status": t["status"],
             "Attempts": t["attempts"], "Result / Error": t["result"] or t["error"]}
            for t in report["tool_execution_summary"]
        ]
    )

    st.subheader("Error and recovery summary")
    if report["errors"]:
        for e in report["errors"]:
            tag = " (TEST SIMULATION)" if e["simulated"] else ""
            st.markdown(f"- Error{tag} in {e['tool']}, attempt {e['attempt']}: {e['error']}")
    else:
        st.write("No errors occurred.")
    for action in report["recovery_actions"]:
        st.markdown(f"- Recovery: {action['action']}")

    if report["saved_files"]:
        st.caption("Saved on disk: " + ", ".join(report["saved_files"].values()))

    st.subheader("Download")
    left, right = st.columns(2)
    left.download_button(
        "Download JSON", report_to_json(report), file_name=f"report_{report['run_id']}.json",
        mime="application/json", key="dl_json",
    )
    right.download_button(
        "Download Markdown", markdown, file_name=f"report_{report['run_id']}.md",
        mime="text/markdown", key="dl_md",
    )


def render_saved_run(saved: dict) -> None:
    """Re-display a finished run (used after Streamlit reruns, e.g. after a download click)."""
    st.header("Execution Plan")
    render_plan(st.container(), saved["tasks"])
    st.header("Tool Activity")
    render_tool_activity(st.container(), saved["tool_log"])
    st.header("Error Recovery")
    render_recovery(st.container(), saved["events"], saved["demo_failure"], saved["errors"])
    render_report(saved["report"], saved["markdown"])


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------

st.title("ResearchPilot AI")
st.markdown('<div class="subtitle">Autonomous Research and Report Generation Agent</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="description">Enter a research goal. ResearchPilot AI creates a plan, uses tools, '
    "handles errors, and generates a structured research report.</div>",
    unsafe_allow_html=True,
)

if "goal" not in st.session_state:
    st.session_state["goal"] = ""


def use_example(text: str) -> None:
    st.session_state["goal"] = text


st.subheader("Research Goal")
st.text_area(
    "Describe what you want to research",
    key="goal",
    height=120,
    placeholder="Research the latest developments in cybersecurity and summarize the top three trends.",
)
st.caption("Example goals (click to use):")
for index, example in enumerate(EXAMPLE_GOALS):
    st.button(example, key=f"example_{index}", on_click=use_example, args=(example,), use_container_width=True)

demo_failure = st.checkbox(
    "Enable Demo Failure Test",
    help="Simulates one timeout on the first tool call (a TEST SIMULATION) so you can watch the agent retry and recover.",
)
start = st.button("Start Research", type="primary")

if start:
    st.session_state.pop("saved_run", None)
    goal = st.session_state["goal"]
    if not goal.strip():
        st.error("Please enter a research goal before starting.")
        st.stop()

    live_events: list[str] = []
    agent_holder: dict = {}

    st.header("Execution Plan")
    plan_box = st.empty()
    st.header("Live Execution Progress")
    progress = st.progress(0.0, text="Planning research")
    status_box = st.status("Planning research...", expanded=True)
    st.header("Tool Activity")
    tool_box = st.empty()

    def on_event(event: dict) -> None:
        live_events.append(f"[{event['time']}] {event['message']}")
        status_box.write(event["message"])
        agent = agent_holder.get("agent")
        if agent and event["kind"] in ("tool_start", "tool_update", "tool_success"):
            render_tool_activity(tool_box, agent.tool_log)

    def on_task_update(task) -> None:
        agent = agent_holder["agent"]
        render_plan(plan_box, agent.tasks)
        done = sum(1 for t in agent.tasks if t.status in (COMPLETED, FAILED, SKIPPED))
        label = PROGRESS_LABELS.get(task.kind, task.title)
        if task.kind == "save":
            done = max(done, len(agent.tasks) - 1)
        progress.progress(min(done / len(agent.tasks), 1.0), text=label)
        status_box.update(label=f"{label}...", state="running")

    agent = ResearchAgent(goal, demo_failure=demo_failure, on_event=on_event, on_task_update=on_task_update)
    agent_holder["agent"] = agent

    try:
        agent.prepare()  # the plan is created and shown BEFORE any tool runs
    except ValueError as exc:
        status_box.update(label="Goal rejected", state="error")
        st.error(str(exc))
        st.stop()

    render_plan(plan_box, agent.tasks)
    report = agent.execute()
    done_all = sum(1 for t in agent.tasks if t.status in (COMPLETED, FAILED, SKIPPED))
    progress.progress(done_all / len(agent.tasks), text=f"Finished: {agent.status}")
    status_box.update(
        label=f"Finished: {agent.status}",
        state="error" if agent.status == "Failed" else "complete",
        expanded=False,
    )
    render_tool_activity(tool_box, agent.tool_log)

    st.header("Error Recovery")
    render_recovery(st.container(), agent.events, demo_failure, agent.errors)
    render_report(report, agent.markdown)

    st.session_state["saved_run"] = {
        "tasks": agent.tasks, "tool_log": agent.tool_log, "events": agent.events,
        "errors": agent.errors, "demo_failure": demo_failure,
        "report": report, "markdown": agent.markdown,
    }
elif "saved_run" in st.session_state:
    render_saved_run(st.session_state["saved_run"])
