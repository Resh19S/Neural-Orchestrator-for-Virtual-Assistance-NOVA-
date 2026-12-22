import pytest

from nova_linux.agent.loop import AgentLoop, PlannerReply
from nova_linux.browser.goal_risk import check_goal
from nova_linux.browser.handoff import BrowserHandoff, BrowserResult, build_task
from nova_linux.risk import assess
from nova_linux.types import Action, Risk


@pytest.mark.parametrize("goal", [
    "search best FastAPI alternatives and tell me whats new",
    "check the exchange rate for USD to INR",
    "find a book about python",
    "read the comments on this hacker news post",
    "find cheapest flights to Delhi next week",
    "sort results in order of price",
    "check out the new Fedora release notes",
])
def test_read_only_goals_are_safe(goal):
    assert assess(Action("browser_task", {"goal": goal})).risk is Risk.SAFE


@pytest.mark.parametrize("goal,category", [
    ("book a flight to Delhi", "payment"),
    ("buy the cheapest usb hub", "payment"),
    ("log in to github and star the repo", "login"),
    ("check my inbox", "login"),
    ("reply to the last email from my manager", "message"),
    ("post this on reddit", "message"),
    ("cancel my netflix subscription", "account_change"),
    ("fill out the internship form", "submit"),
    ("download the vulkan sdk", "download"),
])
def test_risky_goals_confirm(goal, category):
    assert category in check_goal(goal).categories
    d = assess(Action("browser_task", {"goal": goal}))
    assert d.risk is Risk.CONFIRM and goal in d.reason


def test_planner_can_raise_but_not_lower_risk():
    assert assess(Action("browser_task", {"goal": "find a book", "risky": True})).risk is Risk.CONFIRM
    assert assess(Action("browser_task", {"goal": "buy a book", "risky": False})).risk is Risk.CONFIRM
    assert assess(Action("browser_task", {"goal": ""})).risk is Risk.BLOCK


def test_task_text_forbids_everything_not_allowed():
    task = build_task("buy a usb hub", frozenset({"payment"}))
    assert "spend money" not in task and "sign in" in task and "NEEDS_PERMISSION" in task


class FakeAgent:
    def __init__(self, *results): self.results, self.tasks = list(results), []
    def run(self, task):
        self.tasks.append(task)
        return self.results.pop(0)


def test_result_comes_back_marked_untrusted():
    out = BrowserHandoff(FakeAgent(BrowserResult(True, "Litestar and Robyn")), lambda p: True)(
        Action("browser_task", {"goal": "find FastAPI alternatives"}))
    assert out.ok and "<untrusted_web_result>" in out.detail and "Litestar" in out.detail


def test_mid_task_permission_asks_again_and_reruns_with_it():
    agent = FakeAgent(BrowserResult(True, "NEEDS_PERMISSION: log in to view the price on amazon"),
                      BrowserResult(True, "It costs 899 rupees"))
    asked = []
    out = BrowserHandoff(agent, lambda p: asked.append(p) or True)(
        Action("browser_task", {"goal": "find the price of a usb hub"}))
    assert out.ok and len(asked) == 1 and "log in" in asked[0]
    assert "sign in" in agent.tasks[0] and "sign in" not in agent.tasks[1]


def test_declined_mid_task_permission_stops():
    agent = FakeAgent(BrowserResult(True, "NEEDS_PERMISSION: sign in to gmail"))
    out = BrowserHandoff(agent, lambda p: False)(Action("browser_task", {"goal": "find a recipe"}))
    assert not out.ok and "declined" in out.detail and len(agent.tasks) == 1


def test_agent_that_keeps_asking_is_stopped():
    agent = FakeAgent(*[BrowserResult(True, "NEEDS_PERMISSION: pay with card")] * 5)
    out = BrowserHandoff(agent, lambda p: True, max_reruns=1)(Action("browser_task", {"goal": "find a hub"}))
    assert not out.ok and len(agent.tasks) == 2


def test_crashing_agent_is_a_failed_step():
    class Boom:
        def run(self, task): raise RuntimeError("chromium died")
    out = BrowserHandoff(Boom(), lambda p: True)(Action("browser_task", {"goal": "find a hub"}))
    assert not out.ok and "chromium died" in out.detail


class Script:
    def __init__(self, *r): self.r = list(r)
    def next_step(self, goal, history): return self.r.pop(0) if self.r else PlannerReply(done=True)


def test_risky_goal_is_confirmed_by_the_loop_before_hand_off():
    agent = FakeAgent(BrowserResult(True, "booked"))
    handoff = BrowserHandoff(agent, lambda p: True)
    loop = AgentLoop(Script(PlannerReply(Action("browser_task", {"goal": "book a table for two"}))),
                     handoff, lambda: {}, confirm=lambda p: False)
    assert loop.run("dinner").status == "declined" and agent.tasks == []
