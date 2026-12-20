# ADR-0013 — opencode as a second local agent for the synthesis family

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

ADR-0009 made the tool local-first: the synthesis family (synthesis with its sidecar and journal
turns, journal passes, falsification, evaluation) drives the machine's authenticated `claude` CLI,
so the server must run beside a Claude Code seat. Nothing else could run those stages.

opencode 2.2.5 has a headless mode, `opencode run --format json`, that writes one JSON event per
line (`step_start`, `text`, `tool_use`, `step_finish`, `error`), each carrying opencode's own
session id. Its behaviour was recorded against a local stub model (toolframe's, in isolated test
homes, no real model called), and `core/opencode_stream.py` already parses that stream. The
recordings decide every field mapping below:

- `--standalone` runs a private server per call; four calls started together in one test home,
  sharing one database, each exited 0 with its own session, output and written file, twice over.
  Runs through a shared background service were not measured.
- `--session <id>` resumes a session, from the same working folder or another. An unknown id of
  the `ses_` form creates a session with that id instead of refusing.
- The prompt: after `--` opencode sends it twice; as an argument a dash-led prompt prints the help
  text and exits 0, and a Windows command line caps at 32,766 characters; on standard input it
  arrived once and byte-exact, a 114,430-character prompt included.
- A per-call agent loads with `--agent <name>` from `OPENCODE_CONFIG_CONTENT` (among other routes)
  without writing any configuration. Under a deny-everything agent, allowing `read` and `edit`
  offered `read`, `write`, `edit` and `opencode_worktree_remove` (`patch` in their place for a
  model with a gpt-like id); allowing `write` alone offered no write tool, so the write tool
  answers to `edit` (inferred from those two runs). `skill` stays offered under the deny. An agent
  `system` text replaces opencode's harness prompt; opencode still adds its model, date and
  environment parts after it.
- opencode's default agent writes outside the working folder, with `--auto` and without it. A
  per-call agent that denies everything refuses that, and an `external_directory` allow for
  `<folder>/*` opens exactly that folder and its subfolders.
- There is no reasoning-effort flag; `--model provider/model#variant` put `reasoning_effort` on the
  stub's request. `--title` names the session. A bare model id is refused ("Invalid model
  reference").
- Cadence, measured on a tool part: a 30 s shell call left the stream silent for 30.1 s between its
  step's `step_start` and its `tool_use` event, and every event reached the pipe reader 13 to 30 ms
  after its own timestamp, so nothing is buffered. A text part arrives as one event at its end. A
  long generation could not be timed with the stub, which answers at once.

## Decision

**The synthesis family drives the local agent the `MANTIS_LOCAL_AGENT` setting names: the Claude
CLI by default, or opencode's headless mode.** This amends ADR-0009's local-first line: the family
needs a local agent, the Claude CLI unless the setting says otherwise.

- **Selection.** `MANTIS_LOCAL_AGENT` (`claude` | `opencode`, default `claude`) is read each time a
  family stage is built (`interface/cli/dispatch.py`). At `claude` every stage is built as before.
  At `opencode` the four family stages get an `OpencodeCliAdapter`. The `claude` research stage and
  the `claude-prior` baseline stay on the Claude CLI whatever the setting says: each is named for
  its substrate, and running it on another model would change what its output means. The
  request-level precondition probes opencode for the family's stages and the Claude seat for
  those two.
- **One seam, one options type.** Both adapters fill `LocalAgentAdapter` and their results fill
  `AgentTurnResult` (`interface/adapters/local_agent.py`, read-only members, beside the options
  type they name). The opencode adapter takes the `ClaudeCliOptions` every stage already builds and
  maps each field, so no stage changes how it builds a call.
- **The command line.** `opencode run --standalone --auto --format json --model <provider/model>
  --agent <per-call agent>`, then `--session <id>` for a resume, `--title <name>` when the call is
  named, then `extra_args`. The prompt goes on standard input (`run_streaming`'s `stdin_text`).
- **The per-call agent.** Every call, whatever tools it allows, runs under an agent of its own,
  defined in `OPENCODE_CONFIG_CONTENT` under a name unique to the call: mode `primary`, deny
  everything, then allow the mapped tools (Read to `read`, Write to `edit`, WebSearch to
  `websearch`, WebFetch to `webfetch`; any other tool raises when the call is built), then one
  `external_directory` allow per `add_dirs` folder. `append_system_prompt` becomes its `system`
  text. The child's environment is this process's, plus the adapter's constructor `env`, plus that
  variable; nothing is written to a configuration folder.
- **Sessions.** opencode chooses its own ids. Each adapter keeps a map from the id a stage asked for
  to opencode's, returns the asked-for id (the one the stage records and resumes by) and records
  opencode's in a field of its own. A fresh call always starts a fresh session. A resume of an id
  the adapter did not start fails with `FailureKind.PRECONDITION` before anything spawns. Persisted
  state does not change.
- **The model.** A stage's model is used when it is a `provider/model` id; otherwise
  `MANTIS_OPENCODE_MODEL`; otherwise the call fails with the precondition kind, naming the setting.
  The Claude alias the model policy resolves to (`opus`) is never sent. Effort is not passed.
- **No seat and no lock.** The seat serialises the one Claude subscription, which an opencode run
  does not use, and `--standalone` is what four concurrent runs were measured with.
- **The binary.** `MANTIS_OPENCODE_BINARY`, else `opencode` on the PATH. `preflight` refuses a
  `.cmd` or `.bat` file, which `cmd.exe` would run and re-parse the arguments of, with a message
  naming the setting (an npm install on Windows puts such a shim on the PATH), checks that
  `--version` exits 0 in the environment the runs get, and warns when the version it reports is
  not 2.2.5.
- **Cadence (against MANT-B58).** The adapter declares `OutputCadence.STREAMING` and keeps the
  silence watchdog at the stage's idle timeout. opencode writes one event per completed part (a
  text, a tool call with its result, a step's start and finish), so its silences are the generation
  and run of one part, the same order as Claude's `stream-json`, which writes one event per
  completed message. It is not mute until the turn ends, which is what `TERMINAL` means.

## Alternatives considered

- **A batch-config field.** Rejected: which harness a machine has is a fact of the deployment, not
  of a batch, and `mantis research` builds its config in memory.
- **A neutral options type.** Rejected: every stage's construction would change, and the Claude
  command line must stay byte-identical. Renaming the type is a separate change.
- **A persisted session map.** Rejected: the two resumes (the journal turn and the sidecar re-ask)
  happen within one attempt, so the map need only live as long as the stage, and persisting it
  would change the state schema for nothing.
- **`TERMINAL` with no silence watchdog and an overall cap.** Rejected: opencode does speak while a
  turn runs, once per part, so silence is still evidence; a cap on total runtime kills work that
  is merely long, which is the failure MANT-B58 recorded.

## Consequences

- With the setting unset, nothing changes for the Claude path: every Claude-backed stage builds the
  same command line, and the Claude adapter passes neither an environment nor standard input to
  the spawn (`tests/unit/test_local_agent_selection.py` pins the command lines).
- The tool set an opencode call is offered can only be what the map allows, plus what opencode
  adds: Write brings `edit` and `opencode_worktree_remove` with it, and `skill` stays offered under
  the deny. Both are losses of the strict list a Claude call gets.
- The map was measured on opencode 2.2.5; another version may change it, and the preflight's
  warning says so.
- One part longer than the idle timeout (`child_idle_timeout_minutes`, 10 by default), its
  generation and its tool run together, is killed as silent, as a Claude message that long would
  be. The first run on a real model would show whether a long generation reaches that.
- The preflight cannot prove the provider's credential: opencode has no command for it, so a
  missing credential shows on the first turn.
- An `AGENTS.md` in the working folder or in opencode's configuration folder reaches every call,
  under a per-call agent too.
- New invariant: every opencode call runs under a per-call agent that denies everything first, and
  a tool outside the map raises rather than widening the set.
