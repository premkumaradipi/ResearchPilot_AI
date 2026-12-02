"""Error Handler: catches tool failures and retries recoverable ones.

Rules:
  * One initial attempt plus at most `max_retries` retries (default 2).
  * Every failure is recorded, never silently ignored.
  * Non-recoverable errors (for example an invalid calculator expression) are
    not retried.
  * The function never raises; it returns a RetryOutcome so the agent can
    continue with other tasks.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from tools import SimulatedTimeoutError

DEFAULT_MAX_RETRIES = 2

# on_event(kind, message) lets the caller (agent, UI, logger) follow along.
EventCallback = Callable[[str, str], None]


@dataclass
class RetryOutcome:
    """Result of running a tool call with retries."""

    success: bool
    value: Any = None
    error: str = ""
    attempts: list[dict] = field(default_factory=list)

    @property
    def recovered(self) -> bool:
        """True when the call failed at least once and then succeeded."""
        return self.success and len(self.attempts) > 1


def run_with_retry(
    func: Callable[[], Any],
    max_retries: int = DEFAULT_MAX_RETRIES,
    retry_delay: float = 1.0,
    on_event: EventCallback | None = None,
    label: str = "tool call",
) -> RetryOutcome:
    """Run `func`; on failure retry up to `max_retries` more times."""
    emit = on_event or (lambda kind, message: None)
    outcome = RetryOutcome(success=False)
    total_attempts = 1 + max(0, max_retries)

    for attempt in range(1, total_attempts + 1):
        emit("tool_start", f"Tool call started: {label} (attempt {attempt} of {total_attempts})")
        try:
            value = func()
        except Exception as exc:  # noqa: BLE001 - every failure is recorded below
            simulated = isinstance(exc, SimulatedTimeoutError)
            message = str(exc) or exc.__class__.__name__
            outcome.attempts.append(
                {
                    "attempt": attempt,
                    "status": "failed",
                    "error_type": exc.__class__.__name__,
                    "error": message,
                    "simulated": simulated,
                }
            )
            if simulated:
                emit("error_detected", f"Simulated timeout detected (TEST SIMULATION): {message}")
            else:
                emit("error_detected", f"Tool error detected: {exc.__class__.__name__}: {message}")
            emit("error_recorded", f"Error recorded for {label} (attempt {attempt})")

            outcome.error = message
            recoverable = getattr(exc, "recoverable", True)
            if not recoverable:
                emit("gave_up", f"Error is not recoverable, not retrying: {label}")
                return outcome
            if attempt == total_attempts:
                emit("gave_up", f"Retry limit reached ({max_retries} retries), giving up: {label}")
                return outcome

            emit("retry", f"Retry initiated for {label} (retry {attempt} of {max_retries})")
            if retry_delay > 0:
                time.sleep(retry_delay)
            continue

        outcome.attempts.append({"attempt": attempt, "status": "success"})
        outcome.success = True
        outcome.value = value
        outcome.error = ""
        emit("tool_success", f"Tool call successful: {label} (attempt {attempt})")
        return outcome

    return outcome  # not reached, kept for clarity
