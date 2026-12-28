"""Behavior tests for the Periscope LangGraph DSL."""

from __future__ import annotations

import importlib.util
import operator
from pathlib import Path
from typing import Annotated, TypedDict

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END as LG_END
from langgraph.graph import START as LG_START
from langgraph.graph import StateGraph

from periscope import (
    END,
    START,
    DanglingChainError,
    GP_checkpointer,
    GP_entry,
    GP_finish,
    PeriscopeError,
    graph,
    router,
)


class Count(TypedDict):
    n: int


class Job(TypedDict):
    tries: int
    need: int
    log: list[str]


class Route(TypedDict):
    route: str
    log: list[str]


class Joined(TypedDict):
    b: int
    c: int
    c2: int
    d: int


class Fan(TypedDict):
    log: Annotated[list[str], operator.add]


def inc(state: Count) -> dict:
    return {"n": state["n"] + 1}


def act(state: Job) -> dict:
    return {"tries": state["tries"] + 1, "log": state["log"] + ["act"]}


def review(state: Job) -> dict:
    return {"log": state["log"] + ["review"]}


def plan(state: Job) -> dict:
    return {"log": state["log"] + ["plan"]}


def _review_loop() -> graph:
    g = graph(Job)
    act_n = g(act)
    review_n = g(review)

    @router
    def judge(state: Job):
        return END if state["tries"] >= state["need"] else act_n

    START >> act_n >> review_n >> judge >> [END, act_n]
    return g


def _edges(app):
    return {(edge.source, edge.target, edge.conditional, edge.data) for edge in app.get_graph().edges}


def test_linear_chain_runs_end_to_end():
    def a(state: Count) -> dict:
        return {"n": state["n"] + 1}

    def b(state: Count) -> dict:
        return {"n": state["n"] + 1}

    def c(state: Count) -> dict:
        return {"n": state["n"] + 1}

    g = graph(Count)
    START >> g(a) >> g(b) >> g(c) >> END
    app = g.compile()
    assert app.invoke({"n": 0}) == {"n": 3}
    assert [next(iter(chunk)) for chunk in app.stream({"n": 0}, stream_mode="updates")] == ["a", "b", "c"]


def test_conditional_routes_both_branches_and_loops():
    app = _review_loop().compile()
    once = app.invoke({"tries": 0, "need": 1, "log": []})
    assert (once["tries"], once["log"]) == (1, ["act", "review"])
    looped = app.invoke({"tries": 0, "need": 3, "log": []})
    assert looped["tries"] == 3
    assert looped["log"] == ["act", "review", "act", "review", "act", "review"]


def test_start_and_end_in_chains():
    g = graph(Count)
    only = g(inc, name="only")
    START >> only >> END
    app = g.compile()
    assert app.invoke({"n": 1}) == {"n": 2}
    edges = {(edge.source, edge.target) for edge in app.get_graph().edges}
    assert {(LG_START, "only"), ("only", LG_END)} <= edges
    with pytest.raises(PeriscopeError, match="END"):
        END >> only


def test_dangling_router_raises_on_compile():
    g = graph(Count)

    def left(state: Count) -> dict:
        return state

    def right(state: Count) -> dict:
        return state

    @router
    def r_left(_state: Count):
        return END

    @router
    def r_right(_state: Count):
        return END

    g(left) >> r_left
    g(right) >> r_right
    with pytest.raises(DanglingChainError) as caught:
        g.compile()
    message = str(caught.value)
    assert "left" in message and "right" in message


def test_duplicate_and_unknown_nodes():
    g = graph(Count)
    g(inc, name="a")
    with pytest.raises(PeriscopeError, match="duplicate node 'a'"):
        g(lambda state: state, name="a")
    with pytest.raises(PeriscopeError, match="missing"):
        g.access("missing")
    other = graph(Count)
    foreign = other(lambda state: state, name="foreign")
    with pytest.raises(PeriscopeError, match="same graph"):
        g.access("a") >> foreign


def test_router_return_not_in_list_raises():
    g = graph(Job)
    step = g(act, name="step")
    other = g(review, name="other")

    @router
    def bad(_state: Job):
        return other

    START >> step >> bad >> [END, step]
    with pytest.raises(PeriscopeError, match="other"):
        g.compile().invoke({"tries": 0, "need": 1, "log": []})


def test_graph_level_props_applied():
    g = graph(Count)
    first = g(lambda state: {"n": state["n"] + 1}, name="a")
    second = g(lambda state: {"n": state["n"] + 1}, name="b")
    first >> second
    saver = MemorySaver()
    g >> GP_checkpointer(saver) >> GP_entry(first) >> GP_finish(second)
    app = g.compile(interrupt_before=["b"])
    assert app.checkpointer is saver
    config = {"configurable": {"thread_id": "counter"}}
    assert app.invoke({"n": 0}, config) == {"n": 1}
    assert app.get_state(config).next == ("b",)
    assert app.invoke(None, config) == {"n": 2}


def test_matches_handwritten_state_graph():
    g = graph(Job)
    act_n = g(act)
    review_n = g(review)

    @router
    def judge(state: Job):
        return END if state["tries"] >= state["need"] else act_n

    START >> g(plan) >> act_n >> review_n >> judge >> [END, act_n]
    manual = StateGraph(Job)
    manual.add_node("plan", plan)
    manual.add_node("act", act)
    manual.add_node("review", review)
    manual.add_edge(LG_START, "plan")
    manual.add_edge("plan", "act")
    manual.add_edge("act", "review")

    def manual_judge(state: Job):
        return LG_END if state["tries"] >= state["need"] else "act"

    manual.add_conditional_edges("review", manual_judge, [LG_END, "act"])
    initial = {"tries": 0, "need": 2, "log": []}
    assert g.compile().invoke(dict(initial)) == manual.compile().invoke(dict(initial))


def test_compiled_get_graph_edges_match_dsl():
    edges = _edges(_review_loop().compile())
    assert edges == {
        (LG_START, "act", False, None),
        ("act", "review", False, None),
        ("review", "act", True, None),
        ("review", LG_END, True, None),
    }


def test_g_fn_is_idempotent_and_uses_function_name():
    g = graph(Count)
    registered = g(inc)
    assert registered.name == "inc"
    assert g(inc) is registered


def test_router_after_router_raises():
    g = graph(Route)

    def step(state: Route) -> dict:
        return state

    @router
    def first(state: Route):
        return END

    @router
    def second(state: Route):
        return END

    with pytest.raises(PeriscopeError, match="router"):
        g(step) >> first >> second


def test_bare_dict_raises():
    g = graph(Job)
    step = g(act, name="step")
    with pytest.raises(PeriscopeError, match="router"):
        START >> step >> {"pass": END, "fail": step}


def test_router_must_be_followed_by_a_list():
    g = graph(Job)
    step = g(act, name="step")

    @router
    def judge(state: Job):
        return END

    with pytest.raises(PeriscopeError, match="list"):
        step >> judge >> END


def test_empty_name_raises():
    g = graph(Count)
    with pytest.raises(PeriscopeError, match="name"):
        g(inc, name="")


def test_parallel_join_runs_destination_once_when_branches_differ():
    def a(state: Joined) -> dict:
        return {}

    def b(state: Joined) -> dict:
        return {"b": 1}

    def c(state: Joined) -> dict:
        return {"c": 1}

    def c2(state: Joined) -> dict:
        return {"c2": 1}

    def d(state: Joined) -> dict:
        return {"d": state["d"] + 1}

    g = graph(Joined)
    START >> g(a) >> [g(b), g(c) >> g(c2)] >> g(d) >> END
    app = g.compile()
    assert app.invoke({"b": 0, "c": 0, "c2": 0, "d": 0}) == {"b": 1, "c": 1, "c2": 1, "d": 1}
    assert _edges(app) == {
        (LG_START, "a", False, None),
        ("a", "b", False, None),
        ("a", "c", False, None),
        ("c", "c2", False, None),
        ("b", "d", False, None),
        ("c2", "d", False, None),
        ("d", LG_END, False, None),
    }


def test_raw_list_on_the_left_joins():
    def b(state: Joined) -> dict:
        return {"b": 1}

    def c(state: Joined) -> dict:
        return {"c": 1}

    def d(state: Joined) -> dict:
        return {"d": state["d"] + 1}

    g = graph(Joined)
    left = g(b)
    right = g(c)
    dest = g(d)
    START >> left
    START >> right
    [left, right] >> dest >> END
    assert g.compile().invoke({"b": 0, "c": 0, "c2": 0, "d": 0})["d"] == 1


def test_conditional_rejoin_is_any_one_not_a_join():
    def choose(state: Route) -> dict:
        return {}

    def branch_b(state: Route) -> dict:
        return {"log": state["log"] + ["B"]}

    def branch_c(state: Route) -> dict:
        return {"log": state["log"] + ["C"]}

    def tail(state: Route) -> dict:
        return {"log": state["log"] + ["D"]}

    g = graph(Route)
    source = g(choose)
    left = g(branch_b)
    right = g(branch_c)
    dest = g(tail)

    @router
    def pick(state: Route):
        return left if state["route"] == "b" else right

    START >> source >> pick >> [left, right] >> dest >> END
    app = g.compile()
    assert app.invoke({"route": "b", "log": []})["log"] == ["B", "D"]
    assert app.invoke({"route": "c", "log": []})["log"] == ["C", "D"]
    assert _edges(app) == {
        (LG_START, "choose", False, None),
        ("choose", "branch_b", True, None),
        ("choose", "branch_c", True, None),
        ("branch_b", "tail", False, None),
        ("branch_c", "tail", False, None),
        ("tail", LG_END, False, None),
    }


def test_conditional_end_is_skipped_and_all_end_raises():
    def choose(state: Route) -> dict:
        return {}

    def branch_b(state: Route) -> dict:
        return {"log": state["log"] + ["B"]}

    def tail(state: Route) -> dict:
        return {"log": state["log"] + ["D"]}

    g = graph(Route)
    source = g(choose)
    left = g(branch_b)
    dest = g(tail)

    @router
    def pick(state: Route):
        return END if state["route"] == "end" else left

    START >> source >> pick >> [END, left] >> dest >> END
    app = g.compile()
    assert app.invoke({"route": "end", "log": []})["log"] == []
    assert app.invoke({"route": "b", "log": []})["log"] == ["B", "D"]

    g2 = graph(Route)

    @router
    def always_end(_state: Route):
        return END

    with pytest.raises(PeriscopeError, match="END"):
        g2(choose) >> always_end >> [END, END] >> g2(tail)


def test_duplicate_conditional_target_adds_one_continuation():
    def choose(state: Route) -> dict:
        return {}

    def branch_b(state: Route) -> dict:
        return {"log": state["log"] + ["B"]}

    def tail(state: Route) -> dict:
        return {"log": state["log"] + ["D"]}

    g = graph(Route)
    source = g(choose)
    left = g(branch_b)
    dest = g(tail)

    @router
    def pick(_state: Route):
        return left

    START >> source >> pick >> [left, left] >> dest >> END
    app = g.compile()
    assert app.invoke({"route": "x", "log": []})["log"] == ["B", "D"]
    edges = {(edge.source, edge.target, edge.conditional) for edge in app.get_graph().edges}
    assert sum(1 for src, dst, conditional in edges if src == "branch_b" and dst == "tail" and not conditional) == 1


def test_list_function_is_registered_and_plain_call_is_a_node():
    def choose(state: Route) -> dict:
        return {}

    def leaf(state: Route) -> dict:
        return {"log": state["log"] + ["leaf"]}

    g = graph(Route)
    source = g(choose)

    @router
    def pick(state: Route):
        return END if state["route"] == "end" else g.access("leaf")

    START >> source >> pick >> [END, leaf] >> END
    assert g.access("leaf").fn is leaf
    assert g.compile().invoke({"route": "go", "log": []})["log"] == ["leaf"]

    g2 = graph(Route)

    def downstream(state: Route) -> dict:
        return {"log": state["log"] + ["down"]}

    start = g2(lambda state: {"log": state["log"] + ["A"]}, name="A")
    START >> start >> downstream >> END
    assert g2.access("downstream").fn is downstream
    app = g2.compile()
    assert app.invoke({"route": "", "log": []})["log"] == ["A", "down"]
    edges = {(edge.source, edge.target, edge.conditional) for edge in app.get_graph().edges}
    assert ("A", "downstream", False) in edges
    assert not any(conditional for _src, _dst, conditional in edges)


def test_router_cannot_be_registered_as_a_node():
    g = graph(Count)

    @router
    def judge(_state: Count):
        return END

    with pytest.raises(PeriscopeError, match="router"):
        g(judge)


def test_elementwise_routers_and_nested_targets():
    class Choice(TypedDict):
        arm: str
        side: str
        log: list[str]

    def stamp(name: str):
        def step(state: Choice) -> dict:
            return {"log": state["log"] + [name]}

        step.__name__ = name
        return step

    g = graph(Choice)
    names = ("A", "B", "C", "D", "E", "F", "G")
    nodes = {name: g(stamp(name)) for name in names}

    @router
    def r0(state: Choice):
        return nodes["B"] if state["arm"] == "b" else nodes["C"]

    @router
    def r1(state: Choice):
        return nodes["D"] if state["side"] == "d" else nodes["E"]

    @router
    def r2(state: Choice):
        return nodes["F"] if state["side"] == "f" else nodes["G"]

    START >> nodes["A"] >> r0 >> [nodes["B"], nodes["C"]] >> [r1, r2] >> [
        [nodes["D"], nodes["E"]],
        [nodes["F"], nodes["G"]],
    ] >> END
    app = g.compile()
    runs = {
        ("b", "d"): ["A", "B", "D"],
        ("b", "e"): ["A", "B", "E"],
        ("c", "f"): ["A", "C", "F"],
        ("c", "g"): ["A", "C", "G"],
    }
    for (arm, side), expected in runs.items():
        assert app.invoke({"arm": arm, "side": side, "log": []})["log"] == expected
    assert _edges(app) == {
        (LG_START, "A", False, None),
        ("A", "B", True, None),
        ("A", "C", True, None),
        ("B", "D", True, None),
        ("B", "E", True, None),
        ("C", "F", True, None),
        ("C", "G", True, None),
        ("D", LG_END, False, None),
        ("E", LG_END, False, None),
        ("F", LG_END, False, None),
        ("G", LG_END, False, None),
    }


def test_nested_parallel_fanout_then_end_is_per_leaf():
    def stamp(name: str):
        def step(_state: Fan) -> dict:
            return {"log": [name]}

        step.__name__ = name
        return step

    g = graph(Fan)
    nodes = {name: g(stamp(name)) for name in ("A", "B", "C", "D", "E", "F", "G")}
    START >> nodes["A"] >> [nodes["B"], nodes["C"]] >> [
        [nodes["D"], nodes["E"]],
        [nodes["F"], nodes["G"]],
    ] >> END
    app = g.compile()
    assert set(app.invoke({"log": []})["log"]) == {"A", "B", "C", "D", "E", "F", "G"}
    assert _edges(app) == {
        (LG_START, "A", False, None),
        ("A", "B", False, None),
        ("A", "C", False, None),
        ("B", "D", False, None),
        ("B", "E", False, None),
        ("C", "F", False, None),
        ("C", "G", False, None),
        ("D", LG_END, False, None),
        ("E", LG_END, False, None),
        ("F", LG_END, False, None),
        ("G", LG_END, False, None),
    }


def test_nested_list_joins_a_scalar_node():
    class Sink(TypedDict):
        log: Annotated[list[str], operator.add]
        n: int

    def stamp(name: str):
        def step(_state: Sink) -> dict:
            return {"log": [name]}

        step.__name__ = name
        return step

    def arrive(state: Sink) -> dict:
        return {"n": state["n"] + 1, "log": ["X"]}

    g = graph(Sink)
    nodes = {name: g(stamp(name)) for name in ("A", "B", "C", "D", "E", "F", "G")}
    dest = g(arrive)
    START >> nodes["A"] >> [nodes["B"], nodes["C"]] >> [
        [nodes["D"], nodes["E"]],
        [nodes["F"], nodes["G"]],
    ] >> dest >> END
    app = g.compile()
    final = app.invoke({"log": [], "n": 0})
    assert final["n"] == 1
    assert set(final["log"]) == {"A", "B", "C", "D", "E", "F", "G", "X"}
    edges = _edges(app)
    for leaf in ("D", "E", "F", "G"):
        assert (leaf, "arrive", False, None) in edges
    assert ("arrive", LG_END, False, None) in edges


def test_raw_nested_list_end_and_join():
    class Sink(TypedDict):
        log: Annotated[list[str], operator.add]
        n: int

    def stamp(name: str):
        def step(_state: Sink) -> dict:
            return {"log": [name]}

        step.__name__ = name
        return step

    def arrive(state: Sink) -> dict:
        return {"n": state["n"] + 1}

    g = graph(Sink)
    nodes = {name: g(stamp(name)) for name in ("D", "E", "F", "G")}
    dest = g(arrive)
    [[nodes["D"], nodes["E"]], [nodes["F"], nodes["G"]]] >> dest >> END
    for leaf in nodes.values():
        START >> leaf
    app = g.compile()
    assert app.invoke({"log": [], "n": 0})["n"] == 1
    assert {edge.source for edge in app.get_graph().edges if edge.target == "arrive"} == {"D", "E", "F", "G"}

    g2 = graph(Sink)
    leaves = {name: g2(stamp(name)) for name in ("D", "E", "F", "G")}
    [[leaves["D"], leaves["E"]], [leaves["F"], leaves["G"]]] >> END
    for leaf in leaves.values():
        START >> leaf
    app2 = g2.compile()
    assert set(app2.invoke({"log": [], "n": 0})["log"]) == {"D", "E", "F", "G"}
    assert {(edge.source, edge.target) for edge in app2.get_graph().edges if edge.target == LG_END} == {
        ("D", LG_END),
        ("E", LG_END),
        ("F", LG_END),
        ("G", LG_END),
    }


def test_flat_list_after_list_is_elementwise():
    def stamp(name: str):
        def step(_state: Fan) -> dict:
            return {"log": [name]}

        step.__name__ = name
        return step

    g = graph(Fan)
    nodes = {name: g(stamp(name)) for name in ("A", "B", "C", "D", "E")}
    START >> nodes["A"] >> [nodes["B"], nodes["C"]] >> [nodes["D"], nodes["E"]] >> END
    app = g.compile()
    # Both arms run, so the log is the parallel union, and the edges are paired.
    assert set(app.invoke({"log": []})["log"]) == {"A", "B", "C", "D", "E"}
    edges = {(edge.source, edge.target) for edge in app.get_graph().edges}
    assert ("B", "D") in edges and ("C", "E") in edges
    assert ("B", "E") not in edges and ("C", "D") not in edges
    with pytest.raises(PeriscopeError, match="length mismatch"):
        nodes["A"] >> [nodes["B"], nodes["C"]] >> [nodes["D"]]


def test_example_plan_act_review():
    path = Path(__file__).resolve().parents[1] / "examples" / "plan_act_review.py"
    spec = importlib.util.spec_from_file_location("plan_act_review", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    final = module.run()
    assert final["attempts"] == 2
    assert final["notes"] == ["planned", "acted:1", "reviewed", "acted:2", "reviewed"]
