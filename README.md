# Periscope

Periscope 是一套图 DSL，背后有两个后端。设计主线是一条：用 `>>` 把节点连起来。C++ 里写在目标前面的 `"Yes"_name` 是一条带标签的边；Python 里条件边是 `@router` 返回节点或 `END`，再跟一个列表（`review >> judge >> [END, act]`），并行则是 `A >> [B, C] >> D`。C++20 头文件库负责把这张图渲染成 Mermaid（flowchart、sequence、gantt），因此带有形状、线型、class 和图表枚举。Python 只保留 LangGraph 会执行的部分：`graph(State)` 带上状态，`g(函数)` 注册节点（名字默认是函数名），`a >> b` 连边。`compile()` 得到 `StateGraph`，检查点、中断和流式执行仍然交给 LangGraph。两边不改对方的实现。

C++20 header-only library that builds Mermaid diagrams (flowchart, sequence, gantt) from typed graph objects. The [Python package](python/README.md) compiles the LangGraph-relevant subset of this DSL into a `StateGraph`.

## Example 1 — Flowchart

```cpp
#include "periscope.h"
#include <iostream>

using namespace periscope;

int main() {
    graph _graph;
    _graph >> "Hello"_name
           >> GP_type<>::k_flowchart
           >> GP_output_format<>::k_markdown
           >> GP_flowchart_direction<>::k_top_to_down;

    class_def(_graph) >> "Start"_name >> "#4A90E2"_fill >> "#2E5C8A"_stroke >> "#fff"_color;
    class_def(_graph) >> "Process"_name >> "#F5A623"_fill >> "#C97E1C"_stroke >> "#fff"_color;
    class_def(_graph) >> "Decision"_name >> "#7ED321"_fill >> "#5FA319"_stroke >> "#fff"_color;
    class_def(_graph) >> "End"_name >> "#D0021B"_fill >> "#A00115"_stroke >> "#fff"_color;

    node& start = node(_graph) >> "Start"_name >> NP_shape::k_rectangle >> "Start"_class;
    node& process = node(_graph) >> "Process Data"_name >> NP_shape::k_rectangle >> "Process"_class;
    node& decision = node(_graph) >> "Decision"_name >> NP_shape::k_diamond >> "Decision"_class;
    node& end = node(_graph) >> "End"_name >> NP_shape::k_rectangle >> "End"_class;

    start >> process >> decision >> "Yes"_name >> end;
    decision >> "No"_name >> LP_style::k_dashed >> LP_style::k_arrow_mask >> process;

    std::cout << _graph.to_string() << std::endl;
}
```

```mermaid
---
title: Hello
---
flowchart TD
classDef StartClass fill:#4A90E2,stroke:#2E5C8A,color:#fff
classDef ProcessClass fill:#F5A623,stroke:#C97E1C,color:#fff
classDef DecisionClass fill:#7ED321,stroke:#5FA319,color:#fff
classDef EndClass fill:#D0021B,stroke:#A00115,color:#fff
4@{ shape: rect, label: Start }
5@{ shape: rect, label: Process Data }
6@{ shape: diamond, label: Decision }
7@{ shape: rect, label: End }
4 --> 5
5 --> 6
6 --"Yes"--> 7
6 -."No".-> 5
class 4 StartClass
class 5 ProcessClass
class 6 DecisionClass
class 7 EndClass
```

## Example 2 — Sequence

```cpp
#include "periscope.h"
#include <iostream>

using namespace periscope;

int main() {
    graph seq;
    seq >> GP_type<>::k_sequence
        >> GP_output_format<>::k_markdown
        >> GP_sequence_show_number<>::k_on;

    node& client = node(seq) >> "Client"_name;
    node& server = node(seq) >> "Server"_name;
    node& database = node(seq) >> "Database"_name;

    client >> LP_activate::k_activate >> "Request Data"_name >> server;
    server >> LP_activate::k_activate >> "Query"_name >> database;
    database >> "Result"_name >> server;
    server >> "Response"_name >> client;

    std::cout << seq.to_string() << std::endl;
}
```

```mermaid
sequenceDiagram
autonumber
participant OBJ0 as Client
participant OBJ1 as Server
participant OBJ2 as Database
OBJ0 ->>+ OBJ1 : Request Data
OBJ1 ->>+ OBJ2 : Query
OBJ2 ->> OBJ1 : Result
OBJ1 ->> OBJ0 : Response
```

## Example 3 — Gantt

```cpp
#include "periscope.h"
#include <iostream>

using namespace periscope;

int main() {
    graph _graph;
    _graph >> GP_type<>::k_gantt
           >> GP_output_format<>::k_markdown
           >> GP_date_format<>::k_hour_minute;

    node(_graph) >> "Design"_name >> "9:0"_tick_start >> "12:0"_tick_end;
    node(_graph) >> "Build"_name >> "12:0"_tick_start >> "15:30"_tick_end;
    node(_graph) >> "Test"_name >> "15:30"_tick_start >> "17:0"_tick_end;

    std::cout << _graph.to_string() << std::endl;
}
```

```mermaid
gantt
    dateFormat HH:mm
    Design : 09:00, 12:00
    Build : 12:00, 15:30
    Test : 15:30, 17:00
```

## Python — LangGraph

The package in [`python/`](python/README.md) is the other backend. Install with `pip install -e python`, then build a graph in the same shape as the flowchart example and call `compile()`:

```python
from periscope import END, START, graph, router

g = graph(State)
act_n = g(act)

@router
def judge(state):
    return END if state["attempts"] >= 2 else act_n

START >> g(plan) >> act_n >> g(review) >> judge >> [END, act_n]

app = g.compile()  # langgraph.graph.state.CompiledStateGraph
```

A full plan → act → review loop (pure Python, no model calls) is [`python/examples/plan_act_review.py`](python/examples/plan_act_review.py). `A >> [B, C] >> D` fans out and then joins, so D runs once. `@router` returns a node or `END`; the list after it is `add_conditional_edges`, and a following node is any-one (not a join). `END` after a nested list is one edge per leaf. A node after that same list joins every leaf. Same-length lists pair elementwise. A bare dict raises. `compile()` raises `DanglingChainError` when a router never receives its list.

Python keeps only the subset LangGraph can run. It does not accept Mermaid-only spellings: `NP_shape`, `_class`, `LP_style` (including arrow flags), `GP_type`, `GP_output_format`, `GP_flowchart_direction`, `GP_sequence_show_number`, `GP_date_format`, or sequence / gantt / classDef / note props.

| | C++ (Mermaid) | Python (LangGraph subset) |
| --- | --- | --- |
| Graph value | `graph g;` | `g = graph(State)` |
| Node | `node(g) >> "Start"_name >> …` | `g(fn)` — name defaults to `fn.__name__`, or `g(fn, name="…")` |
| Parallel | one edge per statement | `A >> [B, C]` fans out; `[B, C] >> D` joins so D runs once |
| Conditional | `a >> "Yes"_name >> b` | `@router` returns a node or `END`: `A >> pick >> [B, C]` |
| After a branch | each edge is its own statement | `>> D` joins a parallel list; after a router it is any-one. `>> END` is one edge per leaf |
| Create vs link | Rvalue `node(g) >> props` creates; lvalue `node& >>` links | `g(fn)` registers; `>>` links. A bare function on the right is registered and linked |
| Edge label | Mermaid text, plus `LP_style` | No labels. The router returns the destination node. No link style |
| Node body | Shape and class, drawn | the function passed to `g(fn)`. No `NP_shape` or `_class` |
| Graph config | `GP_type`, direction, output format, date format | schema at `graph(State)`; `GP_checkpointer`, `GP_entry`, `GP_finish` |
| Entry / exit | Ordinary nodes | `START` / `END` → `__start__` / `__end__` |
| Incomplete `>>` | `[[nodiscard]]` pending link; destructor aborts | `compile()` raises `DanglingChainError` when a router has no target list |
| Result | `g.to_string()` | `g.compile()` → `CompiledStateGraph` |
| sequence, gantt, classDef, note | Rendered | Not accepted (`_fill`, `_stroke`, `_color`, `_tick_*`, `LP_activate`) |

## Build

```bash
cmake -S . -B build && cmake --build build
./build/bin/PERISCOPE_SANDBOX
```

In another project (`add_subdirectory` / `FetchContent` / `find_package(Periscope)`):

```cmake
target_link_libraries(your_target PRIVATE Periscope::periscope)
```

`#include "periscope.h"` — linking `Periscope::periscope` pulls in `include/` and C++20.

## API at a glance

| Spell | Meaning |
| --- | --- |
| `Object(graph) >> props…` | create `node` / `note` / `class_def` (assign or discard; bare `Object(g)` aborts) |
| `a >> b >> c` | default edges between consecutive nodes |
| `a >> "Yes"_name >> LP_style::k_dashed >> b` | decorations sit between nodes |
| `graph >> GP_…` | configure (`>>` ≡ `set` on `graph&`) |
| `"…"_name` / `_class` / `_fill` / `_stroke` / `_color` / `_tick_start` / `_tick_end` | short string UDLs → property literals |
| `new_object_at` / `.set<Prop>(…)` / `new_object<link>` | escape hatches; **`link` stays `new_object<link>`** |
| `label{ runtime_string }` | runtime edge/node name (no bare `std::string` on `>>`) |
| `property_literal<NP_subgraph_node>{ a, b }` | vector-of-handle props |

Mermaid under each example is the verbatim `to_string()` body from running that snippet alone.
