---
description: How to use the mantis-research `research` MCP tool — fan one question out to several models, cross-check them into a single synthesis, and get back an epistemic sidecar (claims, cross-model divergences, a verification queue). Use when you need deeper, cross-validated research than a single model gives.
---

# mantis-research

The `mantis-research` plugin exposes a **`research` MCP tool** that runs one
question through several research models, cross-checks them into a single
synthesis, and returns an epistemic sidecar: the **claims**, the cross-model
**divergences** (where the models disagree, steelmanned), and a **verification
queue** (claims worth checking externally). It is built for agents that want
cross-validated research, not a single model's answer.

It is deliberately **slow and paid**: a run fans out to several OpenRouter models
(real dollars) and drives a local Claude synthesis (minutes, not seconds). Reach
for it to *ground* a decision, not for quick lookups — see [When not to use
it](#when-not-to-use-it) below.

## The `research` tool

Arguments (one that is not in this list, such as a misspelt `dryrun`, is refused
by name and nothing runs):

- `question` (required) — the research question.
- `assurance` — how far the pipeline runs. Each tier adds stages (deeper
  checking), not more research breadth:
  - `fast` (default) — research → synthesis. This is what most calls want: the
    cross-model briefs, the merged synthesis and the epistemic sidecar are all
    produced here.
  - `standard` — adds a **falsification** pass: one adversarial Claude turn that
    reads the finished synthesis and hunts for counter-evidence against its
    claims. Escalate to it when the answer will carry a decision you cannot
    cheaply revisit.
  - `high` — also adds a **Claude-prior baseline** (a title-only, no-sources
    answer) and an **evaluation** pass that scores the synthesis against a rubric,
    using that baseline to detect training-consensus parroting (whether the
    sourced research added anything beyond what the model already "knew").
- `substrates` — optional list of research **vendor slugs**; each is run as that
  vendor's newest frontier model. Accepted: `openai`, `google`, `anthropic`,
  `deepseek`, `perplexity`, `qwen`, `x-ai`, `meta-llama`, `mistralai`. Omit (or
  pass `null`) to use the default Path B set: `openai`, `deepseek`, `google`.
  Pass **vendor slugs, not model ids** — e.g. `["openai", "deepseek", "google"]`.
  One dead substrate fails the whole topic, so don't pass unknown slugs;
  `perplexity` is valid but deliberately kept out of the default because its
  auto-picked model 404s — add it explicitly when you want real-time-search
  coverage.
- `primary` — which research brief the synthesis anchors on (everything else
  becomes a secondary it folds in and cross-checks against): `claude` or
  `openrouter:<slug>` (e.g. `openrouter:openai`). Leave it at the empty default —
  it anchors on the first substrate, the right choice here, because this tool runs
  **Path B** (OpenRouter substrates only, no Claude research brief). Pass `claude`
  only for a batch run that separately produced a Claude research brief; via this
  tool there is none, so `claude` fails fast with `missing primary brief`. (The
  `high` tier's Claude-*prior* baseline is a separate title-only artifact used for
  scoring, not a research brief.)
- `journal` — also emit a mantis-ingestion **journal** via a second synthesis
  turn (markedly slower). Off by default; turn it on only when feeding a
  downstream mantis memory store.
- `dry_run` — validate orchestration end-to-end without spending model calls.
  The result is marked `"dry_run": true` and every path under `outputs` is where
  an artifact *would* go: none of them exist. A dry run leaves no state a later
  real run will mistake for finished work, so the same call for real afterwards
  runs the whole pipeline. A dry run under the name of a run a real call
  started, or with `resume` on one, walks every stage as a dry run and leaves
  that run's records as they were.
- `name` — optional; names the run's folder. It must be the name of one folder on
  any system: no `/`, `\`, `:` or other character Windows refuses, no space or dot
  at the end, not a device name such as `con`, and 80 characters at most.
- `resume` — re-enter a run that was interrupted, instead of starting a new one.
  Pass its output directory (the `outputs_dir` of the run you lost, e.g.
  `outputs/research-my-question-20260811T101500Z`). Stages that already finished
  are skipped, and the question and settings come from that run's own record, so
  `question` is ignored: the same substrates in the same order, `primary` and
  `journal`. A run recorded by an earlier release may not have kept `primary` and
  `journal`, and takes their defaults; a record that names no model at all is
  refused. Cheaper and more faithful than re-asking: the per-model
  briefs a lost run already paid for are reused rather than bought again. Passed
  a finished run, it is the **collect** call: it returns that run's result in
  the same call, whatever `detach` says. A failed run is re-run instead, and a
  run whose sidecar failed has its sidecar retried. Collecting or resuming a dry
  run stays a dry run: it buys nothing and says `"dry_run": true`. To run it for
  real, make the original call again without `dry_run`.
- `context_dirs` — directories the local Claude turns (synthesis, sidecar,
  falsification, evaluation) may read, as absolute paths: for example the
  project the question is about. Those turns start in an empty directory of
  their own (`~/.mantis/child-cwd`), so without this they see nothing of the
  calling project, not its CLAUDE.md, AGENTS.md, memory or session anchor. Each
  directory must exist; a resume keeps the run's own list.
- `detach` — whether the call returns the run's identity at once instead of the
  result. Leave it unset and the tier decides: a `fast`, `standard` or `high`
  run detaches, because its local-seat turns outlast what a client will hold one
  call open for, and a `research`-tier run or a dry run blocks and returns the
  result. Pass `detach: false` to block on any tier (the call then lasts the
  whole run), or `detach: true` to detach any run. Collecting a detached run is
  described under [Cost & latency](#cost--latency).

## What comes back

A single JSON object: the run **manifest**, plus — when a sidecar was produced —
the sidecar's epistemic content merged in at the top level.

- `ok` (bool), `question`, `assurance` — run identity. `ok` reports the
  **stages**: whether the run produced the documents it was asked for.
- `sidecar` — `{ status, error }`, the run's *second* outcome, reported
  separately from `ok`. `status` is `ok` (published), `failed` (the sidecar turn
  or its validation failed; `error` says how, and the synthesis document is
  still on disk), `not_owed` (a `research`-tier run) or `not_run` (a dry run, or
  a run that stopped before the synthesis stage). A failed sidecar no longer
  fails the synthesis stage — re-enter the run with `resume` and only the
  sidecar turn is bought again.
- `cost` — `{ cost_usd, tokens_prompt, tokens_completion, available }`, summed
  across the OpenRouter substrates (`available: false` with zeroed totals if the
  cost state was unreadable).
- `stages` — `{ <stage>: { exit_code } }` for each stage that ran. A stage that
  exited non-zero also carries `error`, the reason its record gives, for example
  `failed: research contract unmet: no cost recorded for openai` or
  `blocked_upstream: missing primary brief (openrouter:openai)`.
- `search_engines` — `{ <substrate>: engine }`: which web-search index each brief
  read. `native` is the provider's own search; `parallel`, `exa` and `perplexity`
  are OpenRouter engines; `null` means web search was off for that substrate or, on a resumed run that began before this field existed, that the engine of an already-finished substrate is unknown (`mantis research` always turns web search on, so there a `null` means unknown). The
  default substrates are set up to read three different indexes; whether their
  briefs actually drew on different pages is what `retrieval_overlap` shows. With
  more non-native substrates than engines two share an index, and the run logs a
  warning naming them.
- `retrieval_overlap` — `null` for a dry run or when fewer than two briefs are on
  disk, otherwise `{ pairs: [{ a, b, jaccard }], max, briefs: { <substrate>:
  { sources, bytes } } }`: the Jaccard overlap of the pages each pair of briefs
  cites (rounded to 3 places), and for each brief the number of pages it cited and
  its size in bytes. A pair near 1.0 read the same sources whatever the engines
  were, so treat their agreement as one confirmation. A brief with `sources` 0 cited
  nothing, so a pair that includes it has `jaccard` `null`: not measured, which says
  nothing about whether the two read different pages. `max` is the highest measured
  pair, and `null` when no pair was measured.
- `outputs` — file **paths**: `briefs` (one per substrate), plus `synthesis` and
  `sidecar` when the synthesis stage ran, and `falsification` / `evaluation` when
  those ran. A `research`-tier result has only `briefs`: no synthesis or sidecar
  path, because none is written. The synthesis and briefs are referenced by path,
  never inlined — read those files for full text.
- `outputs_dir`, `batch_name` — the run's directory and name, so a call that
  returned a result can be polled or resumed (`resume=<outputs_dir>`) without a
  second lookup. Also present on a resumed result.
- `dry_run` (bool) — whether this was a dry run. When true, every path under
  `outputs` is a destination and none of the files exist.
- `sidecar_available` (bool) — if `false`, none of the sidecar keys below are
  present. On a live run this cannot happen: a run that produced no sidecar
  produced no answer, and the tool **raises** rather than returning the research
  briefs on their own. The error names the failing stage and the run directory to
  pass back as `resume`, so the briefs already paid for are not bought twice.
  `false` therefore only ever accompanies `dry_run: true`.

Sidecar keys (present when `sidecar_available`). Each list is capped at 20 items
and long free-text is clipped:

- `claims` — non-trivial claims from the synthesis; each `{ id, text, section,
  support }` (`support`: `direct` | `indirect` | `none`).
- `divergences` — the cross-model disagreements, the pipeline's core signal; each
  `{ id, description, sides, substrates, assessment }` (`sides` = the steelmanned
  positions; `substrates` = which took which side; `assessment` = which side
  holds, when determinable).
- `verification_queue` — claims worth checking externally; each `{ id, claim,
  reason, sources_disagree, check_kind, target }`. When the claim maps onto a
  mechanical check, `check_kind` names it (`repo_exists`, `metric`, `license` or
  `url_resolves`) and `target` is the repository slug, URL or metric to check,
  so you can run the check without parsing `claim`. Both are `null` otherwise,
  and on every item written before the fields existed; then read `claim`.
- `source_overlaps` — the sources **more than one substrate cited**; each
  `{ id, reference, kind, substrates, not_cited_by, figures_conflict, conflict,
  source_check }`.
  This is the pipeline's sharpest signal: when two substrates cite the same URL
  and read incompatible figures out of it (`figures_conflict: true`) while a
  third never cites it at all (`not_cited_by`), the *source* is suspect — a
  hallucination class no single-provider run can surface. `substrates` and
  `not_cited_by` are computed from the per-substrate citation inventory, not
  asserted by the model. `source_check` compares the briefs with the source
  rather than with each other: `confirmed`, `contradicted`, `shared_unsupported`
  (the briefs agree on something the source does not contain, which
  `figures_conflict: false` cannot show) or `not_checked`, the default. It is
  set only where the synthesis recorded a check, so read `not_checked` as
  unknown, not as clean.
- `agreements_worth_verifying`, `coverage_notes` — lists of strings.
- `truncated` — `{ any, claims, divergences, verification_queue, source_overlaps }`:
  how many items each list dropped by the cap. If `any` is true, read the full
  sidecar.

The **complete** sidecar is always on disk at `outputs.sidecar` (when present) — including fields
not projected inline: `question` (the question this sidecar answers, verbatim —
so a sidecar you froze months ago is still citable on its own), `sources[]`
(`{ label, path, model_id, bytes }` per brief, so you can see which model
produced which brief; from `sidecar_version` 3, `path` and the top-level
`synthesis_path` are relative to the run's `outputs_dir`, the directory two
levels above the sidecar file, so join them onto it before opening; version 2
sidecars hold absolute paths), `source_citations[]` (the full per-substrate citation
inventory `source_overlaps` is computed from) and `provenance` (durations,
token/cost totals). Read it when you need the full lists or per-source
attribution.

## Cost & latency

For one question (defaults: Path B, journal off). Cost is almost entirely
OpenRouter research spend — the local-seat stages add time, not metered dollars.

- **Cost:** **0.15–0.50 USD** on the default three substrates for a focused
  technical question; 1–6 USD for broad or real-time ones. Measured over 20 runs.
- **Latency:** research is 5–10 min for the default three substrates (a topic's
  substrates run one after another, so the stage takes about the sum of their
  durations and each added substrate adds its own). Each local-seat turn
  after it is a full Claude turn — 131 s to 2601 s observed, median about
  7 min. Counting the sidecar turn inside synthesis, the turns are `research`
  0, `fast` 2, `standard` 3, `high` 5, plus 1
  when journal is on. Every run on the machine queues its local-seat turns on one
  seat lock, so after research N questions take about N times the synthesis time
  (observed 2026-09-27: 27 to 85 min from research done to sidecar). The
  synthesis, sidecar, journal, falsification, claude-prior and evaluation turns
  take the lock.

**A local-seat stage is silent while the model thinks, and that is normal.** Its
child is heard only when it writes output, reported at most once every **20 s**;
a turn that writes nothing reports nothing. A run also reports when it is named,
at each stage boundary, per substrate, every 5 s while queued for the seat, and
through any backoff, and a blocking call gets a keepalive every 60 s. So a quiet
stretch does not say the run stopped. To know whether it is alive, poll
`research_status`: `running` means the server process that owns the run is still
there, and `abandoned` means it is gone (resume the run). A child that stays
silent for 10 minutes is killed and its turn fails.

**A plain call to a seat tier returns a handle; collect the answer with
`resume`.** A single tool call may not outlive your client's ceiling, and a run
with local-seat turns usually does, so a `fast`, `standard` or `high` call
detaches unless you pass `detach: false`. It returns at once with `state:
"running"`, `outputs_dir`, `batch_name`, the run's `question`, `assurance` and
`substrates`, and the `seat` block described below, but no epistemic payload.
Poll `research_status` with the `outputs_dir` until `state` is `finished`, then
call `research` with `resume=<outputs_dir>`: a resume of a finished run returns
the full result in that call whatever `detach` says, and finished stages are not
re-run or re-bought. Only a run that succeeded, with `ok` true and a sidecar
delivered (or none owed), is collected: a resume of a run whose `ok` is false
(`failed`, or a stage that exited non-zero) re-runs the stages left, a resume of
a run whose `sidecar.status` is `failed` re-enters the synthesis stage for the
sidecar alone, and both follow `detach` like a new run, so read `ok` and
`sidecar.status` before collecting. Collect on `research_status` reporting
`finished`, never on files appearing in the run directory: a sidecar file from a
failed attempt can be there before the stage settles. A detached dry run is
collected the same way and stays one: nothing is bought, and both its status and
its result say `dry_run: true`. A run left `abandoned` by
a server that went away is re-entered by the same call, which detaches or blocks
by that run's own tier. A subagent
calling this tool keeps the detached default and collects this way; pass
`detach: true` to detach a `research`-tier run as well.

`research_status` also returns `data_root`, the directory runs are written under
(`<data_root>/outputs/<run>`): `~/.mantis` for the plugin, or whatever
`MANTIS_HOME` names. Runs an earlier release wrote in the plugin's own folder
stayed there; `resume` refuses one and says how to get it back. Separately,
no internal wait exceeds half `runner.caller_idle_budget_seconds` (default
1500 s), so a rate-limited substrate cannot sit past your window.

**Reading a poll.** `dry_run` is `true` for a dry run, which ends `finished`
and `ok` but wrote none of the files it lists. While a run is in flight,
`research_status` answers `state:
"running"` and its `stages` map fills in as the run goes. Each entry carries
`state` — `running`, `waiting` (queued for the local Claude seat, or backing off
after a rate limit; the run is alive) or `done` — plus `started_at`, and
`exit_code`, which stays `null` until that stage is done (`finished_at` is added
then; `seat_acquired_at` once the stage has taken the local seat, though a stage
re-entered only for its sidecar takes the seat for it without recording it). The research
stage also lists `substrates_done`, and `current_stage` names the stage most
recently started. **A stage listed in `stages` is not necessarily finished: read
its `state`.** `artifacts` lists the `briefs`, `synthesis` and `sidecar` files
already on disk, read from the run directory rather than the record, so a record
that lags still shows them. Once `state` is `finished`, each `stages` entry
carries its `exit_code` with `started_at`, `finished_at` and, for a stage that
took the seat, `seat_acquired_at` (never recorded for the sidecar turn itself), plus `error` for a stage that exited non-zero; `ok` says how the run went.
An `error` that ends in "its text is in the run's run.json" stands for the words of
a provider, a process or a model: read `error` in that file if you need them. The
paths are where the run is now, also when its folders were moved.

**Finding a run you lost track of.** `research_status` with no argument lists the
runs under `data_root`, newest first, as `runs`: each entry is described as a
poll describes a run, plus `age_s` (seconds since it started), `question_slug` and
`batch_name`. At most 50 are listed; `truncated` counts the older ones left out. A
run whose record cannot be read is listed with `state: "unknown"` and a `detail`.
An empty list carries a `detail` too: where this looked, and how to bring a run
kept in another folder.
Take the `outputs_dir` of the entry you want and poll it or pass it as `resume`.

**How long a queued run will wait.** While a run is queued for the local seat,
`research_status` also returns `seat`: `waiting` (how many runs are queued now,
this one included), `holder` (the run holding the seat) and `expected_start_s`,
a range `[early, late]` in seconds — early if this run is taken next, late if
every other queued run goes first. It is worked out from the median seat turn
over the 20 most recent finished runs that took the seat, and is `null`, with a
`reason`, when there is none to go on. A measured turn runs to the end of its
stage, so it includes any wait for the seat before the sidecar or journal turn,
and `late` errs late when runs contend. There is no queue position: the seat goes
to whichever queued run polls first once it frees. The handle a detached call
returns carries the same `seat` block when the tier uses the seat, with the
range worked out as if the run queued now; it actually queues once its research
stage is done.

Use `dry_run: true` first — it validates the pipeline offline and for free, and
records itself as `validated` rather than as a completed run.

## When not to use it

- **A single fact or quick lookup** — a definition, a version number, a port. One
  web search answers it in seconds for free; this pipeline's cost/latency buys
  nothing here.
- **One model would answer confidently** and you don't need the disagreement — the
  tool's value is surfacing where models *disagree*; on settled questions the
  cross-validation is wasted spend.
- **A latency-sensitive path** — anything a user is waiting on live, or a step
  inside a tight agent loop. A `standard`/`high` run is minutes.
- **A cost-sensitive path or running at scale** — each call bills real dollars;
  batch deliberately, not reflexively.
- **The task isn't research** — writing/editing code, running commands, or
  transforming text you already have. This produces a cited brief + epistemic
  sidecar, not a coding or general-purpose agent; use it to *ground* such work,
  not to do it.
- **No local Claude seat** — every assurance tier includes the synthesis stage,
  which drives the local `claude` CLI, so without a usable seat the call is
  refused up front rather than half-run: the tool checks the seat before it
  dispatches anything and raises naming the precondition, so no research is
  bought that could not be synthesised. Fix the seat (`claude auth login`, no
  `--console`) or use `dry_run` to exercise the plumbing offline.

## Setup (first run)

If the `research` tool or the `mantis` CLI isn't available yet, bootstrap it from
scratch — **no clone needed** (`uv` must be installed):

1. **Install** the published wheel as an isolated tool:
   `uv tool install git+https://github.com/grimaldost/mantis-research`.
   This puts `mantis` (CLI) and `mantis-mcp` (the stdio MCP server) on your `PATH`.
2. **OpenRouter key** — the research substrates need `OPENROUTER_API_KEY`. Check
   `echo $OPENROUTER_API_KEY`; if it's empty, get one at
   <https://openrouter.ai/settings/keys> and set it in the environment
   (`export OPENROUTER_API_KEY=sk-or-…`; on Windows `setx OPENROUTER_API_KEY …`,
   then restart the shell). The installed tool reads the key from the environment;
   a source clone also reads a local `.env` (see `.env.template`).
3. **Claude seat** — synthesis / journal / falsification / evaluation drive the
   local `claude` CLI (`claude --version`), so run on a machine with an
   authenticated Claude Code seat (ADR-0009, local-first). Research-only runs
   (OpenRouter substrates) work without it. The seat is checked before a run
   dispatches anything, so an expired token is reported as a refusal rather than
   discovered after the research has been paid for. Nesting is fine: a `claude`
   child spawned from inside a Claude Code session runs normally, which is what
   makes calling this tool from an agent session work at all.
4. **Register as an MCP server** so agents get the `research` tool:
   `claude mcp add mantis-research --scope user -- mantis-mcp`.
5. **Verify** with no spend: `mantis research "smoke test" --dry-run` should print
   a manifest with `"ok": true`.

## Example

Ask for a default (`fast`) run:

> Use the research tool with question "What changed in ISO 20022 migration for
> Brazilian banks in 2025?".

It returns a handle at once; poll `research_status` and collect the result with
`resume=<outputs_dir>` as described under [Cost & latency](#cost--latency).

Escalate only when the extra checking earns its Claude-seat time:

> …and assurance "standard".

Start with `dry_run: true` to validate the pipeline end to end without spending
model calls, then drop it for the real run.
