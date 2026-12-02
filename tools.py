"""Tools used by the agent: Web Search, Calculator and File Writer.

This file also holds the Research Result Collector (validation and duplicate
removal) and the Tool Manager that selects and invokes a tool by name.

Every tool either returns a real result or raises a ToolError.
"""

from __future__ import annotations

import ast
import json
import operator
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------


class ToolError(Exception):
    """Base class for tool failures. `recoverable` tells the retry logic
    whether trying again could help."""

    recoverable = True


class SimulatedTimeoutError(ToolError):
    """Deliberately raised by the demo failure test. NOT a real service failure."""


class EmptyResultsError(ToolError):
    """The search ran but returned no results."""


class SearchError(ToolError):
    """The search failed or returned an invalid response."""


class InvalidExpressionError(ToolError, ValueError):
    """The calculator rejected an expression. Retrying would not help."""

    recoverable = False


class FileWriteError(ToolError):
    """The report could not be written to disk."""


# --------------------------------------------------------------------------
# Calculator tool (safe arithmetic, no eval)
# --------------------------------------------------------------------------

_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
MAX_EXPRESSION_LENGTH = 600
MAX_EXPONENT = 100


def safe_calculate(expression: str) -> float | int:
    """Evaluate a basic arithmetic expression safely.

    Supported: numbers, + - * / // % **, unary +/-, and parentheses.
    Anything else (names, function calls, attributes, strings...) is rejected.
    The expression is parsed into a syntax tree and walked manually, so
    unrestricted eval() is never used.
    """
    if not isinstance(expression, str) or not expression.strip():
        raise InvalidExpressionError("Expression is empty.")
    if len(expression) > MAX_EXPRESSION_LENGTH:
        raise InvalidExpressionError("Expression is too long.")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except SyntaxError as exc:
        raise InvalidExpressionError(f"Invalid syntax: {exc.msg}") from exc

    result = _evaluate_node(tree.body)
    if isinstance(result, complex):
        raise InvalidExpressionError("Result is not a real number.")
    return result


def _evaluate_node(node: ast.AST) -> float | int:
    """Recursively evaluate an allowed syntax-tree node."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        raise InvalidExpressionError("Only numbers are allowed.")

    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        left = _evaluate_node(node.left)
        right = _evaluate_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise InvalidExpressionError("Exponent is too large.")
        try:
            return _BINARY_OPERATORS[type(node.op)](left, right)
        except ZeroDivisionError as exc:
            raise InvalidExpressionError("Division by zero.") from exc
        except OverflowError as exc:
            raise InvalidExpressionError("Number is too large.") from exc

    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        return _UNARY_OPERATORS[type(node.op)](_evaluate_node(node.operand))

    raise InvalidExpressionError(f"Unsupported element: {type(node).__name__}")


# --------------------------------------------------------------------------
# Web search tool (DuckDuckGo)
# --------------------------------------------------------------------------

SearchFunction = Callable[[str, int], Any]


def duckduckgo_search(query: str, max_results: int = 5) -> list[dict]:
    """Run a LIVE DuckDuckGo text search and return the raw result dicts.

    Uses the `ddgs` package (the renamed `duckduckgo_search` package).
    The older package name is tried as a fallback.
    """
    try:
        from ddgs import DDGS  # type: ignore
    except ImportError:
        try:
            from duckduckgo_search import DDGS  # type: ignore
        except ImportError as exc:
            error = SearchError(
                "No DuckDuckGo search package is installed. Run: pip install ddgs"
            )
            error.recoverable = False
            raise error from exc

    try:
        return list(DDGS().text(query, max_results=max_results))
    except Exception as exc:  # network errors, rate limits, library errors
        raise SearchError(f"DuckDuckGo search failed: {exc}") from exc


def normalize_search_results(raw: Any) -> list[dict]:
    """Convert raw search output into a list of {title, url, snippet} dicts.

    Items that are not dictionaries are skipped. A response that is not a list
    is treated as invalid and raises SearchError.
    """
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise SearchError(f"Unexpected search response type: {type(raw).__name__}")

    results = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        results.append(
            {
                "title": str(item.get("title") or "").strip(),
                "url": str(item.get("href") or item.get("url") or "").strip(),
                "snippet": str(item.get("body") or item.get("snippet") or "").strip(),
            }
        )
    return results


def web_search(
    query: str, max_results: int = 5, search_fn: SearchFunction | None = None
) -> list[dict]:
    """Search the web and return a list of {title, url, snippet}.

    `search_fn` can be replaced in unit tests. The real application always uses
    the live DuckDuckGo search. An empty list is returned when nothing is found.
    """
    if not isinstance(query, str) or not query.strip():
        raise SearchError("Search query is empty.")
    search = search_fn or duckduckgo_search
    return normalize_search_results(search(query.strip(), max_results))


# --------------------------------------------------------------------------
# Research Result Collector (validate + remove duplicates)
# --------------------------------------------------------------------------


def normalize_url(url: str) -> str:
    """Make URLs comparable: lowercase host, no 'www.', no fragment or trailing slash."""
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{host}{path}{query}"


def is_valid_result(result: dict) -> bool:
    """A result is valid when it has a title and an http(s) URL."""
    url = result.get("url", "")
    parsed = urlparse(url)
    return bool(result.get("title")) and parsed.scheme in ("http", "https") and bool(parsed.netloc)


def collect_results(batches: dict[str, list[dict]]) -> tuple[list[dict], dict]:
    """Merge results from all searches, drop invalid items and duplicate URLs.

    `batches` maps a search query to its results. Each kept result gets a
    `found_by` list with the queries that returned it.
    Returns (unique_results, stats).
    """
    unique: dict[str, dict] = {}
    stats = {"raw": 0, "invalid": 0, "duplicates": 0, "unique": 0}

    for query, results in batches.items():
        for result in results:
            stats["raw"] += 1
            if not is_valid_result(result):
                stats["invalid"] += 1
                continue
            key = normalize_url(result["url"])
            if key in unique:
                stats["duplicates"] += 1
                if query not in unique[key]["found_by"]:
                    unique[key]["found_by"].append(query)
                continue
            unique[key] = {**result, "found_by": [query]}

    stats["unique"] = len(unique)
    return list(unique.values()), stats


# --------------------------------------------------------------------------
# File Writer tool
# --------------------------------------------------------------------------


def save_report_files(
    report: dict, markdown: str, reports_dir: Path | str, base_name: str
) -> dict[str, str]:
    """Write the report as <base_name>.json and <base_name>.md.

    The JSON file is read back and parsed to confirm it was written correctly.
    Returns the file paths.
    """
    directory = Path(reports_dir)
    json_path = directory / f"{base_name}.json"
    markdown_path = directory / f"{base_name}.md"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        markdown_path.write_text(markdown, encoding="utf-8")
        json.loads(json_path.read_text(encoding="utf-8"))  # verify valid JSON
    except (OSError, ValueError, TypeError) as exc:
        raise FileWriteError(f"Could not save report: {exc}") from exc
    return {"json": str(json_path), "markdown": str(markdown_path)}


# --------------------------------------------------------------------------
# Tool Manager
# --------------------------------------------------------------------------

TOOL_LABELS = {
    "web_search": "Web Search",
    "calculator": "Calculator",
    "file_writer": "File Writer",
}


class ToolManager:
    """Selects and invokes a tool by name.

    When `demo_failure` is True, the very first tool call of the run raises a
    SimulatedTimeoutError exactly once. This is a deterministic test of the
    retry logic and is always labeled as a simulation.
    """

    def __init__(
        self,
        search_fn: SearchFunction | None = None,
        demo_failure: bool = False,
        reports_dir: Path | str = "reports",
    ) -> None:
        self.search_fn = search_fn
        self.demo_failure = demo_failure
        self.reports_dir = Path(reports_dir)
        self._demo_failure_used = False

    def call(self, tool_name: str, **kwargs: Any) -> Any:
        """Run ONE attempt of a tool. Raises ToolError (or another exception) on failure."""
        if self.demo_failure and not self._demo_failure_used:
            self._demo_failure_used = True
            raise SimulatedTimeoutError(
                "[TEST SIMULATION] Simulated timeout injected by 'Enable Demo Failure Test'. "
                "This is not a real service failure."
            )

        if tool_name == "web_search":
            results = web_search(
                kwargs["query"], kwargs.get("max_results", 5), self.search_fn
            )
            if not results:
                raise EmptyResultsError(f"Search returned no results for: {kwargs['query']}")
            return results
        if tool_name == "calculator":
            return safe_calculate(kwargs["expression"])
        if tool_name == "file_writer":
            return save_report_files(
                kwargs["report"], kwargs["markdown"], self.reports_dir, kwargs["base_name"]
            )
        raise ValueError(f"Unknown tool: {tool_name}")

    @staticmethod
    def describe_input(tool_name: str, kwargs: dict) -> str:
        """Short human-readable description of a tool call's input."""
        if tool_name == "web_search":
            return str(kwargs.get("query", ""))
        if tool_name == "calculator":
            text = str(kwargs.get("expression", ""))
            return text if len(text) <= 80 else text[:77] + "..."
        if tool_name == "file_writer":
            return f"Save report '{kwargs.get('base_name', '')}' as JSON and Markdown"
        return str(kwargs)

    @staticmethod
    def describe_output(tool_name: str, value: Any) -> str:
        """Short human-readable description of a tool call's result."""
        if tool_name == "web_search":
            return f"{len(value)} search results collected"
        if tool_name == "calculator":
            return str(round(value, 2) if isinstance(value, float) else value)
        if tool_name == "file_writer":
            return ", ".join(value.values())
        return str(value)
