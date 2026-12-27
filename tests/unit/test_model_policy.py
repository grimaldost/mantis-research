"""Unit tests for the auto-latest model policy (core.model_policy)."""

from __future__ import annotations

import pytest

from mantis_research.core import model_policy as mp

# A tiny synthetic catalog covering the shapes that trip up a naive
# max(created) picker: a flagship, a newer non-frontier tier, an image model,
# and an off-vendor entry.
_CATALOG: list[dict[str, object]] = [
    {'id': 'openai/gpt-5.4-sol', 'created': 100},
    {'id': 'openai/gpt-5.5-sol', 'created': 200},
    {'id': 'openai/gpt-5.5-sol-pro', 'created': 210},
    {'id': 'openai/gpt-5.5-sol-mini', 'created': 300},  # newer, but demoted tier
    {'id': 'openai/gpt-chat-latest', 'created': 999},  # newest, but a chat alias
    {'id': 'google/gemini-3.1-pro-preview', 'created': 150},
    {'id': 'google/gemini-3.5-flash', 'created': 400},  # newer, flash → demoted
    {'id': 'google/gemini-3.1-flash-image', 'created': 500},  # image → demoted
    {'id': 'deepseek/deepseek-v4-pro', 'created': 120},
    {'id': 'someone-else/model-x', 'created': 9999},
]


class TestIsAuto:
    @pytest.mark.parametrize(
        'value', [None, '', 'auto', 'latest', 'AUTO', ' Latest ', 'auto:openai']
    )
    def test_auto_values(self, value: str | None) -> None:
        assert mp.is_auto(value) is True

    @pytest.mark.parametrize(
        'value', ['openai/gpt-5', 'claude-opus-4-8', 'google/gemini-3.1-pro-preview']
    )
    def test_explicit_ids_are_not_auto(self, value: str) -> None:
        assert mp.is_auto(value) is False


class TestParseAutoVendor:
    def test_qualified_sentinel(self) -> None:
        assert mp.parse_auto_vendor('auto:openai') == 'openai'
        assert mp.parse_auto_vendor('LATEST:Google') == 'google'

    @pytest.mark.parametrize('value', [None, 'auto', 'latest', 'openai/gpt-5', 'claude-opus-4-8'])
    def test_no_vendor_encoded(self, value: str | None) -> None:
        assert mp.parse_auto_vendor(value) is None


class TestResolveClaudeModel:
    def test_auto_resolves_to_latest_alias(self) -> None:
        assert mp.resolve_claude_model('auto') == mp.CLAUDE_LATEST_ALIAS == 'opus'
        assert mp.resolve_claude_model(None) == 'opus'
        assert mp.resolve_claude_model('') == 'opus'

    def test_explicit_pin_passes_through(self) -> None:
        assert mp.resolve_claude_model('claude-opus-4-8') == 'claude-opus-4-8'
        assert mp.resolve_claude_model('sonnet') == 'sonnet'  # an alias is a valid explicit value


class TestSelectOpenRouterFrontier:
    def test_picks_flagship_not_newest(self) -> None:
        # gpt-chat-latest (999) and gpt-5.5-sol-mini (300) are newer but excluded;
        # gpt-5.5-sol-pro (210) is the newest qualifying flagship.
        assert mp.select_openrouter_frontier('openai', _CATALOG) == 'openai/gpt-5.5-sol-pro'

    def test_demotes_flash_and_image(self) -> None:
        assert mp.select_openrouter_frontier('google', _CATALOG) == 'google/gemini-3.1-pro-preview'

    def test_single_qualifier(self) -> None:
        assert mp.select_openrouter_frontier('deepseek', _CATALOG) == 'deepseek/deepseek-v4-pro'

    def test_unknown_vendor_returns_none(self) -> None:
        assert mp.select_openrouter_frontier('acme', _CATALOG) is None

    def test_no_qualifier_returns_none(self) -> None:
        # qwen is a known vendor but absent from this catalog.
        assert mp.select_openrouter_frontier('qwen', _CATALOG) is None

    @pytest.mark.parametrize('batch_created', [1771509627, 1771509628])
    def test_batch_variant_is_never_picked(self, batch_created: int) -> None:
        # A ':batch' entry shares its base model's `created` (live catalog,
        # 2026-10-08) and has no native search, so listing it first with the
        # same or a newer `created` must not make it the pick.
        catalog = [
            {'id': 'google/gemini-3.1-pro-preview:batch', 'created': batch_created},
            {'id': 'google/gemini-3.1-pro-preview', 'created': 1771509627},
        ]
        assert mp.select_openrouter_frontier('google', catalog) == 'google/gemini-3.1-pro-preview'

    def test_only_a_batch_variant_means_no_qualifier(self) -> None:
        catalog = [{'id': 'openai/gpt-5.5-sol-pro:batch', 'created': 1}]
        assert mp.select_openrouter_frontier('openai', catalog) is None

    def test_handles_string_created_timestamps(self) -> None:
        catalog = [
            {'id': 'openai/gpt-5.5-sol', 'created': '200'},
            {'id': 'openai/gpt-5.5-sol-pro', 'created': '210'},
        ]
        assert mp.select_openrouter_frontier('openai', catalog) == 'openai/gpt-5.5-sol-pro'

    def test_gpt_5_6_resolves_to_the_sol_tier(self) -> None:
        # The live catalog (2026-10-31) lists GPT-5.6 in three tiers created seconds apart:
        # Sol (the flagship), Terra and Luna, with Luna newest. Terra and Luna are smaller
        # tiers, so auto:openai must land on Sol; sol-pro is the newest Sol entry.
        catalog = [
            {'id': 'openai/gpt-5.6-sol', 'created': 1783590850},
            {'id': 'openai/gpt-5.6-sol-pro', 'created': 1783590854},
            {'id': 'openai/gpt-5.6-sol-pro:batch', 'created': 1783590854},
            {'id': 'openai/gpt-5.6-terra', 'created': 1783590857},
            {'id': 'openai/gpt-5.6-terra-pro', 'created': 1783590861},
            {'id': 'openai/gpt-5.6-luna', 'created': 1783590864},
            {'id': 'openai/gpt-5.6-luna-pro', 'created': 1783590867},
        ]
        assert mp.select_openrouter_frontier('openai', catalog) == 'openai/gpt-5.6-sol-pro'

    @pytest.mark.parametrize('newer_tier', ['cyber', 'vega'])
    def test_a_newer_tier_is_not_taken_as_the_flagship(self, newer_tier: str) -> None:
        # `cyber` is a specialised, dearer tier in the live catalog (2026-12-27); `vega`
        # stands for a tier nobody has named yet. Neither is the flagship, however new.
        catalog = [
            {'id': 'openai/gpt-5.6-sol-pro', 'created': 1783590854},
            {'id': 'openai/gpt-5.6-terra', 'created': 1783590857},
            {'id': 'openai/gpt-5.6-luna', 'created': 1783590864},
            {'id': f'openai/gpt-5.6-{newer_tier}', 'created': 1793287256},
        ]
        r = mp.resolve_openrouter_model('auto:openai', catalog=catalog)
        assert (r.model_id, r.source) == ('openai/gpt-5.6-sol-pro', 'live')

    def test_no_flagship_tier_in_the_catalog_falls_back_to_the_pin(self) -> None:
        catalog = [
            {'id': 'openai/gpt-5.6-terra', 'created': 1783590857},
            {'id': 'openai/gpt-5.6-cyber', 'created': 1793287256},
        ]
        r = mp.resolve_openrouter_model('auto:openai', catalog=catalog)
        assert (r.model_id, r.source) == ('openai/gpt-5.6-sol-pro', 'fallback')


class TestPinnedFallbacks:
    def test_every_vendor_has_a_self_consistent_pin(self) -> None:
        # Each pinned id must start with its own vendor prefix.
        for vendor, spec in mp.OPENROUTER_FRONTIER.items():
            assert spec.pinned.startswith(f'{vendor}/'), (vendor, spec.pinned)

    def test_pinned_lookup(self) -> None:
        assert mp.pinned_openrouter_frontier('openai') == 'openai/gpt-5.6-sol-pro'
        assert mp.pinned_openrouter_frontier('acme') is None


class TestResolveOpenRouterModel:
    def test_explicit_pin_passes_through(self) -> None:
        r = mp.resolve_openrouter_model('openai/gpt-5', catalog=_CATALOG)
        assert r.source == 'pin'
        assert r.model_id == 'openai/gpt-5'

    def test_auto_qualified_uses_live_catalog(self) -> None:
        r = mp.resolve_openrouter_model('auto:openai', catalog=_CATALOG)
        assert r.source == 'live'
        assert r.model_id == 'openai/gpt-5.5-sol-pro'

    def test_auto_with_vendor_hint(self) -> None:
        r = mp.resolve_openrouter_model('auto', catalog=_CATALOG, vendor_hint='google')
        assert r.source == 'live'
        assert r.model_id == 'google/gemini-3.1-pro-preview'

    def test_offline_falls_back_to_pin(self) -> None:
        # catalog=None simulates the offline path — must never raise.
        r = mp.resolve_openrouter_model('auto:deepseek', catalog=None)
        assert r.source == 'fallback'
        assert r.model_id == 'deepseek/deepseek-v4-pro'

    def test_live_catalog_without_qualifier_falls_back_to_pin(self) -> None:
        # qwen is known but absent from this catalog → pinned fallback, not None.
        r = mp.resolve_openrouter_model('auto:qwen', catalog=_CATALOG)
        assert r.source == 'fallback'
        assert r.model_id == 'qwen/qwen3.7-max'

    def test_auto_without_vendor_is_unresolved(self) -> None:
        r = mp.resolve_openrouter_model('auto', catalog=_CATALOG)
        assert r.source == 'unresolved'
        assert r.model_id is None
        assert r.notes  # carries an actionable message

    def test_auto_unknown_vendor_is_unresolved(self) -> None:
        r = mp.resolve_openrouter_model('auto:acme', catalog=_CATALOG)
        assert r.source == 'unresolved'
        assert r.model_id is None
