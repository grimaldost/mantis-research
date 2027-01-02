# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); this project is
pre-1.0, so changes accumulate under **Unreleased** and are cut into tagged
releases (starting with 0.1.0).

## [Unreleased]

## [0.12.0] - 2027-01-02

### Changed

- **A resume of a dry run is a dry run.** Without `dry_run` repeated, `research(resume=...)` and
  `mantis research --resume` ran a dry run's directory for real, so collecting a detached dry run,
  as the skill says to collect a detached run, bought the research. It now buys nothing and says
  `dry_run: true`. **For callers:** to run it for real, make the original call again without
  `dry_run`.
- **A resume of a record that names no model is refused.** With neither a `substrates` list nor
  brief paths in it, a resume ran the default set. It now raises, naming what is missing, before
  any provider is called.
- **The plugin keeps its data in `~/.mantis`, wherever its folder is.** Only a plugin in Claude
  Code's cache did; one opened from a clone or a copy wrote `outputs/`, `state/`, `logs/` and
  `transcripts/` inside itself, where a harness that watches the plugin folder ends the session at
  the first file. The manifest now opens the server with `--plugin`. `MANTIS_HOME` still wins, and
  the command line, the server opened by hand and an installed tool keep the root they had.
  **For callers:** if you open the plugin from a clone, new runs no longer go into the clone. Old
  ones are not moved or deleted: set `MANTIS_HOME` to the clone to keep using them there, or move
  a run's `outputs/`, `state/` and `transcripts/` folders under `~/.mantis`. The refusal of a
  resume gives both ways for any plugin folder, and an empty `research_status` says where it
  looked. Used from the same clone, the plugin and the command line now have a `claude` lock each.
- **No call of the plugin writes in the plugin's folder.** The first research wrote the bytecode of
  the modules it was the first to import. With `--plugin` the stages are imported when the server
  opens, and no bytecode is written after that. The first opening still writes the `.venv` and
  bytecode; `docs/running-batches.md` says how to prepare the folder so that it does not.
- **A run's `name` must be the name of one folder.** `name` and `--batch-name` are refused before
  anything is bought when they hold a separator or another character Windows does not take, or are
  `.`, `..`, a device name, longer than 80 characters, or end in a space or a dot. Before, `../x`
  put the run outside `outputs/`, and `x/../y` put it in another run. **For callers:** choose
  another name; runs already there resume under any name.
- **The MCP server refuses a command-line argument it does not know**, on stderr and before it
  serves. It ignored them.
- **Both MCP tools refuse an argument they do not take.** The server dropped it and ran: a dry run
  asked for as `dryrun` or `dry-run` bought the research, and a misspelt `substrates` ran the
  default set. The call is now refused before anything runs, naming every unknown argument and the
  one it resembles, without its value, and the input schemas say `additionalProperties: false`
  (ADR-0009 amendment). **For callers:** a call that passed an extra argument unnoticed now gets a
  refusal: remove the argument, or spell it as the refusal suggests. `mantis research` already
  refused an unknown option.
- **The lock takes the January updates.** httpx 0.29.0, pydantic 2.14.4 and typer 0.29.3 reach a
  running copy, since the MCP server runs on this lock; the ranges the package declares do not
  change. pre-commit 4.7.0 and ty 1.5.0 reach only the development tools.
- **railform moves to the 0.5.0 release pin**, and the setup-uv pin to v10.4.2. The stubs in
  `scripts/git-hooks/` carry the message of the new release: arm the clone from the main checkout,
  once it has `.githooks/`.

### Fixed

- **The plugin's server could import a file of the open project.** It was opened with `python -m`,
  which looks for every module in the current folder first, and a plugin's server starts in the
  project that is open. A file there with the name of a module the server uses, such as
  `logging.py`, ran in its place, with what the server holds. The manifest now opens it with
  `python -P -m`. **For callers:** if you registered the server by hand with `python -m`, add the
  `-P`; `mantis-mcp` does not need it.
- **The reason of a refusal did not reach the MCP client.** Since 0.6.0 every refusal arrived as
  `Error executing tool research`: how to resume without buying the briefs again, a seat that is
  not signed in, a missing key, a wrong argument. Each now arrives in its own words, from both
  tools. So do two that had no words: a key check answered with 402, 429 or 5xx, and a
  `MANTIS_HOME` that cannot be used. Any other error arrives as `unexpected error (<type>)`, and its
  text stays in the server's log, since it can quote a request header or a provider's answer.
  **For callers:** what `claude` or `opencode` printed when it failed the check before a run is in
  the log and no longer in the refusal.
- **The client was sent other people's words in a run's `error`.** The `error` of a run, a stage or
  the sidecar, in a result, in progress and in `research_status`, is now mantis's own text. For the
  words of an exception, a provider, a process or a model's draft, it says what happened and that
  the text is in the run's `run.json`. **For callers:** read `error` there when you need it. The
  record also gains `told`, the text that is sent. Of a run recorded by an earlier release, no such
  text is sent.
- **`OPENROUTER_API_KEY` could end in the run's record and the log.** A line break or a curly quote
  pasted with it made the HTTP client quote the whole header in its error, and a provider or a proxy
  could send the key back in an answer. Spaces and line breaks around the key are now dropped, a key
  with any other character that no key has is refused before a request is built, and the key is
  taken out of every error and answer before they are recorded or logged. The transcript of a call
  still keeps the body of the answer as it came. **If you have seen `Illegal header value` in an
  error**, the key was written out with it: look for those words in `outputs/`, `state/` and
  `transcripts/` under the data root and in the server's log, delete what holds them, and replace
  the key.
- **A run moved to another data folder was reported where it used to be.** `research_status` gave
  the paths in the record, so a `resume` with its `outputs_dir` was refused. It now gives the folder
  the record was found in.
- **The server's log left out tracebacks.** Written to a pipe, as a plugin's always is, a logged
  exception read `"exc_info": true` and nothing more. On a terminal a traceback showed the local
  variables, request headers among them; it no longer does.
- **A resume dropped `primary` and `journal`.** The synthesis anchored on the first substrate and a
  requested journal was not written. The run record now keeps both. A record written by an earlier
  release takes their defaults.
- **A resume of a run recorded before 0.6.0 bought the default models.** Those records carry no
  `substrates` list, so a resume that had stages left ran `openai`, `deepseek` and `google`. The
  list is now read from the brief paths the record lists, in their order.
- **The sidecar turn ignored `runner.child_idle_timeout_minutes`.** It was always killed after 10
  minutes of silence, also with the window set longer or switched off.
- **A retry of the sidecar alone wrote the journal again.** A journal already written from the same
  synthesis is now kept.
- **`research_status` did not say that a run was a dry run.** Each run it reports now carries
  `dry_run`.
- **The skill said a working child is reported every 20 s of silence.** A child is heard only when
  it writes, at most once every 20 s. The skill now says so, and how to tell that a run is alive.
- **The docs promised parallel topics on every stage.** The machine's `claude` calls go out one at
  a time; `max_parallel_topics` and `--parallel` count on the paid research stage.

## [0.11.1] - 2026-12-27

### Fixed

- **`auto:openai` could pick a specialised, dearer tier.** The `openai` row took the newest
  `gpt-5` entry that was not a tier it listed for exclusion, so a tier it did not list counted as
  the flagship: with `openai/gpt-5.6-cyber` in the live OpenRouter catalog, at 2.5 times the
  flagship's price, `auto:openai` resolved to it. The row now requires the flagship tier's name,
  `-sol`, and `auto:openai` resolves to `openai/gpt-5.6-sol-pro` again. A generation that drops
  that name is not picked; with no `-sol` entry in the catalog, the pinned id is used.

## [0.11.0] - 2026-12-25

### Added

- **`mantis --version`.** It prints the line `mantis version` prints and exits 0; before, it was a
  usage error. The subcommand stays.

### Changed

- **Breaking: a pair of briefs that could not be compared is `null`, not 0.0.** `retrieval_overlap`
  scored a pair with a brief that links no page 0.0, the number two briefs with different sources
  get. Its `jaccard` is now `null`, `max` is the highest measured pair and `null` when there is
  none, and the synthesis prompt says "not measured". The briefs are also read as text, as the
  synthesis stage reads them, so one with bare carriage returns counts the same sources in both
  places. **For callers:** handle `null` in `pairs[].jaccard` and `max` before comparing them.
  `run.json` files already written keep their 0.0; collecting a finished run recomputes the block.

### Fixed

- **The sidecar turn takes the local seat and reports.** It ran without the seat lock the synthesis and
  journal turns take, so it ran beside another run's turn, and its silence was not reported. It now
  queues like them, so a sidecar can wait for another run's turn, or for another topic of the same
  batch. The finished synthesis is recorded in the topic's state before that wait, so a run that dies
  in it resumes at the sidecar. The sidecar's own acquisition is not recorded as `seat_acquired_at`, so
  a stage re-entered only for its sidecar, with the journal off, adds no short turn to the seat-turn
  median. A measured turn now also includes any wait before the sidecar, so the expected start errs
  late when runs contend.
- **The research skill's cost figures are written in USD, without a dollar sign.** In a skill body a
  `$` before a digit is replaced by an argument of the call, so the amounts could reach the agent
  garbled.

## [0.10.0] - 2026-12-20

### Added

- **A parser for opencode's headless event stream.** `core/opencode_stream.py` reads the JSON lines
  `opencode run --format json` writes (opencode 2.2.5) into a summary: the prose a failure classifier
  may read (text parts, error messages and lines that are not JSON, never a tool's output), the text
  of the last step, whether the turn failed (an `error` event, or a last step that did not finish with
  reason `stop`, which is what a killed child leaves), the summed step cost, opencode's own session id
  (flagged when the events disagree) and the number of steps. It is pure and never raises. Recorded
  streams from opencode 2.2.5 against a local stub model are pinned under `tests/data/opencode/`.
  Nothing calls it yet: it is the response contract an opencode adapter will read.
- **The synthesis family can run on opencode (ADR-0013).** A new setting, `MANTIS_LOCAL_AGENT`
  (`claude`, the default, or `opencode`), chooses the local agent synthesis, journal passes,
  falsification and evaluation drive; the `claude` research stage and the `claude-prior` baseline
  stay on the Claude CLI. `interface/adapters/opencode_cli.py` drives `opencode run --standalone
  --auto --format json` (measured on opencode 2.2.5): the prompt on standard input, every call
  under a per-call agent carried in `OPENCODE_CONFIG_CONTENT` that denies everything and then
  allows the stage's tools (Write maps to opencode's `edit` permission) and its `add_dirs` folders,
  opencode's own session ids mapped to the ids the stages choose, and a resume of an id the adapter
  did not start refused before anything spawns. `MANTIS_OPENCODE_BINARY` names the native
  executable (a `.cmd` or `.bat` shim is refused at preflight) and `MANTIS_OPENCODE_MODEL` the
  `provider/model` used when a stage's model is a Claude alias; effort is not passed. Both adapters
  fill one Protocol, `interface/adapters/local_agent.py`. The shared spawn takes an optional child
  environment and standard-input text, which the Claude adapter does not pass: with the setting
  unset, every Claude-backed stage builds the same command line and the same spawn as before.
- **The synthesis family is tested end to end on opencode, and its losses are written down.**
  `tests/integration/test_opencode_stub.py` runs synthesis (turn 1, the sidecar, the journal turn
  resumed on turn 1's session), journal passes, falsification and evaluation through one opencode
  adapter on a real opencode 2.2.5 binary, against toolframe's local stub model in an isolated
  test home: no real model, and no request leaves the stub. It checks each stage's file and
  success, the published sidecar, the resume, the tools offered to each stage, that a folder no
  stage grants is refused, and the stub's log. The child gets only the test home's allow-list
  environment, and the test fails if anything in the real user's opencode folders changes during
  the run (compared by file status alone). It skips with its reason unless
  `MANTIS_TEST_OPENCODE_BINARY`, `MANTIS_TEST_TOOLFRAME_ROOT` and `TOOLFRAME_CRAFT_COLLECTION` are
  set, as on hosted CI. `docs/harness-portability.md` says what runs on opencode, what stays on
  the Claude CLI (the `claude` research stage and the `claude-prior` baseline) and each loss with
  its reason, from the recorded facts and the adapter's code.

## [0.9.0] - 2026-12-07

### Added

- **`retrieval_overlap` says how much each brief cited (T39a, additive half).** The block gains
  `briefs`: `{ <substrate>: { sources, bytes } }` for every brief that was read, where `sources` is the
  number of cited pages (counted as the pairwise scoring keys them) and `bytes` the file's size on disk.
  A reader can now tell two briefs that cited different pages from a pair in which one brief cited
  nothing. `pairs`, `max` and the `null` for fewer than two briefs are unchanged. The key is also in the
  MCP result; a run recorded before this change has no `briefs` in its `run.json`, and collecting such a
  run reports the key, rebuilt from the briefs on disk.

### Security

- **The lock takes opentelemetry-api 1.45.2**, which fixes the medium-severity advisory behind Dependabot
  alert #56. The development lock also takes ty 0.0.94; `seat_lock` and `async_seat_lock` are annotated
  `Generator[SeatHolder]` and `AsyncGenerator[SeatHolder]` instead of the deprecated
  `Iterator`/`AsyncIterator` forms, and an unused `ty: ignore` in `interface/cli/monitor.py` is removed.
  No behaviour changes.

### Changed

- **railform moves to the 0.4.0 release pin.** The `ci.yml`, `railform-tag-watch.yml` and
  `.pre-commit-config.yaml` pins name the commit the `v0.4.0` tag points at, the `.githooks/`
  wrappers are the 0.4.0 ones, and the `gate` job's `runs-on` line is the one `railform adopt`
  writes. The frame needs no new row: this repository sets neither key 0.4.0 removed
  (`private_refs.names_enabled`, `private_refs.names_file_env`). From this pin `railform
  private-refs`, in the hook and in CI, judges home-directory paths only: no project gate checks
  names, and that check takes an environment's egress hook, which railform does not ship. The new
  `pr-text` findings `unclosed-fence` and `carriage-return` apply to pull request bodies.

### Fixed

- **The synthesis turn is told the question (T49a).** Section c of the default synthesis template asks
  whether the briefs read the prompt the same way, but the prompt never carried the question, so the
  synthesizer found it by listing the run folder. The `## Sources to read` block now opens with a
  `<question>` block holding a new `{question}` variable, filled with the topic's title (the value the
  sidecar records as `question`; for a batch topic that is its title, not necessarily the research
  prompt the briefs received, so the label says "the run's question"). A custom template without
  `{question}` renders as before.

## [0.8.1] - 2026-11-01

### Security

- **The lock moves past its open security advisories.** certifi 2026.10.19 fixes the critical
  GHSA-6q48-6c7w-9gw2 (bundled emSign root certificates whose intermediate keys were compromised).
  It reaches a running copy: the MCP server runs on this lock, and its OpenRouter calls go through
  `httpx`, which verifies with certifi. msgpack 1.2.3 (GHSA-j586-36cw-2gc2, high), filelock 4.2.4
  and virtualenv 21.14.13 close the other open alerts; those three reach only the development
  tools. The same change takes pydantic 2.14.1, pytest-asyncio 1.4.0, ruff 0.17.1 and hypothesis
  6.170.1, and moves the `core-purity` job's setup-uv pin to v10.3.3.

### Changed

- **railform moves to the 0.3.0 release pin.** The `ci.yml`, `railform-tag-watch.yml` and
  `.pre-commit-config.yaml` pins name the commit the `v0.3.0` tag points at. The stubs in
  `scripts/git-hooks/` now also give the one-shot form (`git -c core.hooksPath=.githooks
  <command>`), and `.gitattributes` holds the marked region `railform adopt` owns (`.githooks/**`
  and `scripts/git-hooks/**` as `text eol=lf`), which replaces the two hand-written lines it
  repeats. The frame needs no new row.

### Fixed

- **`auto:openai` resolves to OpenAI's flagship tier, GPT-5.6 Sol.** The live OpenRouter catalog
  lists GPT-5.6 in three tiers created seconds apart: Sol (the flagship), Terra and Luna. The
  newest-`created` rule picked `openai/gpt-5.6-luna-pro`, the cost-efficient tier. The `openai`
  row of `OPENROUTER_FRONTIER` now demotes `-terra` and `-luna`, so the pick is
  `openai/gpt-5.6-sol-pro`, and the offline fallback pin moves from `openai/gpt-5.5-pro` to
  `openai/gpt-5.6-sol-pro`.

## [0.8.0] - 2026-10-24

### Changed

- **Repository mechanics come from railform, pinned at one commit.** CI is now a call to
  railform's reusable workflow (`grimaldost/railform`, 0.1.0) plus one `gate` job, which is the
  status the branch ruleset should require. The workflow runs the same pipeline as before (lock
  check, sync, format, lint, `ty`, the suite, on Ubuntu and Windows, Python 3.13), now over the
  whole tree for format and lint, and adds the private-reference and version-site checks, the
  branch-name rail on pull requests and the hook-wrapper check, and keeps zizmor. The hand-copied
  `scripts/changelog_currency.py` and `scripts/check_commit_message.py`, their tests and the
  `conventional-pre-commit` hook are replaced by `railform changelog-gate` and `railform
  commit-msg`/`commit-range`. The core-purity script stays as a pre-commit hook and as a kept
  `core-purity` job in `ci.yml`, which `gate` needs.
- **The git hooks moved to `.githooks/`** (mode `100755`, railform's wrappers). Arm each clone
  once with `railform arm`; a clone still armed to `scripts/git-hooks` fails its commits there,
  where stubs say so. The test suite no longer runs on every commit; CI runs it.
- **Release tags are judged daily and on every tag push** by `railform-tag-watch.yml`, beside
  the existing `tag-watch.yml`: annotated, on the release PR's merge commit, from `v0.7.2` on.

### Fixed

- **The latency figure no longer says a topic's substrates run concurrently.**
  The `research` skill and a code comment said the substrates run concurrently,
  so the research stage tracks the slowest one. They run one after another, so
  the stage takes about the sum of their durations (5–10 min for the default
  three) and each added substrate adds its own. Three field runs' timing tables
  agree. Only the wording changes; the stage still awaits each substrate in turn.
- **A real run after a same-name dry run runs every substrate.** In 0.7.1 a
  `research(dry_run=true, name=X)` followed by `research(name=X)` returned a
  run whose research stage exited 0 in under two seconds with no briefs and no
  cost, and whose synthesis then failed. The topic record said a dry run wrote
  it, but the per-substrate entries inside it said `done`, and the research
  stage skips a `done` substrate. A real run that finds a dry run's record now
  starts that topic from a fresh one.
- **A dry run over a run a real call started changes none of its records.** A
  dry-run `resume` of a finished run rewrote its `run.json` as `validated`, and
  its stages found every topic settled and did nothing. A dry run now starts
  each topic from a fresh record and walks every stage, and where a real run's
  record is on disk (`run.json`, the stage state, `progress.json`) it writes
  nothing over it; `--force` with `--dry-run` no longer clears state either.
- **Local `claude` turns no longer start in the calling project.** The
  synthesis, sidecar, falsification and other local-seat children inherited the
  MCP server's working directory, so in a real run the synthesis child read the
  calling project's CLAUDE.md, AGENTS.md, memory index and session anchor. Every
  child now starts in `~/.mantis/child-cwd`, one fixed empty directory, so that
  the journal and sidecar turns can still `--resume` the synthesis session. A
  new opt-in `context_dirs` parameter on the `research` tool (and
  `runner.context_dirs` in a batch config) names directories the children may
  read, passed to each as `--add-dir`; the run record keeps them for a resume.
  The data root is now always absolute, so a relative `MANTIS_HOME` still gives
  the children paths that resolve.
- **The research stage reports done only over the work it owes.** It exited 0
  with no brief on disk and no cost, and the failure surfaced only downstream.
  Before it reports done it now checks that every requested substrate has a
  brief on disk and a recorded cost, and otherwise fails as `research contract
  unmet`, naming the substrates. A substrate recorded `done` whose brief is gone
  is bought again when its topic is re-entered, instead of being skipped.
- **A failed stage says why in `run.json` and `research_status`.** A stage that
  exits non-zero carries `error` in its `stages` entry: the status and reason
  its topic record gives, such as `blocked_upstream: missing primary brief
  (openrouter:openai)`. The record used to say only the exit code. What `ok`,
  the exit codes and the incomplete-run refusal mean is unchanged.
- **A run with the journal turn off no longer leaves an empty `journals/`
  directory.** The synthesis stage created the journals directory and granted it
  to the synthesis turn even when the journal turn was disabled, which is the
  default for a request-level run. The directory is now created, and granted,
  only when the journal turn runs; a batch config that leaves it on is unchanged.

## [0.7.1] - 2026-10-08

### Fixed

- **Briefs keep the sources a search returns only as annotations.** Google's
  native search returned its sources only as API annotations, with redirect
  links, and wrote no links in its text, so in 0.7.0 the google brief had no
  source links and its `retrieval_overlap` pairs scored 0.0 with nothing to
  compare. Briefs now end with a `Sources` section listing the annotation
  citations the text does not already link, with Google's
  `grounding-api-redirect` URLs resolved to the real pages. A redirect that
  cannot be resolved is kept as it is and logged.

## [0.7.0] - 2026-10-08

### Added

- **`docs/mcp-troubleshooting.md`.** Records the `research` tool's field error
  classes from 2026-07-26 to 2026-09-26 (15 errors in 37 calls, each with the
  release that fixed it), the client's 1800 s idle limit and what resets it, why
  a tool error rate measures the transport rather than the run, and the checks
  an owner can run on the machine: the local seat, the plugin's virtualenv and
  the client's MCP logs. The skill now says to collect on `research_status`
  reporting `finished`, not on files appearing in the run directory.
- **A run records which web-search index each brief read.** The manifest,
  `run.json` and the MCP result carry `search_engines`, a map from substrate to
  `native`, `parallel`, `exa` or `perplexity` (`null` where web search is off for
  that substrate). Every write of `run.json` carries it, including the
  `dispatching` and `failed` records. Records written earlier read it as `null`,
  meaning unknown. A resume keeps the engines a run recorded, also for substrates
  still to run; resuming a record from before the field, it marks the substrates
  already done as `null` and gives the others today's assignment.
- **A run measures how much its briefs' cited pages overlap.** The manifest,
  `run.json` and the MCP result carry `retrieval_overlap`: `null` when fewer than
  two briefs are on disk (every dry run), otherwise the Jaccard overlap of each
  pair's cited URLs, rounded to three places, and their maximum. It uses the same
  URL extraction as the synthesis prompt, which until now was the only place the
  overlap was computed and so never reached the `research` tier. A pair near 1.0
  read the same sources, so its agreement counts as one confirmation.
- **`web_search_engine` is a validated config field.** A subsession entry may name
  `native`, `exa`, `parallel`, `perplexity` or `firecrawl`; any other value now
  fails validation instead of reaching OpenRouter. An entry that turns web search
  on without naming one is still sent as `native`.

### Changed

- **The default research substrates read three different search indexes.**
  DeepSeek and Google both searched through OpenRouter's `exa` engine, and across
  16 research-tier runs on 2026-10-07 they cited exactly the same pages in 10, so
  three cross-checks were two. `mantis research` now gives a vendor with native
  search (`openai`, `perplexity`, `anthropic`, `x-ai` and, new, `google`) its
  own, and every other vendor the next unused engine of `parallel`, `exa`,
  `perplexity`. The defaults `openai`, `deepseek`, `google` become `native`,
  `parallel`, `native`. When more substrates need an engine than the pool holds,
  two share an index and the run logs a warning naming them. Search costs move:
  Parallel is $0.005 per request against Exa's $0.007, while Google's native
  search is $14 per 1,000 queries and a request can issue several. The rule and
  the prices are in `docs/batch-config.md` and ADR-0012. Hand-written batch
  configs keep the engine they name; `config/example-batch.json` now uses
  `parallel` for DeepSeek and `native` for Google.
  `auto:<vendor>` resolution now skips `:batch` model variants for every vendor:
  they share the base model's `created` time and have no native search, so the
  pick between them depended on catalog order.

### Fixed

- **A blocking `research` call sends progress for every run event, and a
  keepalive while the run is silent.** Claude Code aborts a tool call after
  1800 s with no progress notification, and only progress resets that clock; a
  log notification does not. Of 15 `research` tool errors between 2026-07-26 and
  2026-09-26, 14 were that abort. The server sent progress only for events whose
  step advanced, so `thinking`, seat `waiting`, backoff and per-substrate events
  reached the client as log lines alone, and a phase that emitted nothing sent
  nothing. Every event now goes out as progress too: a step that advances is
  sent as itself, and anything else as a value strictly between the last step
  and the next, so values keep increasing and `total` is still the stage count.
  No value passes `total`, and only the run's end reaches it. While a blocking
  call waits, a keepalive progress notification (`still running: <last event>
  (<elapsed> s)`) goes out every 60 s. This covers the `research` tier, which
  blocks unless `detach=true` is passed, and `detach=false` on any tier. A
  detached call is unchanged: it returns at once.
- **A resume of a run this server is still running answers with the run's
  handle.** `research(resume=<outputs_dir>)` on a run the same server process
  was executing in a worker thread failed with `run X is still owned by a live
  process (pid N)`: the record's owner was the server itself, and the caller was
  given no next step. The server now keeps the runs its worker threads hold, from
  the run's `run_named` event until the worker returns, and a resume of one of
  them returns `state: "running"` with the run's identity (`outputs_dir`,
  `batch_name`), its `current_stage` and `stages` from the record, and a `note`
  to poll `research_status` until the run is finished and then resume to
  collect. It is not an error. A run owned by another live process, such as a
  CLI run or a different server, is still refused.
- **A `research`-tier result no longer lists a synthesis or sidecar path (breaking
  for callers that read them).** That tier has no synthesis stage, so the
  `outputs.synthesis` and `outputs.sidecar` paths in its manifest, `run.json` and
  MCP result pointed at files that are never written, listed beside real brief
  paths. They are now present only when the run's `stages` include `synthesis`,
  the rule `falsification` and `evaluation` already followed; a run whose research
  stage failed and so stopped before synthesis lists neither. The MCP result
  builder indexed `outputs.sidecar` before its missing-product check and would have
  raised a `KeyError` on the new shape; it, and `missing_product`, now treat an
  absent path on a run that owes a sidecar as a missing sidecar. ADR-0009 gains an
  amendment. **For callers:** test `produces_sidecar` (unchanged) before reading
  `outputs.sidecar`, and read `outputs.briefs` for a `research`-tier run. Records
  written earlier still carry the keys and still resume and report status.

## [0.6.1] - 2026-10-07

### Fixed

- **The README names only commands that exist (docs).** Its batch section taught
  `mantis status <config>`, which ADR-0010 folded into
  `mantis monitor --snapshot <config>` in 0.2.0, and the layout trees in the
  README and `docs/architecture.md` still listed `status` among the CLI's
  commands. Both now name `monitor --snapshot` and the commands the app
  registers. A new test, `tests/unit/test_doc_claims.py`, looks up every
  `mantis <command>` and `run <stage>` the README names, and both layout lists,
  in the typer app. No behaviour change.
- **The `research` tool's description names the `research` assurance tier.** Its
  `Parameters:` entry for `assurance` listed `fast | standard | high`, while the
  input schema, the skill and the README all offer `research`, which stops after
  the cross-model briefs and returns their paths and cost, with no synthesis and
  no sidecar. The entry now names all four tiers and says when `research` is the
  one to use (no local Claude seat), and a test holds it to the tier registry.
  The input schema is unchanged.

## [0.6.0] - 2026-10-07

### Added

- **`research_status` with no argument lists the runs.** A caller that had lost a
  run's `outputs_dir` had no way to find it from the server. `outputs_dir` is now
  optional (the schema loses only `required`, so every existing call is
  unchanged); without it the tool returns `runs`: each run directory under the
  data root that holds a `run.json`, newest first by `started_at` (the
  directory's modification time when a record has none). Each entry is the usual
  status projection plus `age_s`, `question_slug` and `batch_name`. At most 50 are
  listed and `truncated` counts the older ones; a record that cannot be read is
  listed with state `unknown` and a `detail` rather than failing the listing.
  The single-run status also reports `started_at` and `question_slug`. A
  finished run's record now keeps the `started_at` its `dispatching` record had
  (see Fixed), so a finished run sorts and ages by when it started.
- **A `research` result names its run.** The result of a blocking call, and of a
  resume, now carries `outputs_dir` and `batch_name` from the run manifest, so a
  caller can poll or resume the run without a second lookup. Both fields are
  additive.
- **A run queued for the local seat says how many runs are waiting and when it
  can expect its turn.** A queued run reported only `waiting`, with nothing about
  how long: in the field on 2026-09-27, runs that had finished research at 11:35
  and 12:22 were still queued at 13:15, and a caller could not tell a long queue
  from a stuck run. Each run waiting for the seat now keeps a ticket,
  `<pid>-<token>.json` (`pid`, `owner`, `since`), in a
  `claude-seat.lock.waiters/` directory beside the lock, and removes it when the
  wait ends, whether it took the seat or gave up; a ticket whose pid is no longer
  a live process is skipped by readers, which change nothing (a status poll
  stays read-only), and removed by the next run that joins the queue. A pid the
  operating system has since given to another process still reads as live, so
  such a ticket stays counted until that process ends. `research_status`
  for a run that holds a ticket, and the `detach` handle of a run whose tier uses
  the seat (not a dry run), carry `seat: { waiting, holder, expected_start_s,
  reason }`. `waiting` counts the runs queued now and `holder` names the run
  holding the seat. `expected_start_s` is `[early, late]` in seconds: early if
  this run is taken next (the holder's remaining time on the median seat turn),
  late if every other waiter goes first (one median turn each). The median is
  taken over the 20 most recent complete runs whose synthesis took the seat,
  from taking the seat to the end of the synthesis stage. That span includes the
  sidecar turn, which runs after the seat is released, so the range errs late.
  With no such run on record, `expected_start_s` is `null` and `reason` says so.
  There is no queue position: every waiter polls the lock every 5 s, and
  whichever polls first after a release takes the seat. On the handle, the range
  is for the run as if it queued now; it queues once its research stage is done.
  To feed the median, a stage records `seat_acquired_at` when it first takes the
  seat (a new `seat_acquired` run event), and a finished or failed run's `stages`
  entries keep `started_at` and `finished_at` (and `seat_acquired_at`) beside
  `exit_code`. The manifest the `research` call returns is unchanged.
- **The synthesis prompt shows how far the briefs share their sources.** Its
  independence note spoke only of shared training substrate. In one 2026-09-27
  batch, two of three briefs cited an identical set of five URLs and none of the
  third brief's ten, so "two of three agree" was one retrieval pool against
  another, and the synthesizer found that by counting links by hand. The
  synthesis stage now reads the URLs each brief links (inline links, angle
  autolinks and reference definitions; query string and fragment dropped;
  scheme, `www.` and a trailing slash folded, the key the sidecar already merges
  citations on) and computes the Jaccard overlap of every pair of briefs. The
  default template's independence note prints it through a new
  `{retrieval_overlap}` placeholder, one line such as
  `openrouter:deepseek / openrouter:google 1.00`, and its training-substrate
  sentence is rewritten to cover retrieval: agreement between briefs that cite
  the same URLs is shared retrieval, not independent confirmation. A custom
  synthesis template without the placeholder renders as before. The helper is
  the new pure module `core/retrieval_overlap.py`.
- **Each sidecar source overlap can say whether the source supports the
  briefs.** A `source_overlaps` entry could record that the briefs citing a
  source disagree with each other (`figures_conflict`), but not that they agree
  on something the source does not say. In the field on 2026-09-27, two briefs
  cited one repository and agreed on five named items its README does not
  contain, and the overlap read `figures_conflict: false`. `SourceOverlap` gains
  `source_check`: `confirmed`, `contradicted`, `shared_unsupported` or
  `not_checked`. It is model-authored, the merge carries it onto the recomputed
  overlap by normalized reference, and it reaches the MCP result's
  `source_overlaps`. The sidecar prompt's example shows the field, and one added
  line tells the sidecar turn to carry over a verdict the synthesis records and
  otherwise leave `not_checked`. Neither turn can fetch a page, so a verdict
  exists only where the synthesis settled it from what the briefs quote; the
  effect on real runs is checked on the next paid run. ADR-0003 gains an
  amendment; the synthesis playbook and the skill document the field.
  **For callers:** the field is additive with the default `not_checked`, so
  it needs no version bump of its own and every sidecar already on disk still
  validates. This release writes `sidecar_version` 3 (see the entry on sidecar
  paths).
  Filters on `figures_conflict` are unchanged. Read `not_checked` as unknown,
  not as clean. Every overlap a new sidecar writes carries the key, default
  included, so a consumer that rejects unknown keys must learn it: the 0.5.1
  schema itself forbids unknown keys and rejects such a sidecar.
- **A sidecar verification item can name the check that resolves it.**
  `verification_queue` items were free text, so every consumer re-parsed `claim`
  to decide what to check; one scripted pass over a queue resolved 5 of 7 items
  and caught a repository that does not exist (MANT-B19). `VerificationItem`
  gains two optional, model-authored fields: `check_kind`, one of `repo_exists`,
  `metric`, `license` or `url_resolves`, and `target`, the repository slug, URL
  or metric that check runs against. Both reach the MCP result's
  `verification_queue`. The sidecar prompt's example shows both keys, and one
  added sentence tells the sidecar turn to set them only when one of the four
  kinds fits and otherwise to omit both, because any other `check_kind` fails
  validation and costs a re-ask. `sources_disagree` keeps its meaning. The
  synthesis playbook and the skill document the fields.
  **For callers:** both fields default to `null`, so they need no version bump
  of their own and every sidecar already on disk still validates, its items
  reading `null` for both. This release writes `sidecar_version` 3 (see the
  entry on sidecar paths). Dispatch on `check_kind` when it is set and fall back
  to `claim` when it is `null`. Every verification item a new sidecar writes
  carries both keys, `null` included, and the 0.5.1 schema, which forbids
  unknown keys, rejects such a sidecar.

### Changed

- **MCP SDK 1.x → 2.x.** The server now builds on `mcp.server.mcpserver.MCPServer`
  (the 2.x name for `FastMCP`, whose module no longer exists) and the dependency
  floor is raised from `mcp>=1.28.1` to `mcp>=2.2,<3`, locked at 2.3.0. Callers
  that install this package into an environment pinned to `mcp` 1.x must move to
  2.x; the `mantis-mcp` entry point and the plugin launch command are unchanged.
  The two tools (`research`, `research_status`) keep their names and input
  schemas — a snapshot taken before the port is now a test, and an in-process
  client session lists both tools and completes a `dry_run` call. The 2.x SDK
  requires progress values to strictly increase, so the progress bridge no longer
  sends a progress notification for a step that does not advance the run (a stage
  start shares its step with the previous stage's finish); the log line for every
  event is still sent. The `<3` ceiling keeps a fresh unlocked install from
  meeting the next major's import break. Supersedes the Dependabot bump to 2.2.0,
  which failed `ty check src` on this module.
  **For callers:** an environment pinned to `mcp` 1.x cannot install this
  release; move it to `mcp>=2.2,<3`. Tool names, input schemas and result shapes
  are unchanged. A client that listens for progress notifications sees none for
  a step that repeats the previous one; every event is still sent as a log line.
- **Runtime data moved off the versioned plugin cache.** Run directories
  (`outputs/`, `state/`, `logs/`, `transcripts/`) and the seat lock now sit under
  a data root (`core/paths.py` `data_root`), separate from the project root that
  config lookup keeps using. It resolves to `MANTIS_HOME` when that is set (a new
  setting; `~` is expanded), to `~/.mantis` when the package runs from Claude
  Code's plugin cache, and otherwise to the project root as before: a checkout
  keeps writing at the repository root and an installed tool in the working
  directory. Before this, a plugin install wrote everything inside its own
  versioned cache directory, so each upgrade left earlier runs behind, pruning an
  old version deleted them, and two installed versions each held their own seat
  lock and could drive the one `claude` seat at once. Now every version queues on
  `~/.mantis/state/claude-seat.lock`. `research_status` gains a `data_root` field
  (additive). The legacy-layout progress fallback in `mantis monitor` reads the
  state root rather than the project root.
  **For callers:** for plugin users, runs written by 0.5.1 and earlier stay in
  `~/.claude/plugins/cache/<marketplace>/mantis-research/<version>/`, and Claude
  Code removes that directory when it prunes the version, so copy out any run you
  want to keep. Resuming one now fails the containment check, and the refusal
  names the two ways back: set `MANTIS_HOME` to that version directory and resume
  in place, or move `outputs/<run>`, `state/<run>` and `transcripts/<run>` under
  the data root and resume from there (a resume rebuilds every path from the run
  name, so the absolute paths in the moved `run.json` do not matter).
  `research_status` still reads an old run directory wherever it is.
- **A plain `research` call to a seat tier detaches, and a resume of a finished
  run collects.** `detach` was off by default, so a plain `fast`, `standard` or
  `high` call blocked for the whole run: research takes 5–10 min, then each
  local-seat turn about 7 min (median), queued on one seat for every run on the
  machine, which outlasts what an MCP client holds one tool call open for.
  `detach` is now `boolean | null` with default `null`, which means automatic: a
  run whose tier includes a local-seat stage detaches, and a `research`-tier run
  or a dry run blocks as before. An explicit `true` or `false` is honoured as
  before. A real (not dry-run) `resume` of a run that finished, a real run whose
  record is `complete` with every stage at exit 0 and a sidecar that did not
  fail, is a collect: it blocks and returns the full result whatever `detach`
  says, where `detach=true` used to answer it with another handle. A collect
  reads the run's record and the artifacts on disk and writes nothing, so it
  keeps the run's seat timings and its place in the run listing, and it does not
  need the local seat. A resume of a run with stages left to run (`failed`,
  `complete` with a stage that exited non-zero, abandoned, or a dry run's
  `validated` record) re-runs them and is not a collect: an explicit `detach` is
  honoured, and unset it detaches or blocks by the tier in the record, not the
  call's `assurance`. So is a run whose sidecar failed (`ok` true,
  `sidecar.status` `failed`, ADR-0011): its resume re-enters the synthesis stage
  for the sidecar alone, which is the recovery that run's refusal names. A run
  refused before it names itself (an unusable seat, an invalid argument) now
  raises that refusal from a detached call as well, instead of "did not name
  itself within 30s", and a detached resume that finds the run already finished
  returns its result. ADR-0009 gains an amendment recording this as a deliberate exception to
  its additive-only rule for the tool's result. The tool description gains a
  `detach` entry with those durations, held by a test to the constants
  `RESEARCH_STAGE_MINUTES` and `LOCAL_SEAT_TURN_MEDIAN_MINUTES` that the skill
  cites, and says a subagent caller keeps the detached default and collects with
  `resume`.
  **For callers:** a plain `fast`, `standard` or `high` call now returns a
  handle (`state: "running"`, `outputs_dir`, `batch_name`, the run's identity
  and a `seat` block) instead of the result. Poll `research_status` until the
  run is `finished`, then call `research(resume=<outputs_dir>)` to collect it,
  or pass `detach=false` to block as before. Callers that already pass
  `detach` see no change, except that a resume of a finished run now always
  returns the result. Read `ok` and `sidecar.status` before collecting: a resume
  of a run whose `ok` is false re-runs its failed stage, a resume of a run whose
  sidecar failed retries the sidecar, and on a seat tier either returns another
  handle unless you pass `detach=false`. Only a run that succeeded, with `ok`
  true and a sidecar delivered (or none owed), is collected.
- **The research prompt asks where each named source came from.** The default
  research template (`RESEARCH_REQUEST`, what `mantis research` and the
  `research` tool send every substrate) said only to mark anything unverifiable
  "Not found", and briefs attached confident figures (stars, versions, benchmark
  scores) to repositories and papers the model only remembered. That sentence is
  rewritten as one provenance rule, with no line added: for every named
  repository, paper, product or benchmark the brief says whether it was
  retrieved this turn or recalled from training, attaches no specific numbers to
  one it only recalls, and marks anything it cannot verify either way
  "Not found". A test pins the sentence. Whether briefs carry fewer wrong
  figures is checked on the next paid run.
- **Sidecar paths are relative to the run root, and `sidecar_version` is 3.**
  `sources[].path` and `synthesis_path` held absolute machine paths. A frozen
  sidecar copied to another directory or machine named files that were not
  there, and a consumer had to rewrite the paths by hand before the sources
  opened (MANT-B16). The runner now records both relative to the run root, with
  `/` separators, for example `openrouter/01-slug/openai.md` and
  `synthesis/01-slug.md`. The run root is the directory two levels above the
  sidecar file: the run's `outputs_dir` under the `batch` layout, and the data
  root under `legacy`. The field names and types are unchanged but their
  meaning is not, so the version moves from 2 to 3 under the schema's own rule
  for an incompatible change. `core/sidecar.py` adds two pure helpers:
  `run_root_of(sidecar_path)`, and `ResearchSidecar.resolved_paths(run_root)`,
  which joins v3 paths onto a run root and returns v1 and v2 paths unchanged.
  Versions 1 and 2 still validate. The sidecar prompt's example shows version 3;
  the runner stamps the version either way. ADR-0003 gains an amendment that
  also records the alternative not taken: additive `rel_path` fields with no
  bump. The source-check and verification-item entries above are additive on
  their own and need no bump, but this release writes 3.
  **For callers:** a sidecar written from now on carries `sidecar_version: 3`.
  A consumer that opens `sources[].path` or `synthesis_path` must join it onto
  the directory two levels above the sidecar file (for an MCP or
  `mantis research` run, the run's `outputs_dir`), or call
  `ResearchSidecar.resolved_paths(run_root_of(sidecar_path))`. Opened as it is,
  a relative path resolves against the consumer's own working directory and
  names the wrong file or none. Branch on `sidecar_version`: 1 and 2 keep
  absolute paths. The 0.5.1 schema accepts only versions 1 and 2, so a consumer
  that validates with it rejects a v3 sidecar. The MCP result's inline sidecar
  projection carries no paths and is unchanged.

### Fixed

- **A run that ended on an exception no longer reads as `running` forever.**
  `run_research` wrote `run.json` as `dispatching` and rewrote it only on the
  success path, so a stage that raised (rather than returning a non-zero exit
  code) left the record at `dispatching`. A detached run's worker thread died
  while the server's pid lived on, and `research_status` kept answering
  `running` for as long as that pid did. Every exit from the stage loop and the
  manifest build now writes a terminal record before re-raising: `status:
  "failed"`, `ok: false`, `finished_at`, the stages that completed, and an
  `error` string (the exception's `repr`, cut to 500 characters). The write is
  retried when Windows refuses the `replace` because a reader has the record
  open, and uses a temporary file per writer instead of the fixed `run.json.tmp`.
  **For callers:** `research_status` reports such a run as `state: "finished"`
  with `ok: false` and an additive `error` field, so the state vocabulary
  (`running` / `finished` / `abandoned` / `unknown`) is unchanged; read `ok`
  before collecting. `resume` re-enters a failed run like any record that is not
  `dispatching`. A record can now carry `status: "failed"` beside `complete` and
  `validated`.
- **`research_status` shows a live run's progress instead of `stages={}`.**
  `run_research` wrote `run.json` before its first stage and after its last, so a
  poller saw `stages={}` and `sidecar.status: "not_run"` for the whole life of a
  healthy run. In the field on 2026-09-27, 10 of 11 collectors polling detached
  runs saw nothing change for 45 minutes while briefs, syntheses and sidecars
  landed on disk, and gave up with `ok=false`. The record is now rewritten as the
  run moves: when a stage starts or finishes, when a research substrate's brief
  is written, and when a stage starts or stops waiting (queued for the local
  seat, or in a rate-limit backoff). The seat repeats its wait every 5 s; only
  the change into `waiting` is written. Each `stages` entry carries `state`
  (`running`, `waiting` or `done`), `started_at`, `exit_code` (`null` until the
  stage is done) and, once done, `finished_at`; the research stage also lists
  `substrates_done`, and the record names `current_stage`. These writes are
  best-effort: when Windows still refuses the `replace` after the usual retries
  because a poller holds the record open, the write is skipped and the next
  transition writes the whole state again. On the other side, `research_status`
  retries a read that Windows refuses while the record is being replaced, rather
  than answering `unknown`, which a poll meeting a write otherwise did (25 of 577
  polls under continuous writes). While the record says `dispatching`,
  `research_status` also returns an `artifacts` block read from the run
  directory itself — `briefs` (`openrouter/**/*.md`), `synthesis`
  (`synthesis/*.md`) and `sidecar` (`synthesis/*.sidecar.json`) — so a record
  that lags, or one written by an earlier version, still shows what is on disk.
  **For callers:** `stages` entries now exist mid-run with `exit_code: null`, so
  a collector must read an entry's `state` rather than take its presence as a
  finished stage. `current_stage` and `artifacts` are additive, and a finished
  record's `stages` entries keep `exit_code` (with the stage's timings beside
  it, see Added).
- **The skill's latency figure counts turns, not stages, and names the seat
  queue (docs).** `skills/research` said `fast` adds one local-seat turn,
  `standard` two and `high` four; counting the sidecar turn that runs inside
  synthesis the counts are 0, 2, 3 and 5 (one more when the journal is on). The
  bullet also did not say that every run on the machine queues its local-seat
  turns on one seat lock, so N questions that finish research together take
  about N times the synthesis time (27 to 85 minutes from research done to
  sidecar in the field). The skill now states both, and a test derives the
  counts from the tier registry. The research range and the median turn length
  it quotes are now the constants `RESEARCH_STAGE_MINUTES` and
  `LOCAL_SEAT_TURN_MEDIAN_MINUTES` in `research_service`. No behaviour change.
  Known gap, not changed here: the sidecar turn does not take the seat lock and
  reports no progress.
- **The synthesis and sidecar turns name each brief the same way, and the
  sidecar turn is told where the briefs are.** Resolving the briefs labelled
  every OpenRouter secondary a bare `openrouter`, so on a Path-B run the
  synthesis prompt's secondary block and its independence note read
  `openrouter:openai, openrouter, openrouter`, while the sidecar's `sources[]`
  named the same briefs `openrouter:<subslug>`. The sidecar turn, which builds
  `source_citations` from the briefs, was given only the synthesis path, and its
  `--add-dir` grant was the synthesis directory alone: in the field on
  2026-09-27 it spent 4 of its 16 tool calls finding the briefs, and its
  `substrate` labels matched `sources[]` only because the synthesis had renamed
  the substrates itself. An OpenRouter brief is now labelled
  `openrouter:<subslug>` when the briefs are resolved (`openrouter:single` for
  the one-file layout), and that one list feeds the synthesis prompt, the
  sidecar prompt and `sources[]`. `SYNTHESIS_SIDECAR` gains a `{brief_block}`
  placeholder, one `- [label] path` line per brief with the primary first, and
  tells the turn to read each brief for its inventory and to use the listed
  label as `substrate`. The turn may now read the OpenRouter output directory,
  and the Claude and Gemini output directories when a brief lives there. A batch
  whose own synthesis prompt reads `{secondary_block}`, `{gemini_block}` or
  `{substrate_list}` now sees the subslug labels there too.
- **A resume of a finished run asks for that run's own substrates.** The
  terminal record of a `complete` run was the manifest, which lists no
  substrates, so resuming a run whose research stage had exited non-zero ran it
  with the default set (`openai`, `deepseek`, `google`) and bought briefs from
  models the caller had not asked for. The record also dropped `started_at`, so
  the run listing fell back to the directory's modification time, which any later
  write moves. A `complete` or `validated` record now keeps `substrates` and
  `started_at`, as the `dispatching` and `failed` records already did. A collect
  of a record written before this reads the substrates off the brief paths.
  **For callers:** both fields are additive in `run.json`; the manifest the
  `research` call returns is unchanged.

## [0.5.1] - 2026-09-13

### Changed

- **ruff 0.15.12 → 0.16.5.** This repo's explicit `select` list absorbs almost
  none of the new version's changed defaults; the bump surfaced one lint
  error and one formatting drift. `core/model_policy.py`'s
  `resolve_openrouter_model` built its "no vendor" `notes` entry as a bare
  implicit string concatenation inside a one-element tuple — ambiguous with a
  missing comma, which is what the new `ISC004` check flags. The two literals
  are now wrapped in their own parentheses (ruff's own suggested fix); the
  message text is unchanged. `scripts/check_commit_message.py` had drifted
  from the 0.16 formatter's line-fitting change — it sits outside `ruff
  format --check src tests`'s CI scope, so nothing caught it until now — and
  is reformatted with no logic change.

## [0.5.0] - 2026-09-13

### Added

- **Hosted CI.** Every push to main and every pull request now runs the gate
  battery — lock check, formatting, lint, `ty`, the suite, core purity — on
  Ubuntu and Windows (`.github/workflows/ci.yml`). Until now the pre-commit
  hook was the only mechanical gate, its own comment said so, and
  `--no-verify` had nothing behind it. A PR-only changelog-currency job
  (`scripts/changelog_currency.py`, ported from keel's working gate) fails a
  diff that touches `src/`, `scripts/` or `skills/` without a `CHANGELOG.md` entry or a
  `Changelog: none (<reason>)` declaration — the rule this file's own
  convention stated but nothing enforced. A version arm on the same job fails
  a PR whose release cut moves the newest heading backwards; the version-site
  equality tests then hold every copy to that heading in the same run.
- **The suite joined the commit lane, and the message got a gate.** The hooks
  ran ruff and the purity check but not the tests, so a commit that broke the
  suite passed them — "pre-commit plus these commands are the gate" was half
  manual. The hermetic suite (~17 s) now runs on every commit, and a new
  checked-in `scripts/git-hooks/commit-msg` hook holds messages to
  Conventional Commits and rejects AI-attribution lines — Co-Authored-By
  trailers and standalone generated-with lines alike
  (`scripts/check_commit_message.py`, test-covered like the other gates) —
  wired through the same `core.hooksPath` install as the existing hook.
- **Version sites agree by test, not convention.** `test_plugin_manifest.py`
  asserted only that the plugin manifest *has* a version; the release
  checklist called the copies "kept in sync by convention". It now asserts
  `pyproject.toml`, `.claude-plugin/plugin.json`, the `uv.lock` root-package
  entry, and the newest CHANGELOG release heading name the same version, so a
  drifted copy fails the suite instead of shipping.

### Fixed

- **One long output line killed the synthesis turn after it was paid for.** The
  shared streaming runner read the local-seat child with
  `asyncio.StreamReader`'s inherited 64 KiB line cap, so a Claude turn that
  echoed its own synthesis onto a single line raised
  `ValueError: … chunk … limit` — reproduced 2 of 2 in one report and 7 of 7 in
  a later wave, always after three research briefs and a full synthesis were
  already on disk. The runner now declares its own ceiling
  (`STREAM_LINE_LIMIT_BYTES`, 16 MiB) on the spawn, and a contract test feeds a
  200 KB single line through the real reader.

- **The two serving surfaces disagreed about what a run delivered.** Making
  `ok` report the stages (below) left `mantis research` exiting **0** on a run
  the MCP tool refuses with `IncompleteRunError` — the CLI still read `ok` as
  "the product exists". The judgement now has one producer,
  `research_service.missing_product`, which answers whether a run owes a
  sidecar it does not have and why; the MCP refusal builds its blame line from
  it and the CLI derives its exit code from it, so a change to one is a change
  to both. `tests/integration/test_surfaces_agree_on_completeness.py` asserts
  the two agree over every manifest shape.

  `mantis research` gains **exit code 3**: every stage passed and the sidecar it
  owed is missing, with the reason on stderr. Deliberately not 1 — `ok` is
  genuinely true about the stages in that case, so folding it into the
  stage-failure code would discard the distinction ADR-0011 exists to draw;
  deliberately not a reuse of 1 for a failed *stage* either, since scripts key
  on that today. 0 was the defect.

- **A failed sidecar reported a complete synthesis as a failed run.**
  `run_attempt` returned one `AttemptResult` for Turn 1 and the sidecar loop
  together, so a sidecar that would not validate marked the topic FAILED,
  stopped the pipeline before falsification, and sent the retry back to
  regenerate a synthesis that was finished and paid for — three reports, 45 to
  63 KB of good output each time. The two outcomes are now separate
  ([ADR-0011](docs/adr/0011-two-outcomes-per-synthesis-run.md)): the attempt
  succeeds on the synthesis document, and the sidecar's own result is recorded
  on `SynthesisState.sidecar_status` / `sidecar_error` and reported as a
  `sidecar` block on the run manifest and the MCP result. A topic whose sidecar
  failed is DONE but not *settled*, so re-entering the run buys the sidecar turn
  alone rather than the synthesis.

- **The published sidecar could be read half-made.** The model wrote its JSON
  straight to `<stem>.sidecar.json`, so between its write and the runner's merge
  the file existed with `sources: []` and `provenance: {}` — and a watcher keyed
  on its presence read that as finished. The model now writes
  `<stem>.sidecar.draft.json` and the runner renames the merged document into
  place, so the published path holds a whole document or nothing.

- **A retry re-bought a synthesis that was already on disk.** The idempotent
  re-entry guard reads `state.synthesis_bytes`, and that was assigned *after*
  the Turn-1 adapter call — so a turn that ended by raising, which is what a
  stream-limit overrun does once the model has written the document, unwound
  past the assignment. The next attempt read "file on disk, no recorded size"
  as "no brief yet" and regenerated it, which is the field's byte-level
  evidence (60,542 B → 57,271 B, 11 sections → 14). Turn 1's product is now
  recorded from disk in a `finally`, against a fingerprint taken before the
  turn, so the record cannot be skipped and a document an earlier run left
  behind is never adopted as this turn's work.

- **A deterministic stream failure bought three attempts.** A stream-limit
  overrun is the same on every attempt, but nothing classified it: it reached
  the orchestrator's unexpected-exception path, which recorded the exception
  only in `error` while the classifier reads `error_output`, so every crash
  drew the transient budget. In one wave that was three attempts and roughly 50
  minutes per run, spent after the work was done. `classify_failure` now
  recognises asyncio's own stream-limit texts as `PRECONDITION` — one attempt,
  no backoff — and a crashing attempt carries its exception text into the field
  the classifier reads, without losing it from `last_error`.

- **The MCP research tool died at dispatch on unix hosts.** First run of the
  new ubuntu CI leg: the orchestrator wires SIGINT with
  `loop.add_signal_handler`, which unix accepts only on the process's main
  thread — and the MCP server runs every research call on a worker thread
  (`asyncio.to_thread`, the detach thread). The Windows arm of the same
  function already suppressed its main-thread refusal; the unix arm never got
  the equivalent, so the suite this repo only ever ran on Windows could not
  see it. Signal wiring is now skipped off the main thread on both platforms
  — there is nothing to wire there; Ctrl-C reaches the server's own loop,
  which owns shutdown for the runs it hosts.
- **A raw JSON config string crashed the loader on unix.** `load_batch_config`
  probes its string argument with `Path.exists()` to decide path-versus-JSON,
  and a JSON document longer than the filesystem's name limit makes that probe
  raise `ENAMETOOLONG` on Linux where Windows answers False. The probe now
  treats an unstatable string as what it is — not a path.

### Changed

- **CI workflow token scoped to read.** The workflow declared no
  `permissions:` block, so its `GITHUB_TOKEN` carried the default writable
  grant; both jobs only check out the repo and run local commands, and the
  token is now `contents: read`.
- **Release ritual tightened.** CONTRIBUTING now states what practice mostly
  already did: the release commit is metadata-only (CHANGELOG roll, the two
  version copies, `uv.lock`) — the 0.4.0 release commit carried the whole
  detach feature, which is the slip this rule closes — and the tag is
  annotated on the release PR's merge commit, with the exact command given.

## [0.4.0] - 2026-08-28

Everything the 0.2.0 delivery-envelope wave promised shipped, and the envelope
still did not close: across every recorded transcript, 18 of 18 non-dry-run MCP
calls hit the client's ceiling and none returned. This release is what a triage
delta over the two releases since found — including that one of 0.2.0's own
fixes had become the largest single cause of failure.

### Fixed

- **The child watchdog measured total runtime, and killed healthy work.** It
  reads the spawned child's stdout line by line and kills it after 600 s
  without one, but the child was spawned with `--output-format text`, which
  emits nothing until the turn ends. So the "silence" clock was a cap on
  runtime, and its ceiling sat below the real duration of **66 of the 237**
  local-seat stages this tool has completed (min 131 s, median 429 s, max
  2601 s). In the field on 2026-08-23 it produced 12 attempts and zero bytes
  across four runs. Measured on `claude` 2.1.251 with the adapter's own read
  pattern: under `text` the longest gap between lines was 11.8 s of a 16.1 s
  run; under `stream-json` it was 3.7 s, and that gap was startup.

  The fix is not the default string. The format and the timeout were chosen for
  different reasons, lived on one dataclass, and nothing related them. Output
  cadence now travels with the format, `run_streaming` requires the caller to
  declare it, and pairing a silence watchdog with a child that is mute by
  design raises instead of being configured. (MANT-B58)
- **A retry could only spend time.** Retry count is now a function of the
  failure's class: a rate limit is transient, so waiting is the fix; a watchdog
  kill is not, and retrying an abandoned child spawns a live tree beside the one
  still running. Both are `PRECONDITION` and get one attempt rather than three.
  The classifier could not have known — it scanned the child's *output*, so the
  one failure that produces none read as generic and drew the transient budget.
  The producer now declares the kind, with the text scan as the fallback. A
  retry also mints its own session: reusing the dead one made two of three
  retries in the original incident die on `Session ID ... is already in use`
  rather than on the cause, destroying the evidence of the failure being
  retried. (MANT-B59)
- **The seat wait reached nobody, and outlived its child.** `seat.py` emits a
  `waiting` event on every poll, with a comment saying it reaches an MCP client;
  the one call site that acquires the seat passed no callback, so the emit was
  unreachable. Four runs queued behind each other across 2.5 hours in silence.
  The reap after a kill was also unbounded while the seat lock sat on the
  enclosing exit stack, so a child that resisted termination held the machine's
  single seat — one attempt recorded `turn_1_duration_s: 4502` against a 600 s
  watchdog. The wait is bounded and an unreaped child is reported by pid; its
  exit code is no longer invented either, since `returncode or 0` read a child
  that is still running as a clean exit. (MANT-B63)
- **Two concurrent runs could share one state tree.** A run was named after the
  question's first 48 characters plus a timestamp to the second, and its
  directory was created with `exist_ok=True`. On 2026-08-23 four of five
  questions carried a shared preamble and were dispatched within ten seconds:
  five requests, three directories. That is not a lost run but a misattributed
  one — the correctness class the sidecar's `question` field was added to close.
  Names now carry a random suffix, the run root is claimed with
  `exist_ok=False`, and an explicit `--batch-name` landing on an existing run is
  accepted only for the same question. (MANT-B62)
- **A dry run reached the network and overstated what it did.** The model
  resolver asked the live OpenRouter catalog for every subsession with no
  dry-run guard, so the free validation pass was a DNS lookup away from that
  claim being false; it is now fetched only on a real run, and hoisted out of
  the loop. A dry run also settled its record as `status: "complete"` beside
  paths nothing had written, and now records `validated`. (MANT-B64/B65)

### Added

- **`assurance: "research"`** — the cross-model briefs and their cost, with no
  local-seat stage and no seat probe. `assurance` was naming two different
  things, how much checking the answer gets and which stages run, so "just the
  research" could not be asked for and every tier ended in a synthesis that
  cannot finish inside an MCP client's window. This is the tier that ran where
  the others could not on 2026-08-23. The serving path's sidecar refusal learns
  the difference: a manifest records whether a sidecar was owed, and absence
  reads as owed, which is what every earlier tier meant. (MANT-B60)
- **`detach` on the `research` tool, and a `research_status` tool.** A single
  tool call cannot outlive the client's ceiling and a full run usually does.
  `detach: true` returns the run's identity immediately; `research_status`
  reports state, per-stage exit codes, cost and output paths by reading the
  artifacts that already exist, and reports a failed run rather than raising at
  a caller who only asked how it went. The blocking default is unchanged, so no
  existing caller is affected. A detached run is bound to the server's lifetime;
  a run lost with its session is re-entered through `resume`. (MANT-B61)
- **A `name` argument on the `research` tool**, and an inline
  `RESEARCH QUESTION (<key>)` marker the slug prefers, so questions sharing a
  long preamble are distinguishable. (MANT-B62)
- **A per-request acceptance journal** at `logs/requests.jsonl`, written before
  any run directory exists. One 2026-08-23 caller waited its full window for a
  run with no trace anywhere on disk. (MANT-B62)
- **The local seat's cost is recorded.** The seat is a subscription, so nothing
  metered it per run; the `stream-json` result line carries `total_cost_usd`.
  (MANT-B58)
- **A `thinking` run event.** Progress bridging shipped in 0.2.0 and did reach
  the MCP path, but nothing was emitted between a stage starting and finishing,
  so the longest phase of a run was still silence. A local-seat stage now
  reports roughly every 20 s while its child works. (MANT-B58)
- **The test suite cannot reach a live provider.** The guard refuses at the HTTP
  send and the child spawn rather than at their callers, and derives from
  `BaseException` because the orchestrator catches `Exception` twice on the
  attempt path — a catchable guard would turn a hermeticity breach into three
  retries. Turning it on is what found the dry-run network call above. A green
  suite had previously concealed a real, paid, eight-minute production run.
  (MANT-B65)
- **A Definition-of-Done clause**: a claimed liveness or timing property ships
  an offline adversarial repro, and prose and test cite the same constant. 0.2.0
  declared the idle-timeout lineage closed on a deferred paid run that was never
  bought, and production found the lineage open twelve days later. (MANT-B65)

### Changed

- **`skills/research/SKILL.md` § Cost & latency**, rewritten shorter than it
  was. It told an agent that "a silent minute means something is wrong; silence
  is no longer the normal case" — false in two places at once. It now says a
  local-seat stage is silent while the model thinks, quotes the cadence the code
  actually emits (pinned by a test), teaches the detached shape, and carries the
  measured cost band of $0.15–0.50 for a focused technical question rather than
  $1–6. The README's band is recalibrated with it. (MANT-B64)
- **`session_id` moves onto `TopicState`.** Six state classes declared it
  identically and the retry contract has to be able to clear it. Additive and
  Optional under invariant I4; historical state files load unchanged.


## [0.3.0] - 2026-08-12

Two defects found in real field use on 2026-08-11, both in the gap between what
a run reported and what it had actually produced. One let a dry run settle a
topic, so a real run under the same batch name skipped the work and reported
success over an empty tree. The other let the primary serving path hand back
research briefs, with the synthesis and its sidecar missing, in a shape a caller
reads as an answer. Neither announced itself: the first surfaced as a downstream
failure pointing at the wrong stage, the second as a research result that was
quietly half a product.

Minor rather than patch: the state schema gains a field, `--dry-run` no longer
leaves a topic looking finished, and the `research` tool now raises where it
previously returned. Existing state files and past runs are unaffected —
the new field is additive and Optional under invariant I4.

### Fixed

- **A briefs-only run is reported as a failure instead of returned as a
  result.** The `research` MCP tool assembled its result from whatever the run
  left behind, so a run whose synthesis stage failed came back as a structured
  object carrying three real brief paths, a `synthesis` and `sidecar` path that
  pointed at nothing, and a `sidecar_available: false` next to an `ok` flag —
  a shape an agent has every reason to read as an answer. It happened in the
  field on 2026-08-11: `outputs/vf-selfverif-live/run.json` records `synthesis`
  at `exit_code: 1`, and the transcript beside it ends `Failed to authenticate.
  API Error: 401 OAuth access token has expired`. The epistemic sidecar **is**
  the product (ADR-0003), so a live run that produced none now raises
  `IncompleteRunError`, naming the missing sidecar, the stage that did not
  deliver it, and the run directory to pass back as `resume` — the briefs are
  already paid for and must not be bought twice. A dry run is exempt on the
  manifest's own `dry_run` flag, which now travels to the caller.
- **The local Claude seat is checked before anything is dispatched.** Every
  assurance tier ends in a stage that drives the machine's authenticated
  `claude` CLI, but nothing asked whether that seat was usable until the
  synthesis stage reached its own preflight — which is *after* the OpenRouter
  research stage has run and been paid for. Three runs on 2026-08-11 bought
  their briefs and only then found the seat's token had expired; the briefs are
  still on disk and the syntheses were never written.
  `require_local_claude_seat` now probes the seat up front for any tier
  containing a `LOCAL_SEAT_STAGES` member and raises
  `LocalSeatUnavailableError` naming the precondition, so a run that cannot
  deliver its product stops before it spends. The probe is the `SeatProbe`
  Protocol (`core/stage.py`), so the check is testable without a seat.
  Nesting is **not** the precondition: a `claude` child spawned from inside a
  Claude Code session runs normally, confirmed end to end on CLI 2.1.228 with
  `CLAUDECODE=1` set (synthesis and sidecar turns both exit 0), so nothing
  scrubs the parent's environment for the child.
- **A dry run can no longer be mistaken for a completed run.** `--dry-run`
  short-circuits every adapter but the orchestrator still wrote terminal
  `status: "done"` into the batch state directory, so a real run under the same
  batch name skipped every topic: the stage reported `exit_code: 0` and the
  manifest listed brief paths that did not exist, and the only visible symptom
  was a downstream synthesis failure pointing at the wrong stage. `done` is
  skippable precisely because it means the artifact is on disk, so this was
  invariant I5 read backwards — resume is "re-run the same command", and the
  state directory was lying to it. Every record now carries `dry_run`, which
  says which kind of run wrote it; `TopicState.settled` — the query the
  orchestrator skips on — disregards a `done` a dry run wrote, and a real run
  clears the marker it inherits, so the tree self-corrects on the next live
  invocation. The run manifest and `run.json` carry `dry_run` for the same
  reason: every path under `outputs` is where an artifact goes, not proof one is
  there. Additive and Optional under invariant I4 — the field is absent from
  every historical state file, which reads as "a real run wrote this".

## [0.2.0] - 2026-08-11

The delivery envelope around the research output. Every **Now** item in
`docs/backlog.md` closed: the pipeline reports progress over its own primary
transport, no internal wait outlasts the caller, a run is named before it
dispatches and resumable after an interruption, a mute child is killed rather
than left in flight, and the sidecar carries the question and typed source
provenance. The synthesis prompt stops describing a pipeline that no longer
exists.

`mantis status` is gone — see **Removed**.

### Changed

- **The sidecar carries the question, and the write is gated** —
  `sidecar_version` 2. `ResearchSidecar` had no `question` field at all, so
  seven of seven sidecars across two runs were unusable as a citation surface
  and an unidentifiable run's sidecar could be adopted as the answer to a
  different question. The runner now fills `question` verbatim from the topic,
  and `require_complete()` fails the synthesis stage when `question`,
  `generated_at` or a non-empty `sources` is missing rather than shipping a
  hollow artifact. Additive under invariant I4; `sidecar_version: 1` documents
  on disk still validate. (MANT-B06)
- **A run is named before it dispatches.** `run_research` minted `batch_name`
  and the run directories before dispatch but returned them only in the final
  manifest, so an aborted call could not say whether it had spent money or
  written anything, and a completed run on disk could not be matched to the
  question that produced it — a correctness hazard, not only a lost run. It now
  writes `outputs/<batch_name>/run.json` (`status: "dispatching"`, rewritten to
  `"complete"` at the end) and emits a `run_named` event before the first stage.
  `run_research` takes an `on_event` callback and the manifest carries
  `question_slug` and `outputs_dir`; `mantis research` prints the run's identity
  to stderr as soon as it exists. (MANT-B03)
- **Source provenance has a typed home** — `source_citations` (a per-substrate
  citation inventory) and `source_overlaps` (which substrates cited the same
  artifact, who never cited it, and whether they read incompatible figures out
  of it) on the sidecar, with `source_overlaps` surfaced in the MCP projection.
  `SourceRef` typed only `label / path / model_id / bytes`, so the pipeline's
  sharpest measured result — two substrates citing the identical URL with
  incompatible figures while a third never cited it, indicting the source —
  could only be narrated, improvised into `Divergence.substrates` as free text.
  Overlap membership is recomputed by the runner from the inventory; the model
  supplies the conflict judgement alone. (MANT-B07)
- **The `research` MCP tool defaults to `assurance: "fast"`** (was `standard`).
  `standard` and `high` stay as explicit escalations; the tier is a choice about
  how much checking the answer needs, not about how long the call takes.
  `mantis research` on the CLI keeps its `standard` default — a shell caller has
  no idle window to fit inside. (MANT-B04)

### Added

- **`mantis research --resume <run-dir>`, and a `resume` argument on the MCP
  tool.** Invariant I5 already promised per-stage resumability and the state
  files already delivered it — both runs that died at the client timeout had
  written their per-model briefs — but nothing consumed that state, so recovery
  meant harvesting the briefs by hand every time. Resume reads the run's own
  record for the question and settings (nothing to retype, nothing to silently
  disagree), skips what finished, and refuses a run whose owner process is still
  alive. The offered directory must be *strictly* contained by the outputs root,
  the same containment rule the sibling series engine resumes under. (MANT-B13)

### Removed

- **`mantis status` is folded into `mantis monitor --snapshot <config>`**
  (ADR-0010). Two commands reported run progress — a follower and a snapshot —
  answering the same question in two shapes, on a batch path with no live
  consumers. There is now one progress surface; `interface/cli/status.py`
  becomes `interface/cli/snapshot.py` and `status_cmd` becomes
  `print_snapshot`. `mantis monitor` with neither a stage nor `--snapshot`
  exits 2 naming both. (MANT-B43)

### Fixed

- **The `research` tool reports progress instead of going silent.** The handler
  never accepted a request context and never reported anything: the whole
  multi-stage run hid behind one `asyncio.to_thread` await, so a client saw
  silence from call to return and answered it the only way a client can — by
  giving up. Six MCP invocations aborted at the 1800 s idle window while the
  same questions succeeded 3/3 over the CLI. The handler now takes the FastMCP
  `Context` (injected, not an agent-supplied parameter) and a `RunEvent` bridge
  carries the run's boundaries onto the session's loop: the run being named,
  each stage starting and finishing, each research substrate starting and
  finishing, and a heartbeat every 10 s inside any backoff. A broken listener
  cannot fail a run. (MANT-B01)
- **The evaluation rubric scores what a Path-B run produces.** The stage has run
  once in 19 runs and that record is a vacuous-gate signature — verdict PASS,
  Q = 0.944, all three gates untriggered, five of six criteria at 3/3. Criterion
  C5 scored the presence of a `§ 7` section that only the retired Path-A
  scaffold produced, and scored 3/3 against a synthesis that could not contain
  one. Fixed by inspection: C5 now scores actionable content rather than a
  section, the `claude-original` / `gemini-originals` source blocks become one
  N-peer-brief block, and the hardcoded `claude-opus-4-7` evaluator literal (the
  model overrode it in the one real record) is gone. Whether the gates can
  reject a deliberately degraded synthesis is still the open measurement, and
  the stage's retirement stays conditional on it. (MANT-B14, partial)
- **The synthesis prompt describes the run it is actually in.** The Path-B pivot
  reached the code and the docs but never the prompt bodies: `SYNTHESIS` still
  opened "merge two LLM-produced briefs", asked for divergences "between the
  Claude and Gemini briefs", asserted "the structure follows Claude's brief",
  explained a Gemini router quirk, and closed with an independence paragraph
  describing one model integrating its own brief plus a cross-check. On a
  default three-substrate run none of that was true — the model was told a false
  story about its own inputs on every run, and every synthesis in one six-topic
  batch independently detected and corrected the label mismatch. The template is
  now substrate-neutral, takes its brief count, labels and substrate list from
  the run, and carries a hard rule that agreement on a **named artifact** no
  brief traces to a verifiable primary source is a co-hallucination flag rather
  than corroboration — covering repository slugs, package names and URLs, not
  only citations. It came out shorter than it went in. The playbook is rewritten
  with it, and `tests/unit/test_synthesis_prompt.py` holds the neutrality.
  (MANT-B05)
- **Spawned local-seat children have a liveness contract.** No timeout, kill or
  wait-for existed on the main CLI spawn, so a child producing zero output left
  its topic `in_flight` with `last_error: null` indefinitely — three synthesis
  children ran mute for 75+ minutes, the falsification children that spawned
  against their never-written artifact hung identically, and all six were killed
  by hand. Three additions, in the shape the sibling series engine already uses
  rather than a second design: a watchdog on **silence** (`runner.child_idle_
  timeout_minutes`, default 10) that kills a mute child and fails the attempt
  with a reason; an explicit seat lock at `state/claude-seat.lock` carrying the
  holder's PID, so concurrent runs queue visibly and a lock left by a dead owner
  is reclaimed rather than waited out; and a `dead` topic status, distinct from
  `failed`, set when a topic's recorded `owner_pid` is no longer a live process.
  `dead` is not `done`, so such a topic is still re-attempted (I5). (MANT-B08)
- **A backoff can no longer outlast the caller.** `rate_limit_backoff_minutes`
  defaults to 30, exactly the MCP client's 1800 s idle window, so a rate-limited
  substrate guaranteed the abort at every assurance tier. `RetryPolicy` now
  carries `caller_idle_budget_seconds` (default 1500, configurable under
  `runner`, `null` to disable) and waits `min(backoff, budget / 2)`. (MANT-B02)
- **The pre-commit gate is installed in a form that runs.** `.git/hooks/` held
  only the stock samples: `pre-commit install` writes a hook that calls the bare
  `pre-commit` shim, which Application Control blocks on the development
  machine, so the project's only enforcement layer was advisory. The hook is now
  checked in at `scripts/git-hooks/pre-commit`, invokes
  `uv run python -m pre_commit`, and is wired with
  `git config core.hooksPath scripts/git-hooks`. (MANT-B11)

- `mantis version` reported a stale number. `mantis_research.__version__` was a
  hand-maintained third copy of the version, left at `0.1.0` while
  `pyproject.toml` and `.claude-plugin/plugin.json` moved to `0.1.2`; it now
  reads the installed distribution's metadata, so a release bump touches two
  files rather than three. `CONTRIBUTING.md`'s release checklist is updated to
  match, including the `uv lock` / re-sync step the derived version needs.
- `config/example-batch.json` set `web_search: true` on its Sonar entry and
  pinned the `auto:perplexity` sentinel, which the code's own note reports as
  resolving to a model that 404s on the completions endpoint — both
  contradicting the playbook the file's documentation points at. The entry now
  pins `perplexity/sonar-reasoning-pro` with `web_search: false`.

### Documentation

- The visual identity is wired in: a light/dark hero and a badge row at the top
  of the README, with the assets and their usage rules under `assets/`.
- Corrected claims that had drifted from the code: which stages honour a
  per-topic `enabled` flag (`claude-prior` and `journal-passes` run for every
  topic once invoked — `docs/running-batches.md`, `docs/batch-config.md`);
  where the default synthesis prompt lives (`core/prompts.py`, not
  `default_prompts.synthesis` — `prompts/playbooks/synthesis-prompt.md`); that
  `LOG_LEVEL` / `LOG_FORCE_JSON` are declared but unread, the level coming from
  `mantis research --log-level` (`CLAUDE.md`); and the example batch's own
  description, which claimed four substrates for both of its topics.
- Removed the last two pointers at `run_journal_only.py`, deleted in the pivot
  (`prompts/playbooks/journal-prompt.md`, `falsification-prompt.md`), and the
  `scripts/run_*_batch.py` shim note in the CLI module docstring — which also
  omitted `run claude-prior`, `run evaluation`, and `research`.
- Documented surfaces that had none: process exit codes for every command
  (`docs/running-batches.md`), `mantis research --log-level`, `mantis monitor
  --poll-seconds`, and the `mantis version` subcommand. The README's one-shot
  flags are now a table.

## [0.1.2] - 2026-07-09

### Documentation

- **A docs information architecture**: `docs/README.md` maps all documentation
  by task and directory; new homes for the architecture
  (`docs/architecture.md`), batch operation (`docs/running-batches.md`), and
  the batch-config schema (`docs/batch-config.md`); index READMEs for
  `docs/adr/` and `docs/specs/`; a root `CONTRIBUTING.md`
  (setup, gates, style, invariants, common changes, release steps). The README
  gains a Documentation section and links into the new homes.
- **`prompts/playbooks/README.md` rewritten to the shipped pipeline**: its
  header still described the pre-pivot world — removed `run_batch*.py` /
  `evaluate_synthesis.py` runners, Claude+Gemini-only stage gating, a stale
  copy of the config schema. It now reflects Path B and the `mantis run
  <stage>` surface, and links `docs/batch-config.md` instead of duplicating
  the schema. The D1–D10 disciplines and the methodology references are kept.
- **Truth fixes against the code**:
  - The stage-disabled error message and nearby comments misnamed the env var
    as `MANTIS_DISABLED_STAGES`; the real name is `DISABLED_STAGES`
    (`interface/cli/dispatch.py`, `core/settings.py`). The valid-stage lists
    in `.env.template` and `settings.py` now also include `evaluation` and
    `claude-prior`.
  - `CLAUDE.md`'s stage table advertised `outputs/<stage>/` + `state/<stage>/`
    paths that matched neither run layout; it now shows the real legacy
    directories and notes the batch-layout scoping. Its invariants list gains
    I6 (adopted in ADR-0001 but never copied back), and the `--only` example
    uses the syntax that actually parses (`--only 42 --only 31` — the
    space-separated form is rejected by the CLI).
  - `mypy` guidance corrected everywhere: a secondary cross-check, not in the
    dev dependency group, and there is no hosted CI — run it as `uvx mypy src`.
  - `pyproject.toml`'s `description` updated from the pre-pivot framing to
    the agent-researcher one (ADR-0002).
  - Stale docstrings: `core/config.py` (cited removed authoring/migration
    scripts), `core/stage.py` (`journal-augment`; synthesis gating described
    as Claude+Gemini), `core/paths.py` ("the 44 committed configs"); three
    playbooks no longer claim `claude-opus-4-7` as the default model
    (unpinned configs resolve to the newest Opus via the `opus` alias).

## [0.1.1] - 2026-07-04

Agent-discoverability: document the full agent-facing surface so a fresh agent
can use every feature, not just the basics. A blind-agent probe of the plugin's
two surfaces (the `research` tool schema + `skills/research/SKILL.md`) found that
`primary` and `journal` were live tool arguments carrying no description anywhere,
the `substrates` vocabulary was unstated, and cost/latency, negative triggers, the
assurance-tier stage sequences, and the deeper sidecar fields were undocumented.

### Documentation

- **Per-parameter descriptions in the `research` MCP tool schema**
  (`interface/mcp/server.py`): every argument now carries a description in the tool
  `inputSchema` — the agent's first-glance surface — via `Annotated[…, Field(…)]`,
  and the docstring covers `substrates` / `primary` / `journal` (previously
  omitted).
- **`skills/research/SKILL.md` now documents the whole surface**: `primary` and
  `journal`; the accepted substrate vendor slugs and the default Path B set; what
  each assurance tier's extra stages do; cost/latency expectations; a "When not to
  use it" section; and the deeper sidecar fields (`agreements_worth_verifying`,
  `coverage_notes`, `truncated`, and the on-disk `sources[].model_id` /
  `provenance`).
- README's served-tool argument list now names `primary` / `journal`.
- Regression guard `test_research_tool_schema_documents_every_parameter` asserts
  every parameter carries a schema description and the substrate vocabulary reaches
  the agent.

No behavior or contract change: the MCP tool contract is additive (spec 0002), so
these arguments and fields already shipped in 0.1.0 — this release documents them.

### Packaging

- **The repository is now a Claude Code plugin marketplace**
  (`.claude-plugin/marketplace.json`): the production plugin installs straight from
  GitHub (`/plugin marketplace add grimaldost/mantis-research` →
  `/plugin install mantis-research@mantis-research`), pinned to the published repo
  and decoupled from a local working tree — so local development no longer
  perturbs a production install.

## [0.1.0] - 2026-07-03

First tagged release, bundling everything to date: the agent-researcher pivot,
agent-serving (MCP server + Claude Code plugin), and this pre-launch review round.

Pre-launch review round: fixes from a fresh-eyes review plus the P6 follow-ups.

### Security — pre-launch review

- **Scrubbed personal absolute paths from tracked files**: three
  `tests/data/golden_state/*.json` fixtures and `docs/method/method-bindings.md`
  embedded `C:\Users\…` paths (a username + a private project's location).
  Fixtures now use neutral relative paths.
- **Trimmed the private-tool method scaffolding** from `docs/method/`: removed the
  files that bound the templates to private tooling (`method-bindings.md`,
  `reflection-triage.md`) and the `pr-series/` orchestrator artifacts; the
  remaining ADR / spec / DoR / DoD / pre-mortem templates are now tool-agnostic.

### Fixed — pre-launch review

- **Blocked-upstream topics no longer report success** (`interface/orchestrator.py`):
  `_final_summary` counted only FAILED / RATE_LIMITED as failures, so a live run
  whose synthesis blocked (e.g. a single-substrate request → no secondary brief)
  exited 0 and the `research` tool / CLI returned `ok: true` with no synthesis and
  no sidecar. A blocked topic now fails a live run; a dry run (whose adapters
  legitimately produce no artifacts) still passes.
- **Sidecar sources now carry the model id + a substrate label**
  (`core/state.py`, `interface/stages/{openrouter_research,synthesis}.py`): the
  resolved/served OpenRouter model is persisted per subsession and threaded into
  `sources[].model_id`, and each brief is labelled `openrouter:<subslug>` instead
  of a bare `openrouter`. The synthesis prompt no longer hard-codes stale model
  names (`claude-opus-4-7` / a Gemini id) that mislabelled every Path-B brief.
- **OpenRouter list-typed message content no longer crashes the parse**
  (`interface/adapters/openrouter_http.py`): a provider returning OpenAI-style
  content parts (a list) is concatenated rather than hitting `AttributeError` on
  `content.strip()`.
- **State writes are atomic** (`core/state.py`): `save()` writes a temp file then
  `replace`s it into place, so a crash mid-write can no longer truncate an existing
  state file and break resume (I5).

## Agent-serving

Agent-serving via MCP server + plugin (`docs/specs/0002-agent-serving-mcp-plugin.md`).

### Added — agent-serving

- **`research` MCP tool + Claude Code plugin** (ADR-0009): a local stdio MCP
  server (`interface/mcp/`, launched by `python -m
  mantis_research.interface.mcp`) exposing a `research` tool, bundled as a
  plugin (`.claude-plugin/plugin.json`) installable with `claude --plugin-dir .`.
  The tool runs the pipeline via the shared `run_research` orchestrator and
  returns the run manifest plus the epistemic sidecar's claims / divergences /
  verification queue (bounded to the MCP result-size budget, truncation
  reported), with synthesis + briefs referenced by path. Local-first: the
  synthesis stages consume the host's authenticated `claude` seat. A reference
  skill lives at `skills/research/SKILL.md`.
- **`run_research()`** (`interface/research_service.py`): the request-level
  orchestrator extracted from the `mantis research` CLI, callable off any event
  loop (raises `ValueError`, never `typer.Exit`), so both the CLI and the MCP
  tool run one tested path.

### Changed — agent-serving

- **Logs now go to stderr, not stdout** (`core/logging.py`): stdout is reserved
  for program output — the `mantis research` manifest and, critically, the stdio
  MCP server's JSON-RPC stream, which structured logs on stdout would corrupt.
- **Default substrate set drops `perplexity`** (`interface/research_service.py`):
  its `auto:` pick (`sonar-pro-search`) 404s on the completions endpoint, and a
  topic fails if any one substrate fails — so a dead default nuked the whole paid
  run. Add it back explicitly with a working Sonar model if you want it.

### Fixed — agent-serving

- **The installed tool can now run from anywhere** (`core/paths.py`): `project_root()`
  derived every runtime data dir from the package's `__file__`, so an isolated
  `uv tool install` (no project tree) crashed with `project root not found` on the
  first stage — the documented install path (and the MCP server / plugin) could
  not run. It now falls back to the current working directory when there is no
  project tree; a source checkout is unchanged.
- **`--dry-run` no longer needs an API key** (`interface/adapters/openrouter_http.py`):
  the adapter checked `OPENROUTER_API_KEY` eagerly in `__init__`, and the stage is
  constructed even for a dry run, so the credential-free plumbing check the docs
  advertise actually failed without a key. The key is now resolved lazily, at the
  first real request only.

---

Agent-researcher pivot series (`docs/specs/0001-agent-researcher-pivot.md`).
Each PR appends its entry here in the same wave that lands the change.

### Added

- `mantis research "<question>"` — the request-level entry point (ADR-0004): one
  question in, one cross-checked synthesis + epistemic sidecar out. It builds a
  single-topic batch config in memory (Path B by default: 4 OpenRouter
  substrates via `auto:<vendor>`, an OpenRouter primary, journal off), runs the
  stage sequence in-process through the §18 seam, and prints a result manifest
  (output paths, per-stage exit codes, cost totals) as JSON. `--assurance
  fast|standard|high` selects how far the pipeline runs (research+synthesis →
  +falsification → +claude-prior+evaluation); `--substrates` / `--primary` /
  `--journal` / `--batch-name` / `--dry-run` tune it.

- Epistemic sidecar schema v1 (`core/sidecar.py`, ADR-0003): a pure, versioned
  pydantic contract (`ResearchSidecar`) carrying the synthesis's claims,
  divergences, verification queue, agreements-worth-verifying, coverage notes,
  and runner-filled provenance (durations, token/cost totals). Two authorship
  zones — model-authored epistemic content vs runner-authored identity/
  provenance. This is the agent-consumable output the pivot is built around;
  emission wiring lands in §14.
- Sidecar provenance now carries the real research cost, not just timing
  (`Provenance.from_subsessions`, `core/sidecar.py`): the synthesis stage reads
  the OpenRouter per-subsession usage/cost persisted in
  `state/<batch>/openrouter/<id>.json` and aggregates it into the sidecar's
  `total_cost_usd`, `total_tokens_prompt`, `total_tokens_completion`, and
  per-substrate `per_source_cost_usd` (keyed by subslug). A metric no subsession
  reported stays `null` rather than a misleading zero, so the Gemini-CLI path
  (which reports no usage block) leaves the totals absent. Previously only
  `synthesis_duration_s` was filled; the token/cost totals stayed `null`.
- The synthesis stage now honors `stages.journal.enabled`: setting it to
  `false` skips the journal (Turn 2) and the attempt succeeds on the synthesis
  brief alone; `null`/`true` keep the journal on (the batch default, ADR-0002).
- Config-corpus compatibility test (`tests/unit/test_config_corpus.py`):
  parametrized over every `config/*.json`, asserting each still loads — the
  real-data guard for invariant I4 that later config-schema PRs rely on.
- Core-purity gate (`scripts/check_core_purity.py`): AST-walks
  `src/mantis_research/core/` and fails if any module imports a
  network/subprocess module (`httpx`, `subprocess`, `socket`, `requests`,
  `aiohttp`, `asyncio.subprocess`), making architecture invariant I1
  machine-enforced. Wired into a new `.pre-commit-config.yaml` alongside
  ruff-format and ruff-check (local hooks driving the project's uv-pinned
  tools, scoped to `src tests`).

### Removed

- Dead pre-pivot batch runners now superseded by `mantis run <stage>`
  subcommands (post-pivot cleanup, item A2): `scripts/run_batch.py`,
  `run_batch_gemini.py`, `run_synthesis_batch.py`, `run_falsification_batch.py`,
  `run_journal_passes_batch.py`, `run_journal_only.py`,
  `run_research_topic_test.py`, `run_research_topic_test_gemini.py`,
  `run_synthesis_topic_test.py`, plus `_monitor_batch_progress.py` (→ `mantis
  monitor`), the one-time `migrate_config_v1_to_v2.py`, and the two stale
  `*.legacy.bak` backups. Git history preserves them; the three src docstrings
  that pointed at the removed runners were reworded to drop the dangling paths.
- Dead path helpers `stage_state_dir` / `stage_output_dir` (`core/paths.py`) and
  their unit tests (post-pivot cleanup, item A5). They returned a
  `state/<stage>/` layout that no run used — orphaned when ADR-0006 formalized
  the `legacy` vs `batch` layouts (`run_state_dir` / `run_output_dir` are the
  canonical resolvers).
- The superseded standalone scripts (post-pivot cleanup, items A3/A4):
  `scripts/evaluate_synthesis.py` and `scripts/generate_claude_prior.py` (full
  deprecated implementations now packaged as `mantis run evaluation` /
  `mantis run claude-prior`), `scripts/_promote_or_to_primary.py` (superseded by
  `models.primary`, ADR-0005), the shared `scripts/_default_prompts.py` (its only
  importers were the removed scripts), and the 38 one-off batch-authoring scripts
  (`_build_batch_*.py`, `author_batch_*.py`) whose output configs are committed
  under `config/`. `scripts/` now holds only the `check_core_purity.py` gate.
  Docs that pointed at the removed scripts were updated to the packaged commands
  (`CLAUDE.md`, `prompts/playbooks/evaluation-prompt.md`,
  `research-path-recommendation.md`, the two stage docstrings); the now-empty
  `scripts/author_batch_*.py` ruff exclude was dropped. Archival `config/*.json`
  descriptions and the historical notes/ADRs that mention the promote script are
  left intact — they record how past batches were actually run.

### Fixed

- `preflight` is now part of the `Stage` Protocol: the CLI dispatch layer calls
  `await stage.preflight()` instead of reaching through `stage._adapter` with a
  duck-typed `hasattr` check. Each stage delegates to its adapter (Claude/Gemini
  sync, OpenRouter async). No behavior change; the coupling smell is gone.
- Non-numeric topic ids no longer crash stage path-building. The eight
  `int(topic_id)` filename-formatting sites across six stages now use the
  `topic_nn` / `topic_stem` helpers, which zero-pad numeric ids exactly as
  before but pass non-numeric ids (which the config schema permits) through
  verbatim instead of raising `ValueError`.
- Rate-limit detection no longer misclassifies network errors: the bare
  `resets` pattern (which matched "connection resets by peer" and forced a
  30-minute backoff) is replaced by the anchored `limit resets` /
  `limit · resets` forms. Genuine Claude usage-limit banners still classify as
  rate limits.

### Added

- `mantis status` and `mantis monitor` are now layout-aware (§19): status reads
  the run's `runner.layout` / `batch_name` and resolves each stage's state dir
  through the layout resolver (and now also reports the evaluation and
  claude-prior stages); monitor gains optional `--batch-name` / `--layout` to
  watch a batch-scoped `progress.json`. Bare `mantis monitor <stage>` is
  unchanged.
- Layout-aware dispatch + an in-memory-config seam (§18): `_run_stage_async`
  now resolves run directories through the §11 layout resolvers (legacy stays
  byte-identical), and a new `dispatch_stage_config(name, cfg, …)` runs a stage
  from an already-built `BatchConfig` with no path read — the seam
  `mantis research` calls once per stage, carrying the same unknown-stage and
  `MANTIS_DISABLED_STAGES` guards as the subcommands. The path-based
  `dispatch_stage` is now a thin wrapper over it.
- The evaluation and claude-prior stages are now packaged (§15): `mantis run
  evaluation` scores the synthesis against the 3-gate + 6-criterion rubric
  (parsing verdict + quality score into state), and `mantis run claude-prior`
  produces the topic-title-only baseline that Gate 3 needs. Both implement the
  Stage Protocol and are in `STAGE_REGISTRY`; the legacy `evaluate_synthesis.py`
  / `generate_claude_prior.py` scripts are deprecated in place. Evaluation
  opt-in mirrors falsification (`stages.evaluation.enabled` or `high_stakes`);
  a `stages.evaluation` config slot is added (additive, I4).
- The synthesis stage now emits the epistemic sidecar (ADR-0003, §14): after
  the brief is written, a dedicated sidecar turn has the model write
  `<stem>.sidecar.json`, which the stage validates against the v1 schema and
  merges with runner-authored identity + provenance. A malformed sidecar never
  re-runs the expensive synthesis — it re-asks up to a bounded budget, and an
  orchestrator retry skips Turn 1 when the brief already exists. `SynthesisState`
  gains `sidecar_bytes`. The `SYNTHESIS_SIDECAR` prompt brace-escapes its JSON
  example so `str.format` cannot break on it.
- Batch-scoped run layout (`runner.layout`, ADR-0006): `legacy` (default)
  keeps the flat directories every committed batch uses; `batch` scopes a run's
  state / outputs / transcripts under `<batch_name>/` so request-level runs and
  reruns never collide and each batch's tree can be archived or deleted
  atomically. New pure resolvers (`run_state_dir` / `run_output_dir` /
  `run_transcript_dir` and a `RunDirs` helper) in `core/paths.py`; the
  synthesis / falsification / journal-passes stages now resolve every directory
  they touch through one layout, so a run never mixes layouts. `legacy` is
  byte-identical to the previous paths (the config corpus stays there).
- Research-prompt templating (`topics[].research_prompt`, ADR-0008): a
  research subsession (Claude / Gemini / OpenRouter) may omit its own `prompt`
  and inherit the topic's `research_prompt`, so a multi-substrate topic carries
  one prompt plus thin per-substrate entries instead of N verbatim copies.
  Resolution keys on **presence** (`is not None`), never truthiness — an
  explicit empty-string prompt is kept (163 committed Path-B topics rely on
  this), and only a fully-omitted prompt with no `research_prompt` fails
  loading (naming the topic and subsession).
- Primary-brief selection is now a config field (`models.primary`, ADR-0005):
  `null`/`"claude"` keeps the Claude brief primary (default); an
  `"openrouter:<subslug>"` value promotes that OpenRouter brief to primary and
  demotes the rest (Claude included, when present) to secondaries. This makes
  Path B (no Claude research) a one-line config change instead of the
  `_promote_or_to_primary.py` file-shuffle, which is now deprecated in place.
  The synthesis prompt gains `{primary_path}` / `{primary_size_kb}` /
  `{primary_label}` variables; the legacy `{claude_path}` / `{claude_size_kb}`
  keys are aliased to the resolved primary so every existing template still works.
- OpenRouter per-subsession usage/cost is now persisted: the adapter requests
  `usage.include=true` and `SubsessionResult` gains additive optional
  `tokens_prompt` / `tokens_completion` / `tokens_reasoning` / `cost_usd`
  fields (None when the provider returns no usage block). A golden-file test
  (`tests/unit/test_state_golden.py`) loads verbatim pre-series state files for
  every stage class, pinning that the additive change stays I4-compatible.

### Changed

- README rewritten for what the tool now is — an agent-facing deep-research
  tool (question in, cross-checked synthesis + epistemic sidecar out) — with
  the `mantis research` quickstart, assurance tiers, the sidecar contract,
  batch mode, and the layout/primary/research_prompt config knobs. `CLAUDE.md`
  documents the same knobs; the superseded "Phase 4 will rename" note in
  `core/paths.py` is removed (the batch layout is opt-in, not a migration).
- The `Stage` boundary is now typed end-to-end (ADR-0007): `RunContext.config`
  (a `model_dump()` dict) became `RunContext.batch: BatchConfig`, and
  `Stage.run_attempt` / `Stage.is_enabled` receive `TopicConfig` / `BatchConfig`
  instead of dicts. Stages read validated attributes (`ctx.batch.models.claude`,
  `topic.stages.synthesis.prompt`) rather than `.get()` chains. No behavior
  change; the whole test suite passes with its assertions unchanged. Optional
  `ModelSpec.effort` is read as `effort or 'max'` (not bare, which would pass
  `None`), and the possibly-`None` `models.gemini` is guarded before use.
- Docs now match the shipped CLI: the pipeline-stage table in `CLAUDE.md` no
  longer advertises `mantis run` subcommands that the stage registry does not
  expose (`journal-augment` corrected to `journal-passes`; `evaluation` and
  `claude-prior` marked as legacy scripts pending their packaging in §15).
- Removed the unused, misleading `TopicStatus.is_terminal` property (it claimed
  FAILED / RATE_LIMITED / BLOCKED_UPSTREAM are "terminal", contradicting the
  actual cross-run behavior where only DONE is skipped). The state-module
  docstring now documents both the within-run and cross-run transition rules;
  a test pins that non-DONE prior states are re-attempted on the next run.

### Removed

- Stale root docs `CLAUDE_CODE_PROMPT.md`, `CLAUDE_CODE_VALIDATION_PROMPT.md`,
  and `BATCH_RUNNER.md` (the still-current operating notes moved into
  `CLAUDE.md`).
