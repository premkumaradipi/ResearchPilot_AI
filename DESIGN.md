# ResearchPilot AI: Design Write-up

## Design Decisions
- **Python + Streamlit:** one language for agent and UI, and a working web page in about 200 lines. It suits a non-technical reviewer and avoids front-end infrastructure.
- **Live web search (DuckDuckGo):** needs no API key and returns current public information with titles, URLs and snippets. There is no bundled dataset.
- **Calculator:** a safe arithmetic evaluator built on Python's `ast` module (no `eval`). The agent uses it on real results: source diversity and the average year mentioned in snippets.
- **File Writer:** saves the report as JSON and Markdown and re-reads the JSON to check it is valid.
- **Modular files:** planner, tools, error handler, report generator, logger and agent are separate, so each can be tested alone.

## Agent Workflow
1. Validate the goal. The **Goal Interpreter** extracts the topic, the number of findings wanted and whether a comparison is requested.
2. The **Task Planner** builds an 8-step plan from that interpretation (the plan differs per goal) and the UI shows it **before** any tool runs.
3. The **Execution Manager** runs tasks in order and tracks Pending / Running / Retrying / Completed / Failed / Skipped.
4. Searches run through the **Tool Manager**. The **Collector** drops invalid items and duplicate URLs. The Calculator then runs on the collected data.
5. Findings are ranked by keyword relevance. The summary is rule-based (extractive) or, optionally, written by an LLM from the same snippets.
6. The report is generated, saved, and shown. It separates source snippets, agent-generated text and calculations.

## Error Handling
Every tool call goes through `run_with_retry`: one attempt plus at most **two retries**, with every failure recorded. Non-recoverable errors (such as an invalid calculator expression) are not retried. If a task still fails, the agent continues and produces a **Partial** report; with no sources at all the status is **Failed**, and a report is still saved.

The **Demo Failure Test** makes the first tool call raise a labeled `SimulatedTimeoutError` exactly once. The retry then runs the real tool. The UI and log show: call started, simulated timeout detected, error recorded, retry initiated, call successful, agent continued. It is deterministic and clearly marked as a simulation.

## Limitations
- Search quality depends on DuckDuckGo. Results can be irrelevant or rate-limited.
- Sources are not verified. Snippets are shown as returned, and the agent never opens the pages.
- The default planner and summarizer are rule-based: they restate snippets and do not reason deeply. The optional LLM only writes the executive summary and is untested without a key.
- The topic extractor handles common English phrasing, not every goal.

## Future Improvements
Source ranking by domain reputation and freshness, fetching full pages for better evidence, an LLM-driven planner with re-planning on failure, more tools (news API, PDF reader), and cross-checking claims across sources.
