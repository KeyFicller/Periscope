# Periscope — LangGraph 后端

Periscope 是一套图 DSL，背后有两个后端。设计主线相同：用 `node(g) >> 属性…` 创建节点，用 `g >> GP_*` 配置整张图（`>>` 就是 set），用 `a >> b >> c` 把节点连起来；写在目标节点前面的名字是这条边的标签。C++ 头文件库把图渲染成 Mermaid。本目录是另一个后端：同一套拼写编译成 LangGraph 的 `StateGraph`，检查点、中断和流式执行仍由 LangGraph 负责。

Python has no user-defined literals and no rvalue/lvalue overload, so a few spellings move. The table below is the whole list.

## Install

```bash
pip install -e "./python[dev]"
```

Requires Python 3.11+ and `langgraph` 1.x. Run `examples/plan_act_review.py` (plain functions, no model calls).

## Usage

```python
g = graph()
g >> _name("plan-act-review") >> GP_state(State)

plan_n = node(g) >> _name("plan") >> NP_shape.k_rectangle >> NP_action(plan)
act_n = node(g) >> _name("act") >> NP_shape.k_rectangle >> NP_action(act)
review_n = node(g) >> _name("review") >> NP_shape.k_diamond >> NP_action(review) >> NP_router(review_router)

START >> plan_n >> act_n >> review_n
review_n >> _name("pass") >> END
review_n >> _name("fail") >> LP_style.k_dashed >> act_n
app = g.compile()  # langgraph CompiledStateGraph
```

`NP_shape`, `_class`, and `LP_style` are kept so a flowchart still reads like C++; LangGraph does not draw them. Mermaid `GP_*` enums (`GP_type.k_flowchart`, …) store on `g.metadata` and do not run. `GP_checkpointer(saver)` is forwarded to `compile`. `GP_entry(node)` is `START >> node`; `GP_finish(node)` is `node >> END`. Other `compile(...)` keywords (`interrupt_before`, …) pass through.

A label before the destination compiles to `add_conditional_edges(source, NP_router, {label: dest})`. LangGraph runs `NP_action`, then `NP_router(state) -> label` on the updated state (a checkpoint restores state, not the action's return value). Any other return is `UnknownRouteError`. Missing `NP_router` fails at `compile()`. `START` / `END` are `__start__` / `__end__`; `END` cannot be a source, and `START` only starts an unconditional edge.

`node(g) >> _name / NP_* / _class` is one statement, including a parenthesized chain split across lines. The next statement links, so a later `_name` is a route label, not a rename. A second `_name` in the create statement, or `_name` plus `label` on one edge, is `DuplicatePropertyError`. Duplicate node names are `DuplicateNodeError`. `g.access("missing")` is `UnknownNodeError`. Cross-graph links are `GraphMismatchError`. A `>>` that stops on a label or `LP_style` with no destination raises `DanglingChainError` from `compile()` and lists every open chain.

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
