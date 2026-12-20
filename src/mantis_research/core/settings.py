"""Application settings — env-driven, validated by pydantic-settings.

Settings are loaded from environment variables with optional ``.env`` file
support. Secrets use ``SecretStr`` so they don't accidentally leak into
log output.

Usage::

    from mantis_research.core.settings import settings
    api_key = settings.OPENROUTER_API_KEY.get_secret_value()
"""

from __future__ import annotations

from typing import Literal

# SecretStr must be imported at runtime (not in TYPE_CHECKING) because
# pydantic-settings introspects the annotation at __init__ time.
from pydantic import SecretStr  # noqa: TC002 — runtime use, not just typing
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process-wide configuration loaded from env / .env."""

    # OpenRouter
    OPENROUTER_API_KEY: SecretStr | None = None
    OPENROUTER_BASE_URL: str = 'https://openrouter.ai/api/v1'
    MANTIS_HTTP_REFERER: str = 'https://github.com/grimaldost/mantis-research'
    MANTIS_APP_TITLE: str = 'mantis-research'

    # Logging
    LOG_LEVEL: str = 'INFO'
    LOG_FORCE_JSON: bool = False

    # Interface gating — comma-separated list of stage names that are
    # disabled at the CLI dispatch level. Used to enforce e.g. "no Gemini
    # subscription, the OAuth CLI is not available on this machine" by
    # setting DISABLED_STAGES=gemini. The CLI will then fail-fast
    # with a helpful pointer when a user tries `mantis run gemini`.
    #
    # Valid stage names match the keys of STAGE_REGISTRY in
    # interface/cli/dispatch.py: claude, gemini, openrouter, synthesis,
    # journal-passes, falsification, evaluation, claude-prior.
    DISABLED_STAGES: str = ''

    # Data root — where runs write outputs/, state/, logs/ and transcripts/.
    # Unset: a checkout uses its repo root, a plugin run from Claude Code's
    # versioned cache uses ~/.mantis, and an installed tool uses the working
    # directory (core/paths.py `data_root`).
    MANTIS_HOME: str | None = None

    # The local agent the synthesis family drives (ADR-0013): the Claude CLI by
    # default, or opencode's headless mode. The `claude` research stage and the
    # `claude-prior` baseline stay on the Claude CLI whatever this says.
    MANTIS_LOCAL_AGENT: Literal['claude', 'opencode'] = 'claude'
    # The native opencode executable. Unset: `opencode` on the PATH, which on a
    # Windows npm install is a `.cmd` shim the adapter refuses.
    MANTIS_OPENCODE_BINARY: str | None = None
    # The opencode `provider/model` id a stage uses when its own model is a
    # Claude alias (`opus`), which opencode cannot resolve.
    MANTIS_OPENCODE_MODEL: str | None = None

    model_config = SettingsConfigDict(
        env_file='.env',
        env_file_encoding='utf-8',
        case_sensitive=True,
        extra='ignore',
    )

    @property
    def disabled_stages(self) -> frozenset[str]:
        """Return the parsed set of disabled stage names (lowercased, trimmed)."""
        return frozenset(s.strip().lower() for s in self.DISABLED_STAGES.split(',') if s.strip())


# Module-level singleton — instantiated once on import.
settings = Settings()
