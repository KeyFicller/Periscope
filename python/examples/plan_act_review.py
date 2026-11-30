"""plan -> act -> review, looping back to act when review returns "fail".

No model calls: every node is a plain function. The first review fails so the
graph walks act a second time, then passes.

    pip install -e python
    python python/examples/plan_act_review.py
"""

from __future__ import annotations

from typing import TypedDict

from periscope import END, GP_state, LP_style, NP_action, NP_router, NP_shape, START, _name, graph, node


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


def review_router(state: State) -> str:
    # The label on `review >> _name("pass"|"fail") >> ...` is this return value.
    return "pass" if state["attempts"] >= 2 else "fail"


def run(initial: State | None = None) -> State:
    g = graph()
    g >> _name("plan-act-review") >> GP_state(State)

    plan_n = node(g) >> _name("plan") >> NP_shape.k_rectangle >> NP_action(plan)
    act_n = node(g) >> _name("act") >> NP_shape.k_rectangle >> NP_action(act)
    review_n = (
        node(g) >> _name("review") >> NP_shape.k_diamond >> NP_action(review) >> NP_router(review_router)
    )

    START >> plan_n >> act_n >> review_n
    review_n >> _name("pass") >> END
    review_n >> _name("fail") >> LP_style.k_dashed >> act_n

    if initial is None:
        initial = {"task": "ship the dsl", "plan": "", "draft": "", "notes": [], "attempts": 0}
    return g.compile().invoke(initial)


def main() -> None:
    final = run()
    print(f"draft: {final['draft']}")
    print(f"attempts: {final['attempts']}")
    print(f"notes: {final['notes']}")


if __name__ == "__main__":
    main()
