"""Goal Interpreter and Task Planner.

The planner builds the execution plan from the user's goal. It is a rule-based
(fallback) planner, so it works with no API key. The plan changes with the goal:
the topic, the search queries, the number of findings and the optional
comparison step all come from the user's text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Task statuses
PENDING = "Pending"
RUNNING = "Running"
COMPLETED = "Completed"
FAILED = "Failed"
RETRYING = "Retrying"
SKIPPED = "Skipped"

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}
MIN_GOAL_LENGTH = 5
MAX_FINDINGS = 10


@dataclass
class Task:
    """One step of the execution plan."""

    id: int
    kind: str  # understand | search | collect | calculate | analyze | report | save
    title: str
    status: str = PENDING
    detail: str = ""
    params: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"step": self.id, "task": self.title, "status": self.status, "detail": self.detail}


def validate_goal(goal: str | None) -> str:
    """Return the cleaned goal or raise ValueError if it is empty or too short."""
    cleaned = " ".join((goal or "").split())
    if not cleaned:
        raise ValueError("Please enter a research goal.")
    if len(cleaned) < MIN_GOAL_LENGTH:
        raise ValueError("The research goal is too short. Please describe what to research.")
    return cleaned


def extract_topic(goal: str) -> str:
    """Pull the main topic out of a natural-language goal using simple rules."""
    text = " ".join(goal.split())
    # Remove a leading instruction such as "Research ..." or "Please find ..."
    text = re.sub(
        r"^(please\s+)?(can you\s+)?(research|investigate|analy[sz]e|study|explore|"
        r"find out about|find|look up|summari[sz]e|explain)\s+",
        "", text, flags=re.I,
    )
    # Remove "the latest developments in" style openings
    text = re.sub(
        r"^(the\s+)?(latest|recent|current|newest)\s+"
        r"(developments|trends|news|advances|advancements|updates|changes)\s+(in|on|about|of|for)\s+",
        "", text, flags=re.I,
    )
    # Keep only the part before the next instruction ("..., identify the top three ...")
    topic = re.split(
        r",|;|\.\s|\s+(?:and|then)\s+(?:summari[sz]e|identify|compare|generate|list|create|"
        r"write|produce|provide|give|find)\b|\s+(?:identify|compare|generate|summari[sz]e)\b",
        text, maxsplit=1, flags=re.I,
    )[0]
    topic = topic.strip(" .?!")
    if len(topic) < 2:
        topic = goal.strip(" .?!")[:80]
    return topic


def interpret_goal(goal: str) -> dict:
    """Goal Interpreter: extract the topic and the expected output."""
    goal = validate_goal(goal)
    lowered = goal.lower()
    topic = extract_topic(goal)

    top_n = 3
    match = re.search(r"top\s+(\d+|" + "|".join(NUMBER_WORDS) + r")\b", lowered)
    if match:
        value = match.group(1)
        top_n = int(value) if value.isdigit() else NUMBER_WORDS[value]
    top_n = max(1, min(top_n, MAX_FINDINGS))

    wants_latest = bool(re.search(r"\b(latest|recent|current|newest|new|today)\b", lowered))
    wants_comparison = "compar" in lowered

    expected = [f"Structured report with the top {top_n} findings", "source links"]
    if wants_comparison:
        expected.insert(1, "comparison of the findings")

    return {
        "goal": goal,
        "topic": topic,
        "top_n": top_n,
        "wants_latest": wants_latest,
        "wants_comparison": wants_comparison,
        "expected_output": ", ".join(expected),
    }


def build_queries(interpretation: dict) -> list[str]:
    """Create the web search queries for the topic."""
    topic = interpretation["topic"]
    first = f"{topic} latest developments" if interpretation["wants_latest"] else f"{topic} overview"
    second = f"{topic} comparison" if interpretation["wants_comparison"] else f"{topic} key trends"
    return [first, second]


def create_plan(interpretation: dict) -> list[Task]:
    """Task Planner: turn the interpreted goal into an ordered list of tasks."""
    topic = interpretation["topic"]
    tasks: list[Task] = [Task(0, "understand", f"Understand the research topic: {topic}")]

    for query in build_queries(interpretation):
        tasks.append(Task(0, "search", f"Search the web for: {query}", params={"query": query}))

    tasks.append(Task(0, "collect", "Collect and validate the search results (remove duplicates)"))
    tasks.append(Task(0, "calculate", "Run calculations on the collected results (source diversity, years mentioned)"))

    analyze_title = f"Analyze and summarize the top {interpretation['top_n']} findings"
    if interpretation["wants_comparison"]:
        analyze_title += " and compare them"
    tasks.append(Task(0, "analyze", analyze_title))
    tasks.append(Task(0, "report", "Generate the structured research report"))
    tasks.append(Task(0, "save", "Save the report as JSON and Markdown"))

    for number, task in enumerate(tasks, start=1):
        task.id = number
    return tasks
