"""Adapter from NOVA's BrowserAgent protocol to the browser-use library.

NOT YET RUN against a real install. Written from the browser-use README:
`Agent(task=..., llm=...)`, `await agent.run(max_steps=...)`, then
`history.final_result()` and `history.is_successful()`. Pin the version and
check these names when browser-use is installed.
"""

import asyncio
from typing import Any

from nova_linux.browser.handoff import BrowserResult


class BrowserUseAgent:
    """Runs one goal with browser-use and returns its final answer."""

    def __init__(self, llm: Any, max_steps: int = 25, **agent_kwargs: Any):
        self.llm, self.max_steps, self.agent_kwargs = llm, max_steps, agent_kwargs

    def run(self, task: str) -> BrowserResult:
        from browser_use import Agent  # imported late: heavy, optional dependency

        async def _go():
            agent = Agent(task=task, llm=self.llm, **self.agent_kwargs)
            return await agent.run(max_steps=self.max_steps)

        history = asyncio.run(_go())
        text = history.final_result() or ""
        done = history.is_successful()
        if done is False and "NEEDS_PERMISSION" not in text:
            return BrowserResult(False, text, error=text or "browser-use did not finish the goal")
        return BrowserResult(True, text)
