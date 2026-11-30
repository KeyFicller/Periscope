"""plan -> act -> review. The first review fails, so act runs again, then passes."""

from typing import TypedDict

from periscope import END, START, graph, router


class State(TypedDict):
    task: str
    plan: str
    draft: str
    notes: list[str]
    attempts: int


def plan(state: State) -> dict:
    return {"plan": f"steps for {state['task']}", "notes": ["planned"], "attempts": 0}


def act(state: State) -> dict:
    attempt = state["attempts"] + 1
    return {
        "draft": f"{state['plan']} / attempt {attempt}",
        "attempts": attempt,
        "notes": [*state["notes"], f"acted:{attempt}"],
    }


def review(state: State) -> dict:
    return {"notes": [*state["notes"], "reviewed"]}


def run(initial: State | None = None) -> State:
    g = graph(State)
    act_n = g(act)

    @router
    def judge(state: State):
        return END if state["attempts"] >= 2 else act_n

    START >> g(plan) >> act_n >> g(review) >> judge >> [END, act_n]
    if initial is None:
        initial = {"task": "ship the dsl", "plan": "", "draft": "", "notes": [], "attempts": 0}
    return g.compile().invoke(initial)


if __name__ == "__main__":
    final = run()
    print(f"draft: {final['draft']}")
    print(f"attempts: {final['attempts']}")
    print(f"notes: {final['notes']}")
