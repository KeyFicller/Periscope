"""Periscope DSL for LangGraph.

Same `>>` spelling as the C++ Mermaid library: `node(g) >> _name(...) >> NP_*`,
`g >> GP_*`, and `a >> b`. `graph.compile()` returns a LangGraph compiled graph.
"""

from periscope.dsl import END, START, graph, node
from periscope.errors import (
    DanglingChainError,
    DuplicateNodeError,
    DuplicatePropertyError,
    GraphMismatchError,
    PeriscopeError,
    UnknownNodeError,
    UnknownRouteError,
)
from periscope.properties import (
    GP_checkpointer,
    GP_date_format,
    GP_entry,
    GP_finish,
    GP_flowchart_direction,
    GP_output_format,
    GP_sequence_show_number,
    GP_state,
    GP_type,
    LP_style,
    NP_action,
    NP_router,
    NP_shape,
    _class,
    _name,
    label,
)

__version__ = "0.1.0"

__all__ = [
    "END",
    "GP_checkpointer",
    "GP_date_format",
    "GP_entry",
    "GP_finish",
    "GP_flowchart_direction",
    "GP_output_format",
    "GP_sequence_show_number",
    "GP_state",
    "GP_type",
    "LP_style",
    "NP_action",
    "NP_router",
    "NP_shape",
    "START",
    "DanglingChainError",
    "DuplicateNodeError",
    "DuplicatePropertyError",
    "GraphMismatchError",
    "PeriscopeError",
    "UnknownNodeError",
    "UnknownRouteError",
    "_class",
    "_name",
    "graph",
    "label",
    "node",
]
