# Periscope — LangGraph 后端

Periscope 是一套图 DSL，背后有两个后端。设计主线相同：用 `node(g) >> 属性…` 创建节点，用 `g >> GP_*` 配置整张图（`>>` 就是 set），用 `a >> b >> c` 把节点连起来；写在目标节点前面的名字是这条边的标签。C++ 头文件库把图渲染成 Mermaid。本目录是另一个后端：同一套拼写编译成 LangGraph 的 `StateGraph`，检查点、中断和流式执行仍由 LangGraph 负责。

Python has no user-defined literals and no rvalue/lvalue overload, so a few spellings move. The table below is the whole list.

## Install

```bash
pip install -e "./python[dev]"
```

Requires Python 3.11+ and a recent `langgraph` (1.x).

## Usage

`examples/plan_act_review.py` is a plan → act → review loop. Review returns `"fail"` once, so the dashed edge goes back to act, then `"pass"` ends the graph. Node functions are plain Python — no model calls.

```python
from periscope import (
    END, START, graph, node, _name, label,
    GP_state, NP_action, NP_router, NP_shape, LP_style,
)

g = graph()
g >> _name("plan-act-review") >> GP_state(State)

plan_n = node(g) >> _name("plan") >> NP_shape.k_rectangle >> NP_action(plan)
act_n = node(g) >> _name("act") >> NP_shape.k_rectangle >> NP_action(act)
review_n = node(g) >> _name("review") >> NP_shape.k_diamond >> NP_action(review) >> NP_router(review_router)

START >> plan_n >> act_n >> review_n
review_n >> _name("pass") >> END
review_n >> _name("fail") >> LP_style.k_dashed >> act_n

app = g.compile()          # langgraph CompiledStateGraph
app.invoke({...})
```

`NP_shape`, `_class`, and `LP_style` are accepted so a flowchart still reads like the C++ one. LangGraph does not draw them. Mermaid graph enums (`GP_type.k_flowchart`, `GP_flowchart_direction.k_top_to_down`, …) can be chained on `g` the same way; they are stored on `g.metadata` and do not affect execution.

`g >> GP_checkpointer(saver)` is forwarded to `compile`. `g >> GP_entry(node)` is `START >> node`. `g >> GP_finish(node)` is `node >> END`. Extra `compile(...)` keywords (`interrupt_before`, `interrupt_after`, …) pass through.

## How conditional labels route

A label before the destination — `_name("pass")` or `label("pass")` — compiles to one `add_conditional_edges` on the source. The map is `{label: destination}`.

The route value is `NP_router(fn)`, and `fn(state)` must return one of those labels. LangGraph runs `NP_action` first, then the router on the updated state. It does not hand the action's return value to the path function, and a checkpoint restores state, not a closure. Put the decision in the state (or derive it from the state) inside `NP_router`.

```python
def review(state):
    return {"notes": [*state["notes"], "reviewed"]}

def review_router(state) -> str:
    return "pass" if state["attempts"] >= 2 else "fail"

review_n = node(g) >> _name("review") >> NP_action(review) >> NP_router(review_router)
review_n >> _name("pass") >> END
review_n >> _name("fail") >> act_n
```

If the router returns anything else, `invoke` raises `UnknownRouteError`. A node with conditional edges and no `NP_router` fails at `compile()`.

`START` and `END` are the LangGraph sentinels (`__start__` / `__end__`). `END >> node` is an error. `START` only starts an unconditional edge.

## Dangling chains

C++ gives the incomplete chain `[[nodiscard]]` and aborts in the destructor. Python reports the same mistake at `compile()`: a `>>` that stops on a label or a link style, with no destination, raises `DanglingChainError` and lists every open chain.

```python
review >> _name("pass")          # no destination
act >> LP_style.k_dashed         # no destination
g.compile()                      # DanglingChainError listing both
```

Node properties (`_name`, `NP_action`, `NP_router`, `NP_shape`, `_class`) belong to the `node(g) >> ...` statement, including a parenthesized chain split across lines. The next statement is a link, so this is a conditional edge, not a rename:

```python
review = node(g) >> _name("review") >> NP_action(review) >> NP_router(review_router)
review >> _name("pass") >> END
```

A second `_name` in the create statement is a duplicate `OP_name` (`DuplicatePropertyError`), matching the C++ rule that a replace-strategy property appears once. Two nodes with the same name are `DuplicateNodeError`. `g.access("missing")` is `UnknownNodeError`. Linking nodes from two graphs raises `GraphMismatchError`.

## C++ vs Python

| | C++ (Mermaid) | Python (LangGraph) |
| --- | --- | --- |
| Graph value | `graph g;` | `g = graph()` |
| Name | `"Start"_name` | `_name("Start")` |
| Runtime name | `label{"msg"}` | `label("msg")` |
| Enum | `NP_shape::k_rectangle` | `NP_shape.k_rectangle` |
| Graph config | `g >> GP_type<>::k_flowchart` | `g >> GP_state(State)`, plus `GP_checkpointer` / `GP_entry` / `GP_finish`. Mermaid `GP_*` enums are accepted and stored, not executed |
| Create vs link | Rvalue `node(g) >> props` creates; lvalue `node& >>` links | No rvalue overload. `node(g) >> props` is one statement (parentheses may break the line). A later statement links |
| Edge label | Mermaid text | Conditional route key. `NP_router(fn)` reads state and returns the label |
| Node body | Shape and class, drawn | `NP_action(fn)` runs. `NP_shape` and `_class` are metadata |
| Entry / exit | Ordinary nodes | `START` / `END`, compiled to `__start__` / `__end__` |
| Incomplete `>>` | `pending_link` is `[[nodiscard]]`; the destructor aborts | `compile()` raises `DanglingChainError` and lists each chain |
| Result | `g.to_string()` is Mermaid | `g.compile()` is a `CompiledStateGraph` |
| sequence, gantt, classDef, note | Rendered | Not this backend. `_fill`, `_stroke`, `_color`, `_tick_start`, `_tick_end`, and `LP_activate` stay on the C++ side |

## Tests

```bash
python -m pytest python/tests -q
```
