# Periscope — LangGraph 后端

Periscope 是一套图 DSL，背后有两个后端。C++ 把图渲染成 Mermaid，因此有形状、线型、class 和图表枚举。本目录只保留 LangGraph 会执行的那一部分：`node(g) >> _name >> NP_action >> NP_router`、`a >> b`、边上的标签、`START` / `END`，以及 `GP_state` / `GP_checkpointer` / `GP_entry` / `GP_finish`。`compile()` 得到真正的 `StateGraph`，检查点、中断和流式执行仍由 LangGraph 负责。

Python has no user-defined literals and no rvalue/lvalue overload. It also does not accept Mermaid-only properties.

## Install

```bash
pip install -e "./python[dev]"
```

Requires Python 3.11+ and `langgraph` 1.x. Run `examples/plan_act_review.py` (plain functions, no model calls).

## Usage

```python
g = graph()
g >> GP_state(State)

plan_n = node(g) >> _name("plan") >> NP_action(plan)
act_n = node(g) >> _name("act") >> NP_action(act)
review_n = node(g) >> _name("review") >> NP_action(review) >> NP_router(review_router)

START >> plan_n >> act_n >> review_n
review_n >> _name("pass") >> END
review_n >> _name("fail") >> act_n
app = g.compile()  # langgraph CompiledStateGraph
```

`GP_checkpointer(saver)` is forwarded to `compile`. `GP_entry(node)` is `START >> node`; `GP_finish(node)` is `node >> END`. Other `compile(...)` keywords (`interrupt_before`, …) pass through.

A label before the destination (`_name("pass")` or `label("pass")`) compiles to `add_conditional_edges`. LangGraph runs `NP_action`, then `NP_router(state) -> label` on the updated state. A label LangGraph does not know is raised by LangGraph itself. A conditional node with no `NP_router` fails at `compile()`. `START` / `END` are `__start__` / `__end__`.

`node(g) >> _name >> NP_action >> NP_router` is one statement, including a parenthesized chain split across lines. The next statement links, so a later `_name` is a route label, not a rename. A second `_name` in the create statement, or `_name` plus `label` on one edge, raises `PeriscopeError`. So do a duplicate node name, `g.access("missing")`, and a link across two graphs. A `>>` that stops on a label with no destination raises `DanglingChainError` and lists every open chain.

## C++ vs Python

Python keeps the LangGraph-relevant subset. These C++ spellings are not accepted: `NP_shape`, `_class`, `LP_style` (including arrow flags), `GP_type`, `GP_output_format`, `GP_flowchart_direction`, `GP_sequence_show_number`, `GP_date_format`, and the sequence / gantt / classDef / note props (`_fill`, `_stroke`, `_color`, `_tick_start`, `_tick_end`, `LP_activate`).

| | C++ (Mermaid) | Python (LangGraph subset) |
| --- | --- | --- |
| Graph value | `graph g;` | `g = graph()` |
| Name | `"Start"_name` | `_name("Start")` |
| Runtime edge label | `label{"msg"}` | `label("msg")` |
| Create vs link | Rvalue `node(g) >> props` creates; lvalue `node& >>` links | No rvalue overload. `node(g) >> props` is one statement. A later statement links |
| Edge label | Mermaid text, plus `LP_style` | Conditional route key. `NP_router(fn)` reads state and returns the label. No link style |
| Node body | Shape and class, drawn | `NP_action(fn)` runs. No `NP_shape` or `_class` |
| Graph config | `GP_type`, direction, output format, date format | `GP_state`, `GP_checkpointer`, `GP_entry`, `GP_finish` only |
| Entry / exit | Ordinary nodes | `START` / `END`, compiled to `__start__` / `__end__` |
| Incomplete `>>` | `pending_link` is `[[nodiscard]]`; the destructor aborts | `compile()` raises `DanglingChainError` and lists each chain |
| Result | `g.to_string()` is Mermaid | `g.compile()` is a `CompiledStateGraph` |
| sequence, gantt, classDef, note | Rendered | Not this backend |

## Tests

```bash
python -m pytest python/tests -q
```
