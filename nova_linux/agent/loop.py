"""NOVA's own multi-step loop: plan, do ONE step, observe, repeat.

Every step passes the risk check first. The loop never runs more than
`max_steps` steps and stops on a block, a declined confirmation, repeated
failures, or when the planner says it is done.
"""

import logging
from dataclasses import dataclass, field
from typing import Callable, Optional, Protocol

from nova_linux import closeguard
from nova_linux.risk import assess
from nova_linux.types import Action, Risk

logger = logging.getLogger(__name__)


@dataclass
class PlannerReply:
    """What the planner wants next. `action=None` with done=True ends the goal."""

    action: Optional[Action] = None
    done: bool = False
    say: str = ""


@dataclass
class StepResult:
    ok: bool
    detail: str = ""


class Planner(Protocol):
    def next_step(self, goal: str, history: list[dict]) -> PlannerReply: ...


@dataclass
class Outcome:
    status: str            # done | step_limit | blocked | declined | failed | needs_user
    message: str = ""
    steps: list[dict] = field(default_factory=list)


class AgentLoop:
    """Wires planner, executor, observer, journal and confirmation together.

    executor(action) -> StepResult
    observer() -> dict         accessibility-tree summary after each step
    confirm(prompt) -> bool    asks the user (overlay + voice)
    prepare_undo(action)       optional: called before any non-SAFE action
    """

    def __init__(
        self,
        planner: Planner,
        executor: Callable[[Action], StepResult],
        observer: Callable[[], dict],
        confirm: Callable[[str], bool],
        prepare_undo: Optional[Callable[[Action], None]] = None,
        max_steps: int = 8,
        max_failures: int = 2,
    ):
        self.planner, self.executor, self.observer = planner, executor, observer
        self.confirm, self.prepare_undo = confirm, prepare_undo
        self.max_steps, self.max_failures = max_steps, max_failures

    def run(self, goal: str) -> Outcome:
        history: list[dict] = []
        failures = 0
        for i in range(1, self.max_steps + 1):
            reply = self.planner.next_step(goal, history)
            if reply.done or reply.action is None:
                return Outcome("done", reply.say, history)
            action = reply.action

            decision = assess(action)
            if decision.risk is Risk.BLOCK:
                return Outcome("blocked", f"{action.name}: {decision.reason}", history)
            if decision.risk is Risk.CONFIRM and not self.confirm(decision.reason or action.name):
                return Outcome("declined", action.name, history)
            if decision.risk is not Risk.SAFE and self.prepare_undo:
                self.prepare_undo(action)

            result = self.executor(action)
            observation = self.observer()
            history.append({"step": i, "action": action, "ok": result.ok,
                            "detail": result.detail, "observation": observation})

            if decision.guard:
                findings = closeguard.find_unsaved(observation)
                if findings:
                    return Outcome("needs_user",
                                   f"{findings[0].detail}: choose {', '.join(findings[0].buttons) or 'an option'}",
                                   history)
            failures = 0 if result.ok else failures + 1
            if failures >= self.max_failures:
                return Outcome("failed", result.detail, history)
        return Outcome("step_limit", f"stopped after {self.max_steps} steps", history)
