<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/mantis-hero-dark.svg">
  <img alt="mantis" src="assets/mantis-hero-light.svg" width="100%">
</picture>

[![version](https://img.shields.io/github/v/tag/grimaldost/mantis-research?style=flat-square&label=version&labelColor=2A3238&color=6C407F)](CHANGELOG.md)
[![python](https://img.shields.io/badge/python-3.13%2B-6C407F?style=flat-square&labelColor=2A3238)](pyproject.toml)
[![license](https://img.shields.io/badge/license-MIT-6C407F?style=flat-square&labelColor=2A3238)](LICENSE)

**mantis-research** is a **deep-research tool for agents**. Give it a question;
it researches across several LLMs with different training corpora and search
substrates, merges the briefs into one synthesis that *preserves* their
disagreements instead of smoothing them, and emits a machine-readable
**epistemic sidecar** — claims, cross-model divergences, and a verification
queue — that a calling agent can load without parsing prose. An optional
adversarial falsification pass and a gated evaluation pass are available for
higher-stakes questions.

It also drives staged batch runs, and its outputs double as reference material
for downstream ingestion into sealore, the memory project — but the primary
purpose is
grounded, cross-checked research for agent consumers (see
[ADR-0002](docs/adr/0002-reposition-as-agent-researcher-tool.md)).

## Requirements

- **Python ≥ 3.13** and [uv](https://docs.astral.sh/uv/).
- An **OpenRouter API key** (`OPENROUTER_API_KEY`) — the research substrates
  route through it.
- For the **synthesis / journal / falsification / evaluation / claude-prior**
  stages: a local, authenticated [Claude Code CLI](https://code.claude.com)
  (`claude`) — these stages drive it against your Claude subscription. This tool
  is **local-first**: run it where an authenticated `claude` lives.
  Research-only runs (OpenRouter substrates) work without it.
- The synthesis family can run on opencode instead; what moves there and what is lost is in
  [docs/harness-portability.md](docs/harness-portability.md).

## Install

Install the wheel as an isolated CLI tool — **no clone needed**:

```bash
uv tool install git+https://github.com/grimaldost/mantis-research
```

This puts two commands on your `PATH`: **`mantis`** (the CLI) and **`mantis-mcp`**
(the stdio MCP server agents connect to). A `uv tool` install does not update itself: to move to a
release, reinstall with `uv tool install --force git+https://github.com/grimaldost/mantis-research@vX.Y.Z`
(or `uv tool upgrade mantis-research` for the unpinned form shown). Or run it without installing:

```bash
uvx --from git+https://github.com/grimaldost/mantis-research mantis research "…"
```

Or add it as a dependency of another project
(`uv add git+https://github.com/grimaldost/mantis-research`), or work from a
clone for development (`git clone … && uv sync`, then `uv run mantis …`). The
installed tool reads `OPENROUTER_API_KEY` from the environment; a clone also
reads a local `.env`. `mantis version` prints what you have installed.

## Quickstart — one question

```bash
# After `uv tool install …` (above), set your OpenRouter key in the environment:
export OPENROUTER_API_KEY=sk-or-...      # Windows: setx OPENROUTER_API_KEY sk-or-...

# Research a question end-to-end; prints a result manifest (JSON) to stdout:
mantis research "How does ISO 20022 migration work for correspondent banking?"

# Validate the plumbing offline first (no model calls):
mantis research "…" --dry-run
```

(From a clone instead of an install: `uv run mantis research "…"`, with the key
in a local `.env` copied from `.env.template`.)

Assurance tiers select how far the pipeline runs:

| `--assurance` | Stages |
|---|---|
| `fast` | research → synthesis (+ sidecar) |
| `standard` (default) | + adversarial falsification |
| `high` | + claude-prior baseline + gated evaluation |

The other flags:

| Flag | Default | What it does |
|---|---|---|
| `--substrates` | `openai,deepseek,google` | The Path B set, each resolved to the vendor's newest frontier model. Add `,perplexity` with a working Sonar model for real-time-search coverage. |
| `--primary` | `openrouter:<first substrate>` | Which brief anchors the synthesis, e.g. `openrouter:openai`. |
| `--journal` / `--no-journal` | off | Also emit a journal envelope for sealore ingestion. |
| `--batch-name` | `research-<slug>-<timestamp>` | Names the run's directory tree. |
| `--dry-run` | off | Validate the whole pipeline with no model calls. The manifest is marked `"dry_run": true` and writes no state a later real run treats as finished; over a run a real call started it changes none of that run's records. |
| `--log-level` | `INFO` | Level for the structured logs on stderr. The batch subcommands have no level flag. |

The manifest lists the output path of every stage that ran (briefs; synthesis and
sidecar; falsification; evaluation — a `research`-tier run lists only briefs), each stage's exit code, and best-effort token/cost totals.
`mantis research` itself exits 0 when the manifest is `ok` and the run delivered
its sidecar, 1 when a stage failed, 2 on a bad argument, and 3 when every stage
passed but the sidecar it owed is missing (the full table is in
[docs/running-batches.md](docs/running-batches.md#exit-codes)).

## Why multi-substrate

A single model's confident wrongness is invisible from inside that model.
Running the same question across substrate-diverse models — open-weight and
closed, different RLHF traditions, real-time vs. semantic search — makes
hallucinations surface as *disagreement*, and the synthesis flags those
disagreements rather than averaging them away. The sidecar turns that signal
into structured data.

## Serve to agents (MCP tool + plugin)

Agents consume the tool through a local **stdio MCP server** exposing a
`research` tool, packaged as a **Claude Code plugin**
([ADR-0009](docs/adr/0009-agent-serving-via-mcp-plugin.md)):

```bash
# Register the installed server in your Claude Code stack (after `uv tool install`):
claude mcp add mantis-research --scope user \
  --env OPENROUTER_API_KEY=$OPENROUTER_API_KEY -- mantis-mcp

# …or install the bundled plugin from a clone (per session):
claude --plugin-dir /path/to/mantis-research

# …or run the stdio server directly — installed, or from a clone:
mantis-mcp
uv run python -P -m mantis_research.interface.mcp
```

The agent calls the `research` tool (`question`, `assurance`, optional
`substrates` / `primary` / `journal` / `dry_run` / `name` / `resume` / `detach` /
`context_dirs`)
and gets back the run manifest plus the sidecar's `claims` / `divergences` /
`verification_queue` (bounded to the MCP result-size budget), with synthesis and
briefs referenced by path. The
manifest names the web-search index each brief read (`search_engines`; the
default substrates read three different ones) and measures how far the briefs'
cited pages overlap (`null` for a pair with a brief that cites nothing) and
how many pages each cited (`retrieval_overlap`;
[ADR-0012](docs/adr/0012-one-search-index-per-substrate.md)). It
reports two outcomes, not one: `ok` is the stages, and a `sidecar`
block (`{ status, error }`) is the epistemic contract's own result
([ADR-0011](docs/adr/0011-two-outcomes-per-synthesis-run.md)). Because the
server runs locally, its synthesis stages inherit your authenticated `claude`
seat (see Requirements). They do not inherit the calling project: each local
`claude` turn starts in `~/.mantis/child-cwd`, so the project's CLAUDE.md,
AGENTS.md, memory and session anchor stay out of it, and `context_dirs` names
any directory the turns should be able to read. The result also names the run's `outputs_dir` and
`batch_name`, to poll or resume it by. A second tool, `research_status`, reports
how a run is going from its `outputs_dir`; called with no argument it lists the
runs under the data root, newest first (`state`, `age_s`, `question_slug`,
`batch_name`; at most 50, with `truncated` counting the rest). Reference skill:
`skills/research/SKILL.md`.

A run with local-seat turns takes longer than a client will hold one tool call
open, so a plain `fast`, `standard` or `high` call **detaches**: it returns a
handle at once (`state: "running"`, `outputs_dir`, `batch_name`) while the run
continues in the server. Poll `research_status` until the run is `finished`,
then call `research` with `resume=<outputs_dir>`; a resume of a run that
succeeded (`ok` true and a sidecar delivered, or none owed) blocks and returns
the full result. One whose `ok` is false re-runs its failed stage, and one whose
`sidecar.status` is `failed` retries the sidecar, each like a new run. A
`research`-tier call and a `dry_run` block and return the result directly. A
resume of a dry run is a dry run and buys nothing, and `research_status` marks
one with `dry_run: true`. Pass
`detach: false` to block on any tier, or `detach: true` to detach any run.

### Where runs are written

Runs write `outputs/`, `state/`, `logs/` and `transcripts/` under one **data
root**. Set `MANTIS_HOME` to choose it. Without it, the plugin writes under
`~/.mantis` wherever its folder is, the command line in a clone writes at the
clone's root, and an installed tool writes in the working directory.
`research_status` reports the root in use as `data_root`.

**If you open the plugin from a clone** (`claude --plugin-dir`): up to 0.11.1 its
runs went into the clone. They stay there, and new ones go to `~/.mantis`. To
keep using the clone's, set `MANTIS_HOME` to the clone's path.

**Plugin users upgrading from 0.5.1 or earlier:** those versions kept runs inside
the plugin's versioned cache directory
(`~/.claude/plugins/cache/<marketplace>/mantis-research/<version>/`), which
goes away when Claude Code prunes that version. Copy any run you want to keep
out first. To resume an old run, either set `MANTIS_HOME` to that version
directory, or move its `outputs/<run>`, `state/<run>` and `transcripts/<run>`
under the data root. Details:
[docs/running-batches.md § Where files land](docs/running-batches.md#where-files-land).

## The epistemic sidecar

Each synthesis writes `<stem>.sidecar.json` next to the markdown brief — the
agent-consumable contract ([ADR-0003](docs/adr/0003-epistemic-sidecar-artifact.md),
schema in `core/sidecar.py`, `sidecar_version: 3`):

- **model-authored** — `claims`, `divergences`, `verification_queue`,
  `agreements_worth_verifying`, `coverage_notes`.
- **runner-authored** — the `question` verbatim, the rest of the run identity,
  `sources`, and `provenance` (durations, token/cost), merged in after the
  model's JSON validates. `sources[].path` and `synthesis_path` are relative to
  the run root, the directory two levels above the sidecar, so a copied run
  directory still resolves them (`ResearchSidecar.resolved_paths`). Versions 1
  and 2 recorded absolute paths.

The write is gated: a merged sidecar missing `question`, `generated_at` or a
non-empty `sources` is recorded as a failed sidecar instead of shipping. Without
the question a frozen sidecar cannot be cited, and can be adopted as the answer
to a different question. The model writes a `.sidecar.draft.json` and the runner
renames the merged document onto the published path, so a reader never meets a
half-made sidecar at the path that means "finished".

An agent consumes the sidecar for structured signal and reads the markdown only
when it needs the prose.

## Batch mode

For a curated set of topics, author a v2 batch config
([reference](docs/batch-config.md); example: `config/example-batch.json`) and
run stages explicitly — the full operator guide is
[docs/running-batches.md](docs/running-batches.md):

```bash
uv run python -m mantis_research run openrouter    config/<batch>.json
uv run python -m mantis_research run synthesis     config/<batch>.json
uv run python -m mantis_research run falsification config/<batch>.json
uv run python -m mantis_research monitor --snapshot config/<batch>.json
uv run python -m mantis_research monitor synthesis
```

Every stage is resumable: re-run the same command and topics already `done` are
skipped. `--only <id> --only <id>` re-runs a subset (repeat the flag per id);
`--force` clears state and re-runs.

| Stage | Subcommand |
|---|---|
| Research (Claude CLI) | `run claude` |
| Research (Gemini CLI, legacy) | `run gemini` |
| Research (OpenRouter HTTP) | `run openrouter` |
| Synthesis + sidecar (+ optional journal) | `run synthesis` |
| Journal augmentation | `run journal-passes` |
| Falsification | `run falsification` |
| Claude-prior baseline | `run claude-prior` |
| Evaluation | `run evaluation` |

### Config knobs worth knowing

- `runner.layout: 'legacy' | 'batch'` — `legacy` (default) uses the flat output
  directories; `batch` scopes a run's state/outputs/transcripts under
  `<batch_name>/` so runs never collide ([ADR-0006](docs/adr/0006-batch-scoped-run-layout.md)).
- `models.primary: 'claude' | 'openrouter:<subslug>'` — which research brief
  anchors the synthesis; `openrouter:<sub>` is Path B, no promote script
  ([ADR-0005](docs/adr/0005-primary-brief-selection-in-config.md)).
- `topics[].research_prompt` — one prompt inherited by any research subsession
  that omits its own, so a multi-substrate topic isn't N verbatim copies
  ([ADR-0008](docs/adr/0008-research-prompt-templating.md)).

## Architecture

Functional core + imperative shell:

```
src/mantis_research/
├── core/          # PURE logic (no network/subprocess I/O): state, retry,
│                  # prompts, config schema, sidecar schema, path resolvers
└── interface/     # I/O adapters and entry points
    ├── adapters/  # provider drivers (claude_cli, gemini_cli, openrouter_http)
    ├── stages/    # one Stage per pipeline phase (Protocol-typed)
    ├── orchestrator.py  # generic asyncio.TaskGroup runner
    └── cli/       # typer entry points (run / research / monitor / version)
```

Core purity (no I/O in `core/`) is machine-enforced by
`scripts/check_core_purity.py`. The architecture invariants are recorded in
[ADR-0001](docs/adr/0001-architecture-invariants-baseline.md).

## Development

```bash
uv run ruff format --check src tests
uv run ruff check src tests
uv run ty check src                       # primary type checker
uv run python -m pytest -q
uv run python scripts/check_core_purity.py
uv run python -m pre_commit run --all-files
```

(`mypy` is a secondary cross-check and is not in the dev group — run it as
`uvx mypy src` when you want the second opinion. Hosted CI runs the same
battery on every push and pull request, on Ubuntu and Windows; the pre-commit
hooks are the local first line — which means they have to actually be wired,
once per clone, with `railform arm` (see CONTRIBUTING.md for the command).
`pre-commit install` is the wrong install here; see
[CONTRIBUTING.md](CONTRIBUTING.md) for why.)

Setup, gates, style, and how to land common changes: [CONTRIBUTING.md](CONTRIBUTING.md).

This project is developed under a governed method — decisions are ADRs
([docs/adr/](docs/adr/README.md)), larger changes are specified and
pre-mortem-certified before implementation ([docs/specs/](docs/specs/README.md)),
with templates in [docs/method/](docs/method/README.md).

## Documentation

[docs/README.md](docs/README.md) is the map: [architecture](docs/architecture.md),
[running batches](docs/running-batches.md), the
[batch-config reference](docs/batch-config.md), [ADRs](docs/adr/README.md), the
[prompt playbooks](prompts/playbooks/README.md), and the plugin's
[reference skill](skills/research/SKILL.md).

## Cost and subscription notes

Research substrates bill through OpenRouter. Measured across 20 runs, a focused
technical question comes in at roughly $0.15–0.50 on the default three-substrate
set, with broad or real-time questions reaching $1–6 and $2–6 per topic on a
four-substrate batch; the per-substrate cost-per-call figures those came from
are tabulated in
[model-recommendations.md](prompts/playbooks/model-recommendations.md). They are
observed ranges from past batches, not a current quote — provider rates move.
Synthesis, journal, falsification, evaluation, and claude-prior run on the
Claude Code CLI against your Claude subscription — time, not metered dollars.
The manifest and per-subsession state record token/cost so you can see what a
run cost.
