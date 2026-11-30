# Periscope — LangGraph 后端

Periscope 是一套图 DSL，背后有两个后端。C++ 把图渲染成 Mermaid，因此有形状、线型、class 和图表枚举。Python 只保留 LangGraph 会执行的部分：`g = graph(State)` 带上状态，`g(函数)` 注册节点（名字默认是函数名），`a >> b` 连边，条件边写成 `节点 >> route(router, {"标签": 下游})`。`compile()` 得到真正的 `StateGraph`，检查点、中断和流式执行仍由 LangGraph 负责。

## Install

```bash
pip install -e "./python[dev]"
```

Requires Python 3.11+ and `langgraph` 1.x. Run `examples/plan_act_review.py` (plain functions, no model calls).

## Usage

```python
g = graph(State)
START >> g(plan) >> g(act) >> g(review) >> route(review_router, {"pass": END, "fail": g(act)})
app = g.compile()  # langgraph CompiledStateGraph
```

`g(fn)` is idempotent and names the node `fn.__name__`. Pass `name=` to override. A plain function on the right of `>>` is registered and linked; it is never a router. The router travels with the map, in `route(router, {...})`. `GP_checkpointer(saver)` is forwarded to `compile` via `g >> GP_checkpointer(saver)`. `GP_entry(node)` is `START >> node`; `GP_finish(node)` is `node >> END`. Other `compile(...)` keywords (`interrupt_before`, …) pass through.

`route(router, mapping)` is one `add_conditional_edges` call. The router reads state and returns a key. A key that is not in the map is raised by LangGraph. A bare dict (`node >> {"pass": dest}`) raises immediately, because it has no router. `START` / `END` are `__start__` / `__end__`.

A node written after the branch is broadcast onto every target that can continue:

```python
a >> route(r, {"pass": A, "fail": B}) >> C   # adds A >> C and B >> C
```

`END` is skipped in that broadcast (that branch is already finished). If every branch is `END`, the extra `>>` raises. The same node listed under two keys still produces one continuation edge. A second `route(...)` after a branch raises; branch again from the node. An empty map (`node >> route(router, {})`) is an unfinished chain: `compile()` raises `DanglingChainError` and lists it. A chain written as a map value contributes its first node; the edges already built on that chain stay. `a >> route(...) >> g(c) >> route(...)` branches again from `c` after the broadcast. Duplicate node names, `g.access("missing")`, and a link across two graphs raise `PeriscopeError`.

## C++ vs Python

Python keeps the LangGraph-relevant subset. It does not accept `NP_shape`, `_class`, `LP_style` (including arrow flags), `GP_type`, `GP_output_format`, `GP_flowchart_direction`, `GP_sequence_show_number`, `GP_date_format`, or sequence / gantt / classDef / note props (`_fill`, `_stroke`, `_color`, `_tick_start`, `_tick_end`, `LP_activate`).

| | C++ (Mermaid) | Python (LangGraph subset) |
| --- | --- | --- |
| Graph value | `graph g;` | `g = graph(State)` |
| Node | `node(g) >> "Start"_name >> …` | `g(fn)` — name defaults to `fn.__name__`, or `g(fn, name="…")` |
| Runtime edge label | `label{"msg"}` | `node >> route(router, {"yes": dest, "no": other})` |
| After a branch | each edge is written on its own | `>> C` broadcasts `C` onto every branch that is not `END` |
| Create vs link | Rvalue `node(g) >> props` creates; lvalue `node& >>` links | `g(fn)` registers; `>>` links. A bare function on the right is registered and linked |
| Edge label | Mermaid text, plus `LP_style` | Conditional route. The router is an argument of `route`, not of the node. No link style |
| Node body | Shape and class, drawn | the function passed to `g(fn)`. No `NP_shape` or `_class` |
| Graph config | `GP_type`, direction, output format, date format | schema at `graph(State)`; `GP_checkpointer`, `GP_entry`, `GP_finish` |
| Entry / exit | Ordinary nodes | `START` / `END`, compiled to `__start__` / `__end__` |
| Incomplete `>>` | `pending_link` is `[[nodiscard]]`; the destructor aborts | `compile()` raises `DanglingChainError` for an empty `route(router, {})` |
| Result | `g.to_string()` is Mermaid | `g.compile()` is a `CompiledStateGraph` |
| sequence, gantt, classDef, note | Rendered | Not this backend |

## Tests

```bash
python -m pytest python/tests -q
```
