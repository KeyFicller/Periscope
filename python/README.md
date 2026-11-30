# Periscope — LangGraph 后端

Periscope 是一套图 DSL，背后有两个后端。C++ 把图渲染成 Mermaid，因此有形状、线型、class 和图表枚举。Python 只保留 LangGraph 会执行的部分：`g = graph(State)` 带上状态，`g(函数)` 注册节点（名字默认是函数名），`a >> b` 连边。并行写成 `A >> [B, C] >> D`（汇合，D 只跑一次）。条件边是 `@router` 函数返回节点或 `END`，再跟一个列表：`review >> judge >> [END, act]`。`compile()` 得到真正的 `StateGraph`，检查点、中断和流式执行仍由 LangGraph 负责。

## Install

```bash
pip install -e "./python[dev]"
```

Requires Python 3.11+ and `langgraph` 1.x. Run `examples/plan_act_review.py` (plain functions, no model calls).

## Usage

```python
g = graph(State)
act_n = g(act)

@router
def judge(state):
    return END if state["attempts"] >= 2 else act_n

START >> g(plan) >> act_n >> g(review) >> judge >> [END, act_n]
app = g.compile()  # langgraph CompiledStateGraph
```

`g(fn)` is idempotent and names the node `fn.__name__`. Pass `name=` to override. A plain function on the right of `>>`, or inside a list, is registered and linked. It is never a router. Only a `@router` function followed by a list builds `add_conditional_edges`. The router returns a node object or `END`. A return value that is not in that list raises `PeriscopeError`.

`A >> [B, C]` fans out: an edge to each item. `[B, C] >> D` is a join (`add_edge(["B", "C"], "D")`), so D runs once, including when the branches have different lengths (`A >> [B, C >> C2] >> D`). A list on the left of a node uses the same rule. `END` after a list is one edge per leaf, not a join: `[[D, E], [F, G]] >> END` reaches END from D, E, F, and G. A non-END node after a nested parallel list joins every leaf, same as `[B, C] >> D`.

A node after a conditional list is any-one, not a join. Whichever branch ran continues, so `A >> pick >> [B, C] >> D` still reaches D when only one of B or C runs. `END` in that list is already finished and is not given the extra edge. If every option is `END`, the extra `>>` raises.

Same-length lists pair elementwise. `A >> r0 >> [B, C] >> [r1, r2] >> [[D, E], [F, G]]` sends B through r1 (D or E) and C through r2 (F or G). Without routers, `[B, C] >> [[D, E], [F, G]]` fans B out to D and E, and C out to F and G. `[B, C] >> [D, E]` pairs B>>D and C>>E. Different lengths raise. A router followed by anything except a list raises; a router that never gets its list makes `compile()` raise `DanglingChainError`. A second router immediately after a router raises. A bare dict raises.

`GP_checkpointer(saver)` is forwarded to `compile` via `g >> GP_checkpointer(saver)`. `GP_entry(node)` is `START >> node`; `GP_finish(node)` is `node >> END`. Other `compile(...)` keywords (`interrupt_before`, …) pass through. `START` / `END` are `__start__` / `__end__`. Duplicate node names, `g.access("missing")`, and a link across two graphs raise `PeriscopeError`.

Two plain lists do not meet our `>>` (`[B, C] >> [D, E]` is still a builtin list). Write the chain `A >> [B, C] >> [D, E]`, or put the list on the left of a node, `END`, or `@router`.

## C++ vs Python

Python keeps the LangGraph-relevant subset. It does not accept `NP_shape`, `_class`, `LP_style` (including arrow flags), `GP_type`, `GP_output_format`, `GP_flowchart_direction`, `GP_sequence_show_number`, `GP_date_format`, or sequence / gantt / classDef / note props (`_fill`, `_stroke`, `_color`, `_tick_start`, `_tick_end`, `LP_activate`).

| | C++ (Mermaid) | Python (LangGraph subset) |
| --- | --- | --- |
| Graph value | `graph g;` | `g = graph(State)` |
| Node | `node(g) >> "Start"_name >> …` | `g(fn)` — name defaults to `fn.__name__`, or `g(fn, name="…")` |
| Parallel | one edge per statement | `A >> [B, C]` fans out; `[B, C] >> D` joins so D runs once |
| Conditional | `a >> "Yes"_name >> b` | `@router` returns a node or `END`: `A >> pick >> [B, C]` |
| After a branch | each edge is written on its own | `>> D` joins a parallel list; after a router it is any-one. `>> END` is one edge per leaf |
| Lists of lists | not this model | same-length lists pair elementwise: `[B, C] >> [r1, r2] >> [[D, E], [F, G]]` |
| Create vs link | Rvalue `node(g) >> props` creates; lvalue `node& >>` links | `g(fn)` registers; `>>` links. A bare function is registered and linked |
| Edge label | Mermaid text, plus `LP_style` | No labels. The router returns the destination node. No link style |
| Node body | Shape and class, drawn | the function passed to `g(fn)`. No `NP_shape` or `_class` |
| Graph config | `GP_type`, direction, output format, date format | schema at `graph(State)`; `GP_checkpointer`, `GP_entry`, `GP_finish` |
| Entry / exit | Ordinary nodes | `START` / `END`, compiled to `__start__` / `__end__` |
| Incomplete `>>` | `pending_link` is `[[nodiscard]]`; the destructor aborts | `compile()` raises `DanglingChainError` when a router has no target list |
| Result | `g.to_string()` is Mermaid | `g.compile()` is a `CompiledStateGraph` |
| sequence, gantt, classDef, note | Rendered | Not this backend |

## Tests

```bash
python -m pytest python/tests -q
```
