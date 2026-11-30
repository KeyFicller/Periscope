# Periscope — LangGraph 后端

Periscope 是一套图 DSL，背后有两个后端。C++ 把图渲染成 Mermaid，因此有形状、线型、class 和图表枚举。Python 只保留 LangGraph 会执行的部分：`g = graph(State)` 带上状态，`g(函数)` 注册节点（名字默认是函数名），`a >> b` 连边，`节点 >> "标签" >> 下游` 是条件边，路由函数挂在节点上（`g(review, router)` 或 `node >> router`）。`compile()` 得到真正的 `StateGraph`，检查点、中断和流式执行仍由 LangGraph 负责。

## Install

```bash
pip install -e "./python[dev]"
```

Requires Python 3.11+ and `langgraph` 1.x. Run `examples/plan_act_review.py` (plain functions, no model calls).

## Usage

```python
g = graph(State)
START >> g(plan) >> g(act) >> g(review, review_router) >> "pass" >> END
g(review) >> "fail" >> g(act)
app = g.compile()  # langgraph CompiledStateGraph
```

`g(fn)` is idempotent and names the node `fn.__name__`. Pass `name=` to override. `GP_checkpointer(saver)` is forwarded to `compile` via `g >> GP_checkpointer(saver)`. `GP_entry(node)` is `START >> node`; `GP_finish(node)` is `node >> END`. Other `compile(...)` keywords (`interrupt_before`, …) pass through.

A string between two nodes compiles to `add_conditional_edges`. The source node's router — `g(fn, router)` or `node >> router_fn` — receives the state and returns that string. A label the router does not know is raised by LangGraph. A conditional node with no router fails at `compile()`. `START` / `END` are `__start__` / `__end__`.

A `>>` that stops on a string with no destination raises `DanglingChainError` and lists every open chain. Duplicate node names, `g.access("missing")`, and a link across two graphs raise `PeriscopeError`.

## C++ vs Python

Python keeps the LangGraph-relevant subset and the short calling form. It does not accept `NP_shape`, `_class`, `LP_style` (including arrow flags), `GP_type`, `GP_output_format`, `GP_flowchart_direction`, `GP_sequence_show_number`, `GP_date_format`, or sequence / gantt / classDef / note props (`_fill`, `_stroke`, `_color`, `_tick_start`, `_tick_end`, `LP_activate`).

| | C++ (Mermaid) | Python (LangGraph subset) |
| --- | --- | --- |
| Graph value | `graph g;` | `g = graph(State)` |
| Node | `node(g) >> "Start"_name >> …` | `g(fn)` — name defaults to `fn.__name__`, or `g(fn, name="…")` |
| Runtime edge label | `label{"msg"}` | a plain string: `node >> "yes" >> dest` |
| Create vs link | Rvalue `node(g) >> props` creates; lvalue `node& >>` links | `g(fn)` registers; `>>` links |
| Edge label | Mermaid text, plus `LP_style` | Conditional route. `g(fn, router)` or `node >> router` returns the label. No link style |
| Node body | Shape and class, drawn | the function passed to `g(fn)`. No `NP_shape` or `_class` |
| Graph config | `GP_type`, direction, output format, date format | schema at `graph(State)`; `GP_checkpointer`, `GP_entry`, `GP_finish` |
| Entry / exit | Ordinary nodes | `START` / `END`, compiled to `__start__` / `__end__` |
| Incomplete `>>` | `pending_link` is `[[nodiscard]]`; the destructor aborts | `compile()` raises `DanglingChainError` and lists each chain |
| Result | `g.to_string()` is Mermaid | `g.compile()` is a `CompiledStateGraph` |
| sequence, gantt, classDef, note | Rendered | Not this backend |

## Tests

```bash
python -m pytest python/tests -q
```
