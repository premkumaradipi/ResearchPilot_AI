# ResearchPilot AI

**Autonomous Research and Report Generation Agent**

## Project Overview

ResearchPilot AI takes a research goal written in plain English, plans the work, searches the live web, does some calculations, recovers from tool failures, and writes a structured report with source links. You can use it from a Streamlit web page or from the command line.

## Problem Statement

Researching a topic means searching, filtering results, comparing sources and writing a summary. This project shows how an AI agent can do that loop on its own with several tools, while staying transparent: it shows its plan first, shows every tool call, and records every error.

## Features

- Accepts a high-level goal and **builds a plan from it** (shown before any tool runs)
- **Three tools:** Web Search (live DuckDuckGo), Calculator (safe, no `eval`), File Writer
- Runs the plan step by step with task statuses: Pending, Running, Retrying, Completed, Failed, Skipped
- Detects failures and **retries up to 2 times**; continues and writes a **partial report** if a task cannot be completed
- **Demo Failure Test:** one deliberate, clearly labeled simulated timeout that the agent recovers from
- Report in JSON and Markdown, with source URLs; snippets, agent summaries and calculations are kept separate
- Per-run log files in `logs/`

## Technology Stack

Python 3.10+, Streamlit (web UI), `ddgs` (DuckDuckGo search), Python `ast`/`json`/`logging`, Pytest. No Docker, no database, no paid API required.

## Architecture Diagram

![Architecture](architecture.png)

- `architecture.png` is the diagram supplied with this project.
- `architecture.mmd` is an editable Mermaid diagram of the code as implemented, including the Streamlit interface.
- Differences to be aware of: the PNG shows the entry point as "CLI Goal Input" only, while the code also provides the Streamlit page (`app.py`). In the code, "Result Validation", "Duplicate Removal" and the Research Result Collector are one function (`collect_results` in `tools.py`), and "Step Tracker" / "Agent State" are the task list and attributes of `ResearchAgent`. No re-planning step exists: a failed task is retried, then skipped, and the report is marked Partial.
- To export the Mermaid file as an image: `npx -p @mermaid-js/mermaid-cli mmdc -i architecture.mmd -o architecture-mermaid.png -s 2`

## Project Folder Structure

```
ResearchPilot-AI/
├── app.py               Streamlit web interface
├── main.py              Command-line interface
├── agent.py             Main Agent Controller + Execution Manager
├── planner.py           Goal Interpreter + Task Planner
├── tools.py             Web Search, Calculator, File Writer, Tool Manager, Result Collector
├── error_handler.py     Retry logic
├── report_generator.py  Findings, summaries, JSON and Markdown report
├── logger_config.py     Logging
├── tests/test_agent.py  Pytest tests
├── scripts/generate_sample_logs.py
├── samples/             3 sample run transcripts (+ their logs and reports)
├── logs/  reports/      Output of real runs
├── architecture.mmd / architecture.png
├── requirements.txt  .env.example  .gitignore  README.md  DESIGN.md
```

## Installation

```bash
cd ResearchPilot-AI
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## How to Run

Web interface:

```bash
streamlit run app.py
```

Command line:

```bash
python main.py "Research the latest developments in cybersecurity and summarize the top three trends."
python main.py "Research quantum computing" --demo-failure
```

## How to Use the Website

1. Type a research goal, or click one of the example goals.
2. (Optional) tick **Enable Demo Failure Test**.
3. Click **Start Research**. An empty goal shows an error.
4. Read the **Execution Plan** (it appears before any tool runs), watch **Live Execution Progress** and **Tool Activity**.
5. Check **Error Recovery** and the **Final Research Report**. Use **Download JSON** or **Download Markdown**.

Reports are also saved in `reports/`, and logs in `logs/`.

## Example Research Goals

- Research the latest developments in Agentic AI, identify the top three important developments, compare them, and generate a report with reliable source links.
- Research the latest developments in cybersecurity and summarize the top three trends.
- Research recent advances in renewable energy storage and compare the top two technologies.

## Tool Descriptions

| Tool | What it does |
|---|---|
| Web Search | Live DuckDuckGo text search. Returns title, URL and snippet. Empty or invalid responses are treated as errors. |
| Calculator | Safe arithmetic (`+ - * / // % **`, parentheses). Parses the expression into a syntax tree and rejects everything else. The agent uses it for source diversity (%) and the average year mentioned in snippets. |
| File Writer | Saves the report as `reports/report_<run id>.json` and `.md`, then re-reads the JSON to check it. |

## Failure Recovery

Every tool call runs through `error_handler.run_with_retry`: 1 attempt + at most 2 retries. Each failure is recorded in the report and the log. Errors that retrying cannot fix (for example an invalid calculator expression) are not retried. After the limit, the task is marked Failed, the agent moves on, and the final status is **Partial** (or **Failed** if no sources were collected at all; a report is still saved).

**Demo Failure Test:** the first tool call raises a `SimulatedTimeoutError` once. It is always labeled `[TEST SIMULATION]`; it is not a real service failure. The next attempt runs the real tool. The sequence shown is: tool call started, simulated timeout detected, error recorded, retry initiated, tool call successful, agent continued. It is deterministic. To try it, tick the checkbox in the website or run `python main.py "..." --demo-failure`.

## Fallback Mode vs. Optional LLM Mode

| | Fallback mode (default) | LLM mode (optional) |
|---|---|---|
| Needs an API key | No | Yes: `RESEARCHPILOT_LLM_API_KEY` (see `.env.example`) |
| Planner | Rule-based | Rule-based (the LLM is not used for planning) |
| Executive summary | Built from search snippets by simple rules | Written by an OpenAI-compatible chat API from the same snippets |
| If the LLM call fails | n/a | The agent logs it and uses the fallback summary |

The report states which mode produced the summary (`summary_mode`). The LLM mode has not been exercised in the build environment (no API key).

## Testing

```bash
pytest -q
```

The tests cover: empty goal validation, planner output, calculator results and rejections, empty search results, retry after failure, retry limit, JSON and Markdown report generation, demo failure recovery, partial reports, and an all-searches-fail run. They use **synthetic test inputs** (fake `example.com` results and fake search functions). These are test fixtures, **not a research dataset**, and are never used by the application. Tests need no internet. The real application always uses live search.

## Sample Output

See `samples/`:

- `sample_1_success.md`: successful run
- `sample_2_simulated_timeout_recovery.md`: simulated timeout, then recovery
- `sample_3_partial_report.md`: one search keeps failing, partial report

**These samples are real runs of the agent code against a synthetic search function** (fake `example.com` results), because the build environment had no live internet or search package. The tool calls, retries, statuses and files are genuine; the search content is placeholder text. Regenerate with live data using `python scripts/generate_sample_logs.py --live`. The corresponding raw logs are in `samples/logs/` and reports in `samples/reports/`.

## Limitations

- Search results depend on DuckDuckGo and may be irrelevant, rate-limited or blocked.
- Sources are not verified; snippets are shown as returned and pages are not opened.
- Summaries and analysis are extractive and shallow in fallback mode.
- The topic extractor handles common English phrasing only.
- Not production-ready: no authentication, no concurrency handling, simple ranking.
- The Streamlit page could not be launched in the environment where this code was written (Streamlit was not installed). It compiles, and the agent behind it is tested, but run it once on your machine before submitting.

## Future Improvements

Better source ranking (domain reputation, freshness), fetching full pages, an LLM planner with re-planning on failure, more tools (news API, PDF reader), and cross-checking claims across sources.
