"""The seam the synthesis family drives a local agent through (invariant I3).

Two adapters fill it: :class:`~mantis_research.interface.adapters.claude_cli.ClaudeCliAdapter`,
the default, and :class:`~mantis_research.interface.adapters.opencode_cli.OpencodeCliAdapter`,
chosen by the ``MANTIS_LOCAL_AGENT`` setting (ADR-0013). Both take the same per-call options
type, :class:`~mantis_research.interface.adapters.claude_cli.ClaudeCliOptions`, so no stage
changes how it builds a call.

The Protocols live here, beside the options type they name, and not in ``core/``: ``core/``
imports nothing from ``interface/`` (invariant I1 keeps it pure, and the purity check does not
follow imports). The result's members are read-only properties, so the frozen result
dataclasses satisfy them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from pathlib import Path

    from mantis_research.core.retry import FailureKind
    from mantis_research.interface.adapters.claude_cli import ClaudeCliOptions


@runtime_checkable
class AgentTurnResult(Protocol):
    """What a stage reads from one local-agent turn.

    ``session_id`` is the id the stage asked for (or resumed), never the harness's own: the
    stage records it and resumes by it. ``failure_kind`` is the failure's class when the adapter
    knows it (a precondition the same call would hit again), and ``None`` to let the text
    classifier read ``prose_output``.
    """

    @property
    def success(self) -> bool: ...

    @property
    def error(self) -> str | None: ...

    @property
    def prose_output(self) -> str: ...

    @property
    def session_id(self) -> str | None: ...

    @property
    def duration_s(self) -> float: ...

    @property
    def failure_kind(self) -> FailureKind | None: ...


@runtime_checkable
class LocalAgentAdapter(Protocol):
    """A local agent CLI that runs one headless turn per call."""

    @property
    def name(self) -> str: ...

    def preflight(self) -> None:
        """Verify the agent can run here. Raise ``RuntimeError`` naming what is wrong."""
        ...

    async def run(
        self,
        prompt: str,
        options: ClaudeCliOptions,
        transcript_path: Path,
        *,
        dry_run: bool = False,
    ) -> AgentTurnResult:
        """Run one turn; write its transcript at ``transcript_path``."""
        ...
