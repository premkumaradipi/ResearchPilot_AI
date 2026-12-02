"""Unit tests for ResearchPilot AI.

IMPORTANT: all inputs in this file are SYNTHETIC test data (fake titles, example.com
URLs, fake search functions). They are NOT a research dataset and are never used by
the real application. The real application always uses live DuckDuckGo search.
These tests need no internet connection.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import planner
import report_generator as rg
from agent import ResearchAgent
from error_handler import run_with_retry
from tools import (
    EmptyResultsError,
    InvalidExpressionError,
    SimulatedTimeoutError,
    ToolManager,
    collect_results,
    safe_calculate,
    web_search,
)

GOAL = "Research the latest developments in Widget Science, identify the top three, compare them."


def fake_search(query: str, max_results: int):
    """Synthetic search function returning fake ddgs-style results."""
    return [
        {"title": f"Widget Science news 2026 ({query})", "href": "https://example.com/a",
         "body": "Widget Science advanced in 2026. More detail here."},
        {"title": "Widget Science overview", "href": "https://www.example.org/b/",
         "body": "An overview of widgets published in 2025."},
        {"title": "Shared page", "href": "https://example.net/shared",
         "body": "A page returned by every query."},
    ]


def make_agent(tmp_path, **kwargs):
    kwargs.setdefault("search_fn", fake_search)
    return ResearchAgent(
        GOAL, reports_dir=tmp_path / "reports", logs_dir=tmp_path / "logs", retry_delay=0, **kwargs
    )


# 1. Empty goal validation ---------------------------------------------------
@pytest.mark.parametrize("bad_goal", ["", "   ", None, "hi"])
def test_empty_or_short_goal_is_rejected(bad_goal):
    with pytest.raises(ValueError):
        planner.validate_goal(bad_goal)


def test_agent_prepare_rejects_empty_goal(tmp_path):
    agent = ResearchAgent("   ", reports_dir=tmp_path, logs_dir=tmp_path)
    with pytest.raises(ValueError):
        agent.prepare()


# 2. Planner -------------------------------------------------------------------
def test_planner_creates_valid_plan_from_goal():
    info = planner.interpret_goal(GOAL)
    assert info["topic"] == "Widget Science"
    assert info["top_n"] == 3
    assert info["wants_comparison"] is True
    tasks = planner.create_plan(info)
    kinds = [t.kind for t in tasks]
    assert kinds[0] == "understand" and kinds[-1] == "save"
    assert kinds.count("search") == 2
    assert [t.id for t in tasks] == list(range(1, len(tasks) + 1))
    assert all(t.status == planner.PENDING for t in tasks)
    assert any("Widget Science" in t.title for t in tasks)  # plan depends on the goal


def test_plan_changes_with_goal():
    a = planner.create_plan(planner.interpret_goal("Research solar panels and summarize the top five trends."))
    b = planner.create_plan(planner.interpret_goal("Research deep sea mining"))
    assert [t.title for t in a] != [t.title for t in b]


# 3 + 4. Calculator ----------------------------------------------------------------
def test_calculator_correct_results():
    assert safe_calculate("2 + 3 * 4") == 14
    assert safe_calculate("(2025 + 2026) / 2") == 2025.5
    assert safe_calculate("-3 ** 2") == -9
    assert safe_calculate("10 % 4") == 2


@pytest.mark.parametrize(
    "expression",
    ["", "   ", "__import__('os').system('ls')", "open('x')", "abs(-1)", "a + 1", "1 / 0",
     "2 ** 1000", "'text'", "1 +", "[1, 2]", "True + 1"],
)
def test_calculator_rejects_invalid_expressions(expression):
    with pytest.raises(InvalidExpressionError):
        safe_calculate(expression)


# 5. Web search handles empty / invalid results ---------------------------------------
def test_web_search_handles_empty_results():
    assert web_search("anything", search_fn=lambda q, n: []) == []
    assert web_search("anything", search_fn=lambda q, n: None) == []


def test_tool_manager_treats_empty_results_as_failure():
    manager = ToolManager(search_fn=lambda q, n: [])
    with pytest.raises(EmptyResultsError):
        manager.call("web_search", query="x")


def test_web_search_invalid_response_and_items():
    with pytest.raises(Exception):
        web_search("x", search_fn=lambda q, n: "not a list")
    cleaned = web_search("x", search_fn=lambda q, n: ["junk", {"title": "T", "href": "https://e.com", "body": "B"}])
    assert cleaned == [{"title": "T", "url": "https://e.com", "snippet": "B"}]


def test_collector_removes_duplicates_and_invalid():
    batches = {
        "q1": [{"title": "A", "url": "https://example.com/a/", "snippet": "s"},
               {"title": "", "url": "https://example.com/x", "snippet": "s"},
               {"title": "NoUrl", "url": "ftp://bad", "snippet": "s"}],
        "q2": [{"title": "A again", "url": "https://www.example.com/a", "snippet": "s"}],
    }
    results, stats = collect_results(batches)
    assert len(results) == 1
    assert results[0]["found_by"] == ["q1", "q2"]
    assert stats["duplicates"] == 1 and stats["invalid"] == 2


# 6 + 7. Error handler ---------------------------------------------------------------
def test_error_handler_retries_after_failure():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("synthetic failure")
        return "ok"

    outcome = run_with_retry(flaky, max_retries=2, retry_delay=0)
    assert outcome.success and outcome.value == "ok"
    assert outcome.recovered and calls["n"] == 2
    assert outcome.attempts[0]["status"] == "failed"


def test_retry_limit_is_respected():
    calls = {"n": 0}

    def always_fails():
        calls["n"] += 1
        raise ConnectionError("synthetic failure")

    outcome = run_with_retry(always_fails, max_retries=2, retry_delay=0)
    assert not outcome.success
    assert calls["n"] == 3  # 1 initial attempt + 2 retries, never more
    assert len(outcome.attempts) == 3


def test_non_recoverable_error_is_not_retried():
    calls = {"n": 0}

    def bad_expression():
        calls["n"] += 1
        safe_calculate("1 / 0")

    outcome = run_with_retry(bad_expression, max_retries=2, retry_delay=0)
    assert not outcome.success and calls["n"] == 1


# 8 + 9. Report generator -------------------------------------------------------------------
def test_report_generator_creates_valid_json_and_markdown(tmp_path):
    agent = make_agent(tmp_path)
    report = agent.prepare() and agent.execute()
    parsed = json.loads(rg.report_to_json(report))
    for key in ["project", "research_topic", "execution_status", "plan", "findings", "sources",
                "tool_execution_summary", "errors", "recovery_actions", "report_generated_at"]:
        assert key in parsed
    assert parsed["research_topic"] == "Widget Science"
    assert parsed["sources"] and all(s["url"].startswith("http") for s in parsed["sources"])

    markdown = rg.report_to_markdown(report)
    assert markdown.startswith("# Research Report: Widget Science")
    for heading in ["## Executive Summary", "## Important Findings", "## Source Links",
                    "## Tool Execution Summary", "## Errors and Recovery", "## Completion Status"]:
        assert heading in markdown
    assert "https://example.com/a" in markdown


# Full successful run + file writer ---------------------------------------------------------
def test_successful_run_saves_files_and_logs(tmp_path):
    agent = make_agent(tmp_path)
    agent.prepare()
    report = agent.execute()
    assert agent.status == "Completed"
    assert report["execution_status"] == "Completed"
    assert all(t.status == planner.COMPLETED for t in agent.tasks)
    assert Path(agent.saved_files["json"]).is_file() and Path(agent.saved_files["markdown"]).is_file()
    saved = json.loads(Path(agent.saved_files["json"]).read_text(encoding="utf-8"))
    assert saved["execution_status"] == "Completed"  # saved file has the final status
    assert any(c["label"].startswith("Source diversity") for c in saved["calculations"])
    assert Path(agent.log_path).is_file() and Path(agent.log_path).stat().st_size > 0
    assert {t["tool"] for t in saved["tool_execution_summary"]} >= {"Web Search", "Calculator", "File Writer"}


# 10. Demo failure recovery --------------------------------------------------------------------
def test_demo_failure_recovers(tmp_path):
    agent = make_agent(tmp_path, demo_failure=True)
    agent.prepare()
    report = agent.execute()

    assert agent.status == "Completed"
    simulated = [e for e in report["errors"] if e["simulated"]]
    assert len(simulated) == 1  # exactly one simulated failure
    assert "TEST SIMULATION" in simulated[0]["error"]
    assert report["recovery_actions"]
    first_search = report["tool_execution_summary"][0]
    assert first_search["tool"] == "Web Search"
    assert first_search["attempts"] == 2 and first_search["simulated_failure"] is True
    assert first_search["status"] == "Success (after retry)"

    kinds = [e["kind"] for e in agent.events]
    sequence = ["tool_start", "error_detected", "error_recorded", "retry", "tool_start",
                "tool_success", "agent_continued"]
    position = 0
    for kind in kinds:
        if position < len(sequence) and kind == sequence[position]:
            position += 1
    assert position == len(sequence), f"recovery sequence incomplete: {kinds}"


def test_demo_failure_is_repeatable(tmp_path):
    first = make_agent(tmp_path, demo_failure=True)
    first.prepare(); first.execute()
    second = make_agent(tmp_path, demo_failure=True)
    second.prepare(); second.execute()
    assert [e["simulated"] for e in first.errors] == [e["simulated"] for e in second.errors] == [True]


def test_no_demo_failure_means_no_errors(tmp_path):
    agent = make_agent(tmp_path)
    agent.prepare(); agent.execute()
    assert agent.errors == []


# Partial report when some tool calls fail ------------------------------------------------------
def test_partial_report_when_one_search_fails(tmp_path):
    def flaky_search(query, max_results):
        if "key trends" in query or "comparison" in query:
            raise ConnectionError("synthetic outage")
        return fake_search(query, max_results)

    agent = make_agent(tmp_path, search_fn=flaky_search)
    agent.prepare()
    report = agent.execute()
    assert report["execution_status"] == "Partial"
    assert any(t.status == planner.FAILED for t in agent.tasks)
    assert report["findings"]  # still produced findings from the successful search
    failed_search = [t for t in report["tool_execution_summary"] if t["status"] == "Failed"][0]
    assert failed_search["attempts"] == 3
    assert Path(agent.saved_files["json"]).is_file()


def test_report_when_all_searches_fail(tmp_path):
    def broken(query, max_results):
        raise ConnectionError("synthetic outage")

    agent = make_agent(tmp_path, search_fn=broken)
    agent.prepare()
    report = agent.execute()
    assert report["execution_status"] == "Failed"
    assert report["findings"] == [] and report["sources"] == []
    assert "No usable search results" in report["executive_summary"]["text"]
    assert Path(agent.saved_files["json"]).is_file()  # a report is still saved


def test_simulated_timeout_error_type():
    manager = ToolManager(search_fn=fake_search, demo_failure=True)
    with pytest.raises(SimulatedTimeoutError):
        manager.call("web_search", query="x")
    assert manager.call("web_search", query="x")  # second call succeeds
