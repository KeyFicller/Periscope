"""Errors raised by the Periscope LangGraph DSL."""


class PeriscopeError(Exception):
    """Base error for a Periscope graph that cannot be built or routed."""


class DanglingChainError(PeriscopeError):
    """An incomplete `>>` chain (label or link with no destination) reached compile()."""

    def __init__(self, chains: list[str]):
        self.chains = list(chains)
        listing = "\n".join(f"  - {chain}" for chain in self.chains)
        super().__init__(
            "incomplete >> chain — a label or link has no destination "
            "(write `a >> props >> b`, not `a >> props`):\n"
            f"{listing}"
        )


class DuplicateNodeError(PeriscopeError):
    """Two nodes in one graph were given the same OP_name."""


class DuplicatePropertyError(PeriscopeError):
    """A replace-strategy property (OP_name, NP_shape, …) appeared twice in one chain."""


class UnknownNodeError(PeriscopeError):
    """access() was given a name this graph does not contain."""


class UnknownRouteError(PeriscopeError):
    """NP_router returned a label that is not an outgoing conditional edge."""


class GraphMismatchError(PeriscopeError):
    """A link tried to join nodes that live on different graphs."""
