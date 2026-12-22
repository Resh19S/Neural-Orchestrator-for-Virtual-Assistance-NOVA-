from nova_linux.agent.loop import AgentLoop, PlannerReply, StepResult
from nova_linux.types import Action


class Script:
    def __init__(self, *replies): self.replies = list(replies)
    def next_step(self, goal, history):
        return self.replies.pop(0) if self.replies else PlannerReply(done=True)


def make(planner, **kw):
    ran = []
    def ex(a): ran.append(a.name); return StepResult(True)
    loop = AgentLoop(planner, ex, kw.pop("observer", lambda: {"role": "app"}),
                     kw.pop("confirm", lambda p: True), **kw)
    return loop, ran


def test_runs_steps_then_done():
    loop, ran = make(Script(PlannerReply(Action("open_app", {"app": "x"})),
                            PlannerReply(Action("media", {"command": "next"})),
                            PlannerReply(done=True, say="ok")))
    out = loop.run("g")
    assert out.status == "done" and ran == ["open_app", "media"] and len(out.steps) == 2


def test_step_limit():
    loop, ran = make(Script(*[PlannerReply(Action("media", {"command": "next"}))] * 20), max_steps=3)
    assert loop.run("g").status == "step_limit" and len(ran) == 3


def test_blocked_action_never_executes():
    loop, ran = make(Script(PlannerReply(Action("run_shell", {"cmd": "rm -rf ~"}))))
    assert loop.run("g").status == "blocked" and ran == []


def test_declined_confirmation_never_executes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "f.txt").write_text("x")
    loop, ran = make(Script(PlannerReply(Action("delete", {"path": str(tmp_path / "f.txt")}))),
                     confirm=lambda p: False)
    assert loop.run("g").status == "declined" and ran == []


def test_undo_prepared_before_risky_step(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "f.txt").write_text("x")
    order = []
    loop, _ = make(Script(PlannerReply(Action("delete", {"path": str(tmp_path / "f.txt")}))),
                   prepare_undo=lambda a: order.append("undo"))
    loop.executor = lambda a: (order.append("exec"), StepResult(True))[1]
    loop.run("g")
    assert order == ["undo", "exec"]


def test_close_guard_stops_loop_for_user():
    dialog = {"role": "dialog", "name": "Save changes?", "children": [{"role": "push button", "name": "Discard"}]}
    loop, _ = make(Script(PlannerReply(Action("close_app", {"app": "gedit"}))), observer=lambda: dialog)
    out = loop.run("g")
    assert out.status == "needs_user" and "Discard" in out.message


def test_repeated_failures_stop():
    loop = AgentLoop(Script(*[PlannerReply(Action("media", {"command": "next"}))] * 5),
                     lambda a: StepResult(False, "nope"), lambda: {}, lambda p: True, max_failures=2)
    assert loop.run("g").status == "failed"
