"""Main Agent Controller and Execution Manager.

Workflow (see README for the diagram):
    prepare()  -> validate goal, interpret it, build the visible plan
    execute()  -> run each task in order, track its status, retry failures,
                  and always finish with a (possibly partial) saved report
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import planner
import report_generator as rg
from error_handler import DEFAULT_MAX_RETRIES, RetryOutcome, run_with_retry
from logger_config import close_logger, new_run_id, setup_logger
from planner import COMPLETED, FAILED, PENDING, RETRYING, RUNNING, SKIPPED, Task
from tools import TOOL_LABELS, ToolManager, collect_results, save_report_files

PROJECT_DIR = Path(__file__).resolve().parent
MIN_YEAR = 2015  # years mentioned in snippets that count for the "average year" calculation
MAX_YEARS_IN_EXPRESSION = 40


def load_env_file(path: Path | str = PROJECT_DIR / ".env") -> None:
    """Load KEY=VALUE lines from a .env file into os.environ (existing variables win)."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class ResearchAgent:
    """Coordinates planning, tool use, error recovery and report generation."""

    def __init__(
        self,
        goal: str,
        demo_failure: bool = False,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_delay: float = 1.0,
        results_per_search: int = 5,
        reports_dir: Path | str | None = None,
        logs_dir: Path | str | None = None,
        search_fn: Callable[[str, int], Any] | None = None,
        on_event: Callable[[dict], None] | None = None,
        on_task_update: Callable[[Task], None] | None = None,
    ) -> None:
        self.goal = goal
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.results_per_search = results_per_search
        self.on_event = on_event
        self.on_task_update = on_task_update

        self.run_id = new_run_id()
        self.reports_dir = Path(reports_dir) if reports_dir else PROJECT_DIR / "reports"
        self.logger = setup_logger(self.run_id, logs_dir)
        self.log_path = str(self.logger.log_path)  # type: ignore[attr-defined]
        self.tools = ToolManager(search_fn, demo_failure, self.reports_dir)
        self.demo_failure = demo_failure

        # Agent state (what the agent knows during the run)
        self.interpretation: dict = {}
        self.tasks: list[Task] = []
        self.events: list[dict] = []
        self.tool_log: list[dict] = []
        self.errors: list[dict] = []
        self.recovery_actions: list[dict] = []
        self.raw_results: dict[str, list[dict]] = {}
        self.clean_results: list[dict] = []
        self.collection_stats: dict = {}
        self.calculations: list[dict] = []
        self.findings: list[dict] = []
        self.executive_summary = ""
        self.summary_mode = "fallback"
        self.analysis: list[str] = []
        self.report: dict = {}
        self.markdown = ""
        self.saved_files: dict[str, str] = {}
        self.status = "Not started"

    # ------------------------------------------------------------------
    # Events and status helpers
    # ------------------------------------------------------------------

    def _emit(self, kind: str, message: str, level: str = "info") -> None:
        """Record an event, write it to the log, and notify the UI."""
        event = {"time": datetime.now().strftime("%H:%M:%S"), "kind": kind, "message": message}
        self.events.append(event)
        getattr(self.logger, level)(f"[{kind}] {message}")
        if self.on_event:
            self.on_event(event)

    def _set_status(self, task: Task, status: str, detail: str = "") -> None:
        task.status = status
        task.detail = detail
        level = "error" if status == FAILED else "info"
        self._emit("task_status", f"Task {task.id} {status}: {task.title}" + (f" - {detail}" if detail else ""), level)
        if self.on_task_update:
            self.on_task_update(task)

    # ------------------------------------------------------------------
    # Steps 1-5: validate, interpret, plan
    # ------------------------------------------------------------------

    def prepare(self) -> list[Task]:
        """Validate the goal, interpret it and create the execution plan.

        Raises ValueError for an invalid goal. No tool is called here.
        """
        self._emit("goal_received", f"Goal received: {self.goal!r}")
        try:
            self.interpretation = planner.interpret_goal(self.goal)
        except ValueError as exc:
            self._emit("goal_invalid", f"Goal rejected: {exc}", "warning")
            raise
        self._emit(
            "goal_interpreted",
            f"Topic: {self.interpretation['topic']} | Expected output: {self.interpretation['expected_output']}",
        )
        self.tasks = planner.create_plan(self.interpretation)
        for task in self.tasks:
            self._emit("plan", f"Plan step {task.id}: {task.title}")
        return self.tasks

    # ------------------------------------------------------------------
    # Tool calls with retry and recovery
    # ------------------------------------------------------------------

    def _run_tool(self, task: Task, tool_name: str, note: str = "", **kwargs: Any) -> RetryOutcome:
        """Call a tool through the Tool Manager with retry handling and full logging."""
        label = TOOL_LABELS[tool_name]
        entry = {
            "tool": label,
            "input": (f"{note}: " if note else "") + self.tools.describe_input(tool_name, kwargs),
            "status": "Running",
            "attempts": 0,
            "result": "",
            "error": "",
            "simulated_failure": False,
            "task": task.title,
        }
        self.tool_log.append(entry)

        def on_retry_event(kind: str, message: str) -> None:
            if kind == "retry":
                self._set_status(task, RETRYING, message)
            self._emit(kind, message, "warning" if kind in ("error_detected", "gave_up") else "info")

        outcome = run_with_retry(
            lambda: self.tools.call(tool_name, **kwargs),
            max_retries=self.max_retries,
            retry_delay=self.retry_delay,
            on_event=on_retry_event,
            label=f"{label} - {entry['input']}",
        )

        entry["attempts"] = len(outcome.attempts)
        entry["simulated_failure"] = any(a.get("simulated") for a in outcome.attempts)
        for attempt in outcome.attempts:
            if attempt["status"] == "failed":
                self.errors.append(
                    {
                        "tool": label,
                        "attempt": attempt["attempt"],
                        "error_type": attempt["error_type"],
                        "error": attempt["error"],
                        "simulated": attempt["simulated"],
                    }
                )

        if outcome.success:
            entry["status"] = "Success (after retry)" if outcome.recovered else "Success"
            entry["result"] = self.tools.describe_output(tool_name, outcome.value)
            if outcome.recovered:
                self.recovery_actions.append(
                    {
                        "tool": label,
                        "action": f"{label} succeeded on attempt {len(outcome.attempts)} after "
                        f"{len(outcome.attempts) - 1} failed attempt(s).",
                    }
                )
                self._emit("agent_continued", "Agent continued after successful recovery.")
                task.status = RUNNING  # back from "Retrying"
        else:
            entry["status"] = "Failed"
            entry["error"] = outcome.error
            self.recovery_actions.append(
                {
                    "tool": label,
                    "action": f"{label} failed after {len(outcome.attempts)} attempt(s); "
                    "the agent continued with the remaining tasks.",
                }
            )
            self._emit("agent_continued", f"Agent continued with remaining tasks after {label} failed.", "warning")
        # Let the UI refresh the tool activity panel.
        self._emit("tool_update", f"{label}: {entry['status']}")
        return outcome

    # ------------------------------------------------------------------
    # Steps 6-14: execute the plan
    # ------------------------------------------------------------------

    def execute(self) -> dict:
        """Run every task in order and return the final report."""
        if not self.tasks:
            self.prepare()

        handlers = {
            "understand": self._do_understand,
            "search": self._do_search,
            "collect": self._do_collect,
            "calculate": self._do_calculate,
            "analyze": self._do_analyze,
            "report": self._do_report,
            "save": self._do_save,
        }
        self._emit("execution_started", "Execution started" + (" (Demo Failure Test enabled)" if self.demo_failure else ""))

        for task in self.tasks:
            if task.kind == "save":
                continue  # the save step is handled together with the report step
            self._set_status(task, RUNNING)
            try:
                handlers[task.kind](task)
            except Exception as exc:  # noqa: BLE001 - unexpected bugs are logged, never hidden
                self.errors.append(
                    {"tool": "Agent", "attempt": 1, "error_type": exc.__class__.__name__,
                     "error": str(exc), "simulated": False}
                )
                self.logger.exception("Unexpected error in task %s", task.title)
                self._set_status(task, FAILED, f"Unexpected error: {exc}")

        self.status = self._compute_status()
        self._emit("execution_finished", f"Execution finished with status: {self.status}")
        close_logger(self.logger)
        return self.report

    def _compute_status(self) -> str:
        """Completed = all tasks done, Partial = some failed, Failed = no sources at all."""
        if not self.clean_results:
            return "Failed"
        if any(t.status in (FAILED, SKIPPED) for t in self.tasks):
            return "Partial"
        return "Completed"

    # --- individual tasks ---------------------------------------------

    def _do_understand(self, task: Task) -> None:
        self._set_status(task, COMPLETED, f"Topic: {self.interpretation['topic']}")

    def _do_search(self, task: Task) -> None:
        query = task.params["query"]
        outcome = self._run_tool(task, "web_search", query=query, max_results=self.results_per_search)
        if outcome.success:
            self.raw_results[query] = outcome.value
            self._set_status(task, COMPLETED, f"{len(outcome.value)} results")
        else:
            self._set_status(task, FAILED, outcome.error)

    def _do_collect(self, task: Task) -> None:
        if not self.raw_results:
            self._set_status(task, FAILED, "No search results were available to collect.")
            return
        self.clean_results, self.collection_stats = collect_results(self.raw_results)
        stats = self.collection_stats
        detail = (
            f"{stats['unique']} unique valid sources "
            f"({stats['duplicates']} duplicate URLs removed, {stats['invalid']} invalid skipped)"
        )
        if stats["unique"] == 0:
            self._set_status(task, FAILED, "All results were invalid. " + detail)
        else:
            self._set_status(task, COMPLETED, detail)

    def _do_calculate(self, task: Task) -> None:
        if not self.clean_results:
            self._set_status(task, SKIPPED, "No collected results to calculate on.")
            return

        total = len(self.clean_results)
        domains = len({rg.extract_domain(r["url"]) for r in self.clean_results})
        planned = [("Source diversity (% of sources from different websites)", f"({domains} / {total}) * 100")]

        current_year = datetime.now().year
        years: list[int] = []
        for result in self.clean_results:
            for match in re.findall(r"\b(20\d\d)\b", f"{result['title']} {result['snippet']}"):
                if MIN_YEAR <= int(match) <= current_year:
                    years.append(int(match))
        years = years[:MAX_YEARS_IN_EXPRESSION]
        if years:
            expression = "(" + " + ".join(str(y) for y in years) + f") / {len(years)}"
            planned.append((f"Average year mentioned in titles/snippets ({len(years)} mentions)", expression))

        failures = 0
        for label, expression in planned:
            outcome = self._run_tool(task, "calculator", note=label, expression=expression)
            if outcome.success:
                value = round(outcome.value, 2) if isinstance(outcome.value, float) else outcome.value
                self.calculations.append(
                    {"label": label, "expression": expression, "result": value, "type": "calculation"}
                )
            else:
                failures += 1
        if failures:
            self._set_status(task, FAILED, f"{failures} calculation(s) failed.")
        else:
            self._set_status(task, COMPLETED, f"{len(self.calculations)} calculation(s) completed")

    def _do_analyze(self, task: Task) -> None:
        if not self.clean_results:
            self._set_status(task, SKIPPED, "No collected results to analyze.")
            return
        topic = self.interpretation["topic"]
        self.findings = rg.build_findings(self.clean_results, topic, self.interpretation["top_n"])
        self.analysis = rg.build_analysis(
            self.findings, self.calculations, self.interpretation["wants_comparison"]
        )

        self.summary_mode = "fallback"
        summary = ""
        if rg.llm_configured():
            try:
                summary = rg.llm_summary(topic, self.findings)
                self.summary_mode = "llm"
                self._emit("llm", "Executive summary written by the configured LLM.")
            except Exception as exc:  # noqa: BLE001 - recorded, then fallback is used
                self._emit("llm", f"LLM summary failed ({exc}); using the rule-based fallback summary.", "warning")
                self.summary_mode = "fallback (LLM failed)"
        if not summary:
            summary = rg.fallback_summary(
                topic, self.findings, len(self.clean_results), len(self.raw_results)
            )
        self.executive_summary = summary
        self._set_status(task, COMPLETED, f"{len(self.findings)} findings, summary mode: {self.summary_mode}")

    def _build_report(self) -> dict:
        """Build the report dictionary from the current real state."""
        summary = self.executive_summary or rg.fallback_summary(
            self.interpretation["topic"], [], 0, len(self.raw_results)
        )
        return rg.build_report(
            goal=self.interpretation["goal"],
            topic=self.interpretation["topic"],
            run_id=self.run_id,
            execution_status=self._compute_status(),
            summary_mode=self.summary_mode,
            plan=[t.to_dict() for t in self.tasks],
            executive_summary=summary,
            findings=self.findings,
            calculations=self.calculations,
            analysis=self.analysis or ["No analysis was produced."],
            tool_execution_summary=[dict(e) for e in self.tool_log],
            errors=list(self.errors),
            recovery_actions=list(self.recovery_actions),
            saved_files=self.saved_files,
        )

    def _do_report(self, task: Task) -> None:
        """Generate the report, then save it (the 'save' task) with retry protection."""
        save_task = next(t for t in self.tasks if t.kind == "save")

        # Draft report, so the File Writer has real content to save.
        self.report = self._build_report()
        self.markdown = rg.report_to_markdown(self.report)
        self._set_status(task, COMPLETED, "Report generated")

        self._set_status(save_task, RUNNING)
        outcome = self._run_tool(
            save_task, "file_writer",
            report=self.report, markdown=self.markdown, base_name=f"report_{self.run_id}",
        )
        if outcome.success:
            self.saved_files = outcome.value
            self._set_status(save_task, COMPLETED, ", ".join(self.saved_files.values()))
        else:
            self._set_status(save_task, FAILED, outcome.error)

        # Rebuild with the final task statuses and tool log, so the report is accurate.
        self.report = self._build_report()
        self.markdown = rg.report_to_markdown(self.report)
        if outcome.success:
            try:
                save_report_files(self.report, self.markdown, self.reports_dir, f"report_{self.run_id}")
            except Exception as exc:  # noqa: BLE001 - the first saved version is still on disk
                self._emit("save_update_failed", f"Could not update the saved report with final status: {exc}", "warning")

    def _do_save(self, task: Task) -> None:  # pragma: no cover - handled in _do_report
        raise RuntimeError("The save task is run by the report task.")
