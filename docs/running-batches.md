# Running batches

The operator guide for batch mode: a curated set of topics driven through the
pipeline stage by stage. For a single question, `mantis research "<question>"`
does all of this in one command (see the [README](../README.md)) — batch mode
earns its ceremony when you have many topics, want per-topic prompts and
substrate choices, or need to re-run subsets.

Commands below use `uv run mantis …` (a source checkout). For an installed
tool (`uv tool install …`), drop the `uv run` prefix; `uv run python -m
mantis_research …` is equivalent everywhere.

## Setup

1. **Environment.** Copy `.env.template` to `.env` (a clone reads it; an
   installed tool reads the process environment) and set `OPENROUTER_API_KEY`.
   Optional: `DISABLED_STAGES` — comma-separated stage names this machine
   refuses to dispatch, e.g. `DISABLED_STAGES=gemini` when no Gemini CLI
   subscription exists here. A disabled stage fails fast with a pointer
   instead of dying mid-run.
2. **Claude seat.** The synthesis / journal-passes / falsification /
   evaluation / claude-prior stages drive the local `claude` CLI against your
   subscription — run where an authenticated Claude Code CLI lives.
   Research-only runs (OpenRouter) work without it.
3. **Data root.** All state/output directories resolve under one data root:
   the project root in a checkout, `~/.mantis` when the package runs as a
   plugin, or the current working directory for an installed tool — `cd` to
   where you want the run's tree before starting.
   `MANTIS_HOME` overrides all three (see [Where files land](#where-files-land)).

## Author the config

Copy [`config/example-batch.json`](../config/example-batch.json) and edit. The
schema reference is [batch-config.md](batch-config.md); prompt authoring is
specified per stage in [`prompts/playbooks/`](../prompts/playbooks/README.md),
and substrate selection per topic class in
[`model-recommendations.md`](../prompts/playbooks/model-recommendations.md).

## The operating loop

Dry-run first — it validates config, orchestration, and paths end to end with
zero model calls, and it never needs an API key:

```bash
uv run mantis run openrouter config/<batch>.json --dry-run
```

Then run the stages in dependency order. For a Path B batch (the default —
all research via OpenRouter):

```bash
uv run mantis run openrouter     config/<batch>.json   # research fan-out
uv run mantis run synthesis      config/<batch>.json   # brief + sidecar (+ journal)
uv run mantis run falsification  config/<batch>.json   # optional, per-topic opt-in
uv run mantis run claude-prior   config/<batch>.json   # optional, evaluation's baseline
uv run mantis run evaluation     config/<batch>.json   # optional, rubric scoring
uv run mantis run journal-passes config/<batch>.json   # optional, journal augmentation
```

`run claude` and `run gemini` (research via the Claude/Gemini CLIs) exist for
the narrow Path A cases — see
[research-path-recommendation.md](../prompts/playbooks/research-path-recommendation.md).
"Optional" means two different things above. `falsification` and `evaluation`
are per-topic opt-ins: they run only where `high_stakes: true` or
`stages.<name>.enabled: true`, and every other topic is reported as skipped.
`claude-prior` and `journal-passes` are optional only in that you choose
whether to invoke the command — once invoked they run for **every** topic in
the config (`journal-passes` blocks on topics whose first-pass journal is
missing). Use `--only <id>` to restrict them.

Per-stage flags:

- `--parallel/-p <n>` — override `runner.max_parallel_topics` for this run. It
  counts on the paid research stage; the machine's `claude` calls go out one at a
  time, so a stage that drives `claude` works through its topics one call after
  another.
- `--dry-run` — no model calls, no preflight; exercises the whole
  orchestration path. The per-topic state a dry run writes is marked
  `"dry_run": true`, and a real run that finds such a record starts that topic
  from a fresh one: a dry run cannot leave a topic, or a substrate inside it,
  looking finished, so running the same command for real after it re-executes
  the stage rather than skipping it. A dry run walks every selected topic,
  finished ones included, and never writes over a record a real run wrote:
  over a finished or half-finished batch it leaves the state, `progress.json`
  and (for `mantis research`) `run.json` as they were, and `--force` does not
  clear anything under it.
- `--only <id> --only <id>` — restrict to specific topic ids (repeat the flag
  per id).
- `--force` — clear the stage's state for the selected topics and re-run them
  from scratch.

## Exit codes

The commands are scriptable; the process exit code is the contract.

| Command | 0 | 1 | 2 | 3 |
|---|---|---|---|---|
| `mantis run <stage>` | every selected topic done (or already done) | any topic failed, rate-limited, or blocked upstream in a live run (a dry run does not count blocked as a failure) | unknown stage name (typer rejects it as an unknown subcommand) | — |
| `mantis research` | manifest `ok: true` **and** the run delivered its epistemic sidecar | manifest `ok: false` — a stage returned non-zero | invalid argument (unknown `--assurance`, empty `--substrates`, a `--resume` directory outside `outputs/` or owned by a live process) | every stage passed and the run has no sidecar it owed — the reason is on stderr |
| `mantis monitor <stage>` | all topics terminal (`ALL_TERMINAL`) | `progress.json` not found | neither a stage nor `--snapshot` given | — |
| `mantis monitor --snapshot` | the config loaded and the table printed | a missing config path or an invalid config — the error propagates | — | — |

`mantis research`'s 3 exists because `ok` reports the **stages**, not the
product ([ADR-0011](adr/0011-two-outcomes-per-synthesis-run.md)): a sidecar turn
can fail over a synthesis document that is complete and on disk, and `ok` is
then legitimately true. Folding that into 1 would discard the distinction, and
moving a failed stage off 1 would break the contract above. Both this exit code
and the MCP tool's `IncompleteRunError` come from one function,
`research_service.missing_product`, so the two surfaces cannot disagree about
whether a run delivered an answer. A research-only tier and a dry run owe no
sidecar and never see 3.

A stage listed in `DISABLED_STAGES` also exits 1, but not cleanly: the guard in
`interface/cli/dispatch.py` raises `RefusedError`, so the pointer message
arrives with a traceback rather than as a plain error.

## Watching a run

```bash
uv run mantis monitor --snapshot config/<batch>.json   # per-stage, per-topic table, once
uv run mantis monitor <stage> [--poll-seconds N] [--batch-name <name>] [--layout batch]
```

There is one progress surface (ADR-0010): `mantis status` was folded into
`--snapshot`, which resolves the run's layout from the config and reports every
stage, including evaluation and claude-prior. Without it, `monitor` tails a stage's
`progress.json`; `--poll-seconds` sets the polling interval (default 30), and
`--batch-name`/`--layout` point it at a batch-scoped run.
Logs are structured (structlog) and go to **stderr**; each run also appends to
`logs/`.

## Resume, retries, interruption

Re-running the same command **is** the resume mechanism: topics a live run
already finished (`done`) are skipped, everything else (`pending`, `failed`,
`rate_limited`, `blocked_upstream`, a stale `in_flight`) is re-attempted. The
status model and the cross-run rules are described in
[architecture.md](architecture.md#state-and-resumability).

- **A dry run's `done` is not one of them.** Every record carries `dry_run`,
  which says which kind of run wrote it, and a record a dry run wrote is
  disregarded whatever its status, including the per-substrate entries inside
  it. `done` is skippable only because it means the artifact is on disk, and a
  dry run short-circuits every adapter.

- Within a run, a failing topic retries up to `runner.max_retries_per_stage`
  times. A rate-limited attempt backs off `rate_limit_backoff_minutes`
  (default 30); other failures back off `generic_failure_backoff_minutes`
  (default 5). Both sleeps are interruptible, and both are capped at half of
  `caller_idle_budget_seconds` (default 1500) — so the longest a caller waits
  in silence is 12.5 minutes, well inside the MCP client's 1800 s idle window.
- **A mute child is killed.** A spawned Claude CLI child that produces no output
  for `child_idle_timeout_minutes` (default 10) is terminated and its attempt
  fails with a reason, instead of leaving the topic `in_flight` with no error
  forever. The clock is on silence, not runtime — it resets on every line.
- **One local seat, one holder.** The synthesis-family stages drive the machine's
  single authenticated `claude` CLI, so each call takes a lock at
  `state/claude-seat.lock` that records the holder's PID and a name like
  `<batch>/synthesis:<topic>`. Concurrent runs, and the concurrent topics of one
  run, queue and say who they are waiting for; a lock whose recorded PID is gone
  is reclaimed immediately rather than waited out. While a run waits it keeps a ticket, `<pid>-<token>.json`, in
  `state/claude-seat.lock.waiters/` and removes it when the wait ends, whether
  it took the seat or gave up; a ticket whose PID is gone is ignored by readers
  (a status poll changes nothing) and removed by the next run that joins the
  queue. The tickets give a count, not an order: every waiter polls
  the lock every 5 s, and whichever polls first after a release takes the seat.
- **An abandoned topic is `dead`, not `failed`.** Every topic records the PID
  that put it `in_flight`. A later run reads that back, and a topic whose owner
  is no longer a live process is marked `dead` (marker `DD` in the snapshot)
  with a reason naming the vanished owner, then re-attempted. `failed` keeps its
  meaning: an attempt ran and lost.
- **Ctrl+C is graceful**: scheduling stops, in-flight topics finish, state is
  saved, and the process exits with a per-status summary. Resume later with
  the same command.
- `blocked_upstream` on synthesis means the primary brief or every secondary
  is missing — finish the research stage (or fix `models.primary`) and re-run.

## Where files land

Every path below is relative to the **data root**, which `core/paths.py`
`data_root()` resolves in this order:

1. `MANTIS_HOME`, when it is set (environment or `.env`; `~` is expanded).
2. `~/.mantis`, when the package runs as a plugin: the plugin's manifest opens
   the server with `--plugin`, wherever the plugin's folder is, and a package in
   Claude Code's plugin cache (`~/.claude/plugins/cache/…`) counts as one
   without it. A harness that watches the plugin folder can end the session when
   a file changes there, and the cache keeps one directory per plugin version,
   which is deleted when the version is pruned.
3. Otherwise the project root: the repository root in a checkout, or the
   current working directory for an installed tool.

| Opened as | Data root without `MANTIS_HOME` |
|---|---|
| The plugin, from the cache, a clone or a copy (`claude --plugin-dir …`) | `~/.mantis` |
| `mantis …` or `python -P -m mantis_research.interface.mcp` in a checkout | the checkout |
| `mantis …` or `mantis-mcp`, installed as a tool | the working directory |

The seat lock (`state/claude-seat.lock`) sits under the same root, so every
plugin version on the machine queues on one lock. The plugin and the command
line of the same checkout have different roots, so each has its own lock and the
two can drive the local `claude` at the same time; set `MANTIS_HOME` to one
folder for both to have them queue. Config files still resolve against the
project root. The MCP `research_status` tool returns the data root it is using
as `data_root`.

**The first opening still writes in the plugin's folder.** The manifest opens the
server with `uv run --project <plugin folder>`: `uv` creates the `.venv` there the
first time, or completes one that lacks packages, and Python writes the bytecode
(`__pycache__`) of what it imports, in `.venv` and in `src`. `MANTIS_HOME` moves
neither. Once the server has answered its first list of tools, no call writes
there. Where a harness watches the folder, prepare it before the first session,
and again after each update of the plugin. First the whole environment:

```bash
uv sync --frozen --project "<plugin folder>"
```

Not with `--no-dev`: `uv run` would install the development group at the first
opening. Then the bytecode, in one of two ways:

- Open the server once, with nothing to read, so that it writes what it imports and
  ends:

  ```bash
  uv run --project "<plugin folder>" python -P -m mantis_research.interface.mcp --plugin < /dev/null
  ```

  In PowerShell, put `$null |` before `uv` and leave out `< /dev/null`.
- Or set `PYTHONDONTWRITEBYTECODE=1` in the environment the harness starts in, so
  that none is ever written. Each opening then compiles the modules again.

After either, the first opening and the first research create and change no file in
the folder (measured with uv 0.13.5 on Windows).

**Runs a plugin left in its own folder** stay there: nothing is moved, copied or
deleted. Up to 0.11.1 a plugin outside the cache, such as a clone opened with
`--plugin-dir`, kept its runs in the clone. A resume of one is refused, and the
refusal names the two ways back described below, for that folder.
`research_status` lists only the runs under the data root; one in another folder
is still reported when you pass its `outputs_dir`.

**Runs from 0.5.1 and earlier in a plugin install** stayed in that version's
cache directory (`~/.claude/plugins/cache/<marketplace>/mantis-research/<version>/`).
`mantis research --resume` and the MCP `resume` parameter refuse such a run,
because it is outside the new outputs root, and the refusal names two ways back:

- Resume it in place: set `MANTIS_HOME` to that version directory and resume
  again. For the plugin, the MCP server inherits the environment Claude Code
  starts in, so set it there and restart Claude Code; unset it afterwards, or
  new runs keep landing in the cache.
- Move it: move or copy `outputs/<batch>`, `state/<batch>` and
  `transcripts/<batch>` from that version directory into the same places under
  the data root, then resume `<data root>/outputs/<batch>`. A resume recomputes
  every path from the batch name, so the absolute paths inside the moved
  `run.json` do not matter.

Copy any run you want to keep out of the old cache directory before Claude Code
prunes that version.

Layout is per config (`runner.layout` — see
[architecture.md](architecture.md#run-layouts)). With `legacy` (the default):

| Stage | State | Outputs |
|---|---|---|
| claude | `state/` | `research-outputs/` |
| gemini | `state-gemini/` | `research-outputs-gemini/` |
| openrouter | `state-openrouter/` | `research-outputs-openrouter/` |
| synthesis | `state-synthesis/` | `research-outputs-synthesis/` + `journals/` |
| journal-passes | `state-journal-passes/` | `journals/` (`*-augmented.md`) |
| falsification | `state-falsification/` | `research-outputs-falsification/` |
| evaluation | `state-evaluation/` | `evaluations/` |
| claude-prior | `state-claude-prior/` | `claude-prior-baselines/` |

With `layout: 'batch'`, the same trees are scoped per batch:
`state/<batch_name>/<stage>/` and `outputs/<batch_name>/<stage>/` (the
journal dir is `outputs/<batch_name>/journals/`), plus
`transcripts/<batch_name>/`. Transcripts for legacy runs land in
`transcripts/`; both layouts share `logs/`.

Every output file is named by topic: `NN-slug.md` (numeric ids zero-padded to
two digits), with per-substrate research briefs at
`…openrouter/<NN-slug>/<subslug>.md` and the sidecar at
`…synthesis/<NN-slug>.sidecar.json`.

A request-level run (`mantis research`, the MCP `research` tool) also writes
`outputs/<batch_name>/run.json` **before it dispatches anything**: the question
and its slug, the batch name, the assurance tier, the substrate set, `primary`,
`journal` and `status: "dispatching"`. While the run is in flight the record is rewritten at
each transition (a stage starting or finishing, a research substrate's brief
landing, a stage starting or ending a wait for the seat) with a `stages` map and
a `current_stage`. Each entry carries `state` (`running`, `waiting` or `done`),
`started_at`, `exit_code` (`null` until the stage is done) and `finished_at`,
plus `seat_acquired_at` once the stage has taken the local seat (a stage
re-entered only for its sidecar takes the seat for it without recording it).
These writes are best-effort, and the MCP status tool also lists the artifacts
already on disk. When the run finishes it is rewritten with the final
manifest and `status: "complete"` (or `"validated"` for a dry run, which
writes no record at all where a real run's record already is); each
`stages` entry keeps its `exit_code` and its timings, without `state`, and a
stage that exited non-zero also keeps `error`: the status and reason its topic
record gives (`failed: research contract unmet: ...`, `blocked_upstream: ...`).
Beside it, `told` is what the MCP tools send in its place: the same text when it
is mantis's own, and otherwise what happened and that the text is in this file.
A failed `sidecar` block carries both too.
The research stage reports done only when every requested substrate has a
brief on disk and a recorded cost, and fails as `research contract unmet`
otherwise; a substrate recorded `done` whose brief is gone is bought again
when its topic is re-entered. A run that ends on an
exception is rewritten too, with `status: "failed"`, `ok: false`, the stages that
finished and an `error` string, and the status tool reports it as finished with
`ok` false. While a run waits for the seat, the status tool adds a `seat` block:
how many runs are queued, which one holds the seat, and an expected start range
worked out from the median time between taking the seat and finishing synthesis
over the 20 most recent complete runs that took the seat. That span includes any
wait for the seat before the sidecar or journal turn, so the estimate errs late
when runs contend. A run whose caller walked away is therefore
still identifiable on disk — which question it was answering and whether it got
past dispatch — rather than an orphan directory nothing can be matched to.

That record is also what `mantis research --resume outputs/<batch_name>` reads
to re-enter an interrupted run: the question and settings come from it, so
nothing is retyped, completed stages and topics are skipped, and a run whose
`owner_pid` is still a live process is refused rather than run twice. The
settings include the substrates in their order, `primary` and `journal`. A record
from an earlier release may lack them: the substrates are then read from the
brief paths it lists, and `primary` and `journal` take their defaults. A record
that names no substrate either way is refused before any provider is called. A
resume of a dry run is a dry run, with or without `--dry-run`. Resuming
an abandoned run appends a `dead` entry to the record's `history` before it
starts, so the record says what happened rather than being overwritten. A resume
of a run that finished with `ok` true and a sidecar that did not fail reads the
record and the files back and writes nothing; a run whose sidecar failed is
re-entered at the synthesis stage, which retries the sidecar alone. The
directory offered must be strictly inside the data root's `outputs/`.

## Cost

Research substrates bill through OpenRouter (typically $2–6 per topic on a
4-substrate set — see the cost table in
[model-recommendations.md](../prompts/playbooks/model-recommendations.md));
the Claude-CLI stages consume your subscription seat, not metered dollars.
Per-subsession token/cost usage is persisted in state and aggregated into the
sidecar's provenance block.
