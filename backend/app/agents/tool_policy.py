"""Tool-access policy for the agent graph.

The registry already separates the facts; this module makes the *policy*
explicit so the graph has one place to ask "may this actor do this" and
answers default to deny when anything is ambiguous:

1. **Registration** — the tool exists in ``REGISTRY``. Unregistered names
   are rejected before any other check (never silently ignored).
2. **Proposal eligibility** — may the actor *propose* the tool? A read tool
   needs only its own permission; a write tool that requires approval needs
   the permission to raise an approval request, not to run the tool.
   Proposal is bounded to tools the actor's roles actually cover — the LLM
   cannot reclassify a tool by asking for it.
3. **Direct execution** — only enabled, non-approval tools may run without a
   human decision. A disabled write tool is *not* executable, ever: its
   approval request is still valid, its execution waits for an approver.
4. **Approval-required** — the tool's own flag, not the caller's.
5. **Prohibited** — a write tool that requires approval and is disabled is
   the prohibited class: it may be requested, and it runs only through a
   persisted human decision, never from the model's output.

Every answer here is deterministic and takes the *trusted* context, never a
model-supplied one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.agents.context import AgentExecutionContext
from app.core.permissions import Permission
from app.services.tool_registry import REGISTRY, ToolKind, ToolSpec, UnknownToolError, get_tool

#: Permissions a caller may use to *propose* an approval request for a write
#: tool. The execution permission for the tool itself is checked separately
#: (and again at execution time) by the approval engine.
_APPROVAL_REQUEST = Permission.APPROVAL_REQUEST

#: Hard cap on proposals per turn. The LLM may not exceed it; anything above
#: is rejected, not truncated — truncating would hide a malformed output.
MAX_PROPOSALS_PER_TURN = 8

#: Keys that must never appear inside a proposed argument mapping. They are
#: properties of the caller, not of the tool call.
SERVER_CONTROLLED_KEYS = frozenset({"tenant_id", "tenant", "actor_id", "user_id", "approved"})


@dataclass(frozen=True)
class ToolDecision:
    """The verdict for one proposed tool call."""

    tool_name: str
    #: Which lane the call belongs in for this actor.
    lane: Literal["read", "write_approval", "prohibited", "rejected"]
    #: Why, when the lane is not a plain execution.
    reason: str = ""
    #: The tool's own spec, when it is a registered tool.
    spec: ToolSpec | None = None
    #: Server-controlled keys found in the arguments, when present.
    offending_keys: tuple[str, ...] = field(default_factory=tuple)

    @property
    def allowed(self) -> bool:
        return self.lane in ("read", "write_approval")


def propose(spec: ToolSpec, context: AgentExecutionContext) -> ToolDecision:
    """May ``context``'s actor propose ``spec``?

    Proposal is the weaker right: it does not authorise execution. A write
    tool needs the request right, not the execution right; a read tool needs
    its own read right. The decision is the same regardless of the tool's
    ``enabled`` flag — disabling a write tool never disables the *request* for
    it, and never enables direct execution.
    """
    if spec.kind is ToolKind.READ:
        required = spec.permission
    elif spec.requires_approval:
        required = _APPROVAL_REQUEST
    else:
        # A write tool that does not require approval is not part of the agent
        # lane by policy: only the approval workflow executes writes.
        required = _APPROVAL_REQUEST

    if not context.can(required):
        return ToolDecision(
            tool_name=spec.name,
            lane="rejected",
            reason=f"actor lacks permission {required.value} to propose {spec.name}",
            spec=spec,
        )
    if spec.requires_approval:
        return ToolDecision(tool_name=spec.name, lane="write_approval", spec=spec)
    return ToolDecision(tool_name=spec.name, lane="read", spec=spec)


def classify_call(
    tool_name: str,
    arguments: dict | None,
    context: AgentExecutionContext,
) -> ToolDecision:
    """Classify one proposed call end to end.

    Registration is checked first (an unknown tool is a rejection, not an
    ignore), then server-controlled keys (a rejection, not a silent strip),
    then the proposal decision. Everything the LLM supplies is data; the
    lane is set by the registry and the actor's own rights.
    """
    try:
        spec = get_tool(tool_name)
    except UnknownToolError as exc:
        return ToolDecision(
            tool_name=tool_name, lane="rejected", reason=str(exc), spec=None
        )

    offending = tuple(sorted((arguments or {}).keys() & SERVER_CONTROLLED_KEYS))
    if offending:
        return ToolDecision(
            tool_name=spec.name,
            lane="rejected",
            reason=f"arguments set server-controlled keys: {', '.join(offending)}",
            spec=spec,
            offending_keys=offending,
        )

    return propose(spec, context)


def eligible_read_tools(context: AgentExecutionContext) -> list[ToolSpec]:
    """READ tools the actor may propose, for the tool-calling prompt.

    The LLM sees exactly this set and no other; a write tool that requires
    approval is never listed as "call me directly", and a disabled tool is
    listed for proposals only when the actor may request it.
    """
    out: list[ToolSpec] = []
    for spec in REGISTRY.values():
        decision = propose(spec, context)
        if decision.allowed:
            out.append(spec)
    return out


def is_directly_executable(spec: ToolSpec) -> bool:
    """Whether ``spec`` may run without a human decision.

    A tool that requires approval is never directly executable, whether or
    not it is enabled: the approval workflow is the only write lane, and
    "enabled" describes direct dispatch, which such a tool does not have.
    """
    return spec.enabled and not spec.requires_approval and spec.handler is not None


def registry_policy_summary() -> dict:
    """A machine-readable statement of the current policy, for audits."""
    rows = []
    for spec in REGISTRY.values():
        rows.append(
            {
                "name": spec.name,
                "kind": spec.kind.value,
                "enabled": spec.enabled,
                "requires_approval": spec.requires_approval,
                "directly_executable": is_directly_executable(spec),
                "proposal_permission": _APPROVAL_REQUEST.value
                if spec.kind is ToolKind.WRITE
                else spec.permission.value,
            }
        )
    return {"max_proposals_per_turn": MAX_PROPOSALS_PER_TURN, "tools": rows}


__all__ = [
    "MAX_PROPOSALS_PER_TURN",
    "SERVER_CONTROLLED_KEYS",
    "ToolDecision",
    "classify_call",
    "eligible_read_tools",
    "is_directly_executable",
    "propose",
    "registry_policy_summary",
]
