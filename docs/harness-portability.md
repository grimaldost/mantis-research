# The synthesis family on opencode, and what stays Claude-only

mantis-research's synthesis family can run on opencode 2.2.5's headless mode instead of the Claude
Code CLI ([ADR-0013](adr/0013-opencode-as-a-second-local-agent.md)). This page says what runs
there, how it is tested, and every loss against the Claude path, each with its reason.

Facts about opencode are marked **measured** (recorded on opencode 2.2.5 in isolated test homes
against toolframe's local stub model, which scripts the model's replies and calls no real model),
**read** (from the code) or **inferred** (from the code or from other measurements, not run). No
fact on this page comes from a real model: the first run on one is still to come.

## What runs on opencode

With `MANTIS_LOCAL_AGENT=opencode`, the four stages of the synthesis family run through
`interface/adapters/opencode_cli.py`:

- synthesis: turn 1 writes the synthesis, the sidecar turn writes the epistemic JSON (re-asked on
  the same session when it fails validation), and the journal turn resumes turn 1's session;
- journal passes;
- falsification;
- evaluation.

`MANTIS_OPENCODE_BINARY` names the native opencode executable (an npm `.cmd` shim is refused at
preflight), and `MANTIS_OPENCODE_MODEL` the `provider/model` used when a batch names a Claude
model. With the setting unset, the default, every stage runs on the Claude CLI as before.

## How it is tested

`tests/integration/test_opencode_stub.py` runs the whole family on a real opencode 2.2.5 binary
against toolframe's stub model, in a test home of its own (home, configuration, data, state, cache
and temporary folders inside the test's folder, the stub as the only provider, every proxy at the
stub). One adapter drives every stage. The test checks that each stage writes its file and
reports success, that the sidecar validates and is published, that the journal turn's request
carries turn 1's messages, that the tools offered to each stage stay within the map below, that a
folder no stage names is refused, and that no request left the stub. It runs only when
`MANTIS_TEST_OPENCODE_BINARY` (the opencode binary), `MANTIS_TEST_TOOLFRAME_ROOT` (a toolframe
checkout) and `TOOLFRAME_CRAFT_COLLECTION` (the checkout whose harness-kit the stub loads its
payload builders from) are set; otherwise it skips with that reason, as on hosted CI. The child
gets only the test home's allow-list environment: since the adapter adds mantis's own environment
beneath the constructor's (see "The inherited environment" below), the test removes every other
variable from its own process for its duration, and checks that the child's environment equals
the allow-list and that none of its values names the real user profile. `APPDATA`,
`LOCALAPPDATA`, `HOMEDRIVE` and `HOMEPATH` point into the test home too. Around the run, the test
compares the real user's opencode folders by listing and file status alone, and fails on any
change.

## What stays on the Claude CLI

- **The `claude` research stage and the `claude-prior` baseline stay on the Claude CLI**, whatever
  the setting says. Each is named for its substrate: running it on another model would change what
  its output means. So on a machine without a Claude seat, evaluation runs only where a
  `claude-prior` baseline already exists, since evaluation needs one.
- **The research skill's text keeps its Claude wording.** `skills/research/SKILL.md` describes the
  MCP tool for an agent in Claude Code and is unchanged.

## Losses

### No seat lock, and concurrency

The opencode adapter takes no seat lock and no lock of its own. The seat serialises the machine's
one Claude subscription, which an opencode run does not use. **Measured:** four `opencode run
--standalone` calls started together in one test home, each with a private server and all sharing
one database, all exited 0 with their own sessions, output and written files, in two rounds. So
the orchestrator's parallel topics (four by default) are allowed. The adapter always passes
`--standalone`; runs through a shared background opencode service were not measured.

### The per-call agent route, and the strict tool list

Every call runs under an agent of its own, defined in the `OPENCODE_CONFIG_CONTENT` environment
variable under a name unique to the call: it denies everything, then allows the mapped tools and
the call's `add_dirs` folders. Nothing is written to a configuration folder. **Measured:**
opencode's default agent writes and reads outside its working folder, with `--auto` and without
it, so no call runs without a per-call agent. The map: Read to `read`, Write to `edit`, WebSearch
to `websearch`, WebFetch to `webfetch`; a tool outside it raises before anything starts.

- **The `skill` tool stays offered under the deny** (measured), so a call is offered one tool its
  stage never asked for: a loss of the strict list a Claude call gets with `--allowedTools`.
- **Write brings Edit with it.** On opencode 2.2.5 the write tool answers to the `edit`
  permission: allowing `write` offered no write tool, and allowing `edit` offered `write`, `edit`
  and `opencode_worktree_remove` (`patch` in their place for a model with a gpt-like id). That the
  permission is `edit` is inferred from those two runs. A deny of `opencode_worktree_remove` by
  name was accepted and did not remove it (measured).
- **`opencode_worktree_remove` is opencode's own tool**, offered with Write, and what it can reach
  was not measured. That it runs in the child's working folder, mantis's fixed
  `~/.mantis/child-cwd`, which holds nothing, is inferred, and so is that this bounds what it can
  act on.
- **Folders.** An `external_directory` allow for `<folder>/*` after the deny opens that folder and
  its subfolders and refuses any other (measured). The end-to-end test is the first run of the
  adapter's exact list: a write and a read in a folder none of the stage's `add_dirs` names were
  refused there (measured).

### The system message

An agent's `system` text replaces opencode's harness prompt, and opencode still adds its model,
date and environment parts after it; an agent without one keeps the harness prompt (measured).
Claude's `--append-system-prompt` appends to Claude Code's prompt instead. The adapter passes
`append_system_prompt` as the agent's `system` text, so an addition would replace opencode's
harness prompt rather than extend it. No stage of the family passes an addition today (read).

### Instruction files reach every call

An `AGENTS.md` in the working folder, or one in opencode's configuration folder
(`OPENCODE_CONFIG_DIR`), reached the system message of every call measured, under the default
agent and under per-call agents with or without a system text. A `CLAUDE.md` in the working folder
or in `~/.claude` reached no call, measured under the default agent only, in a home that set
`OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1`, and not measured without it. mantis starts every child in
`~/.mantis/child-cwd`, which holds nothing, but an `AGENTS.md` in the user's own opencode
configuration folder would reach every opencode turn of the family (inferred from the test home's
configuration folder).

### Effort and the session name

- **Effort is not passed.** opencode 2.2.5 has no reasoning-effort flag (measured, its help text).
  A `#variant` suffix on the model, `provider/model#variant`, put `reasoning_effort` on the stub's
  request (measured); which variants a real provider accepts was not measured. A user who wants
  it writes the suffix into `MANTIS_OPENCODE_MODEL` or the batch's model, which the adapter passes
  through unchanged because it holds a `/`.
- **The session name is kept** as opencode's session title, `--title` (measured, its help text).

### The preflight cannot prove the credential

The preflight checks the binary (native, answering `--version`) and warns when the version is not
2.2.5. opencode has no command that proves a provider's credential, so a missing or wrong
credential shows on the first turn, not at preflight (read).

### Cadence and the silence watchdog

opencode writes one event per completed part: a text, a tool call with its result, a step's start
and finish. **Measured** on a tool part: a 30 s shell call left the stream silent for 30.1 s
between its step's start and its tool event; every event reached the reader 13 to 30 ms after its
own timestamp, so nothing is buffered. A text part arrives as one event at its end; a long
generation could not be timed with the stub, which answers at once. So one part longer than the
idle timeout (`child_idle_timeout_minutes`, 10 by default), its generation and its tool run
together, is killed as silent, as a Claude message that long would be (read: both adapters run
their child through the same spawn and its silence watchdog).

### Web search and fetch

Falsification allows web search and fetch. In the test home, with the stub as the only provider,
the default agent was offered `websearch` and `webfetch`, and so was a per-call agent that allows
them (measured). Neither was called, since a call would have tried to leave the stub: whether a
call works, and through what service it goes, was not measured.

### A killed run

A run killed mid-turn exits 1, under `Popen.terminate()` and under `taskkill /T /F` alike: a code
the killer sets on Windows, so the exit code cannot tell a killed run from an opencode error
(measured). The adapter tells them apart by the spawn's own record of the kill, as the Claude
adapter does (read). The shell tool's inner bash grandchild was alive right after the kill and
gone 40 s later; when it ended was not observed (measured). No stage of the family allows a shell
tool (read), so a grandchild of that kind needs a configuration that adds one.

### Cost

With the stub every step reported cost 0. The stub provider declares no price, so a zero cost says
nothing of how opencode prices a real model (inferred), and a run's recorded cost for opencode
turns is not yet known to mean anything.

### The inherited environment

The child gets mantis's whole environment, plus the adapter's constructor environment, plus the
per-call agent (read). Under a parent opencode session or toolframe's launcher, `OPENCODE_CONFIG`,
`OPENCODE_CONFIG_DIR` and proxy variables reach the child, which then loads that configuration, its
plugins and rules, beneath the per-call agent: a combination not measured. The adapter does not
strip them; it would only if a run showed a breakage.

- **An `OPENCODE_CONFIG_CONTENT` already in mantis's environment is replaced** by the per-call
  agent's, so an inline configuration a parent session or launcher sets does not reach the child.
  Inferred from the code (the adapter sets the variable last); not measured.

### The transcript and the seat figures

- **The run transcript no longer shows the prompt.** The prompt travels on standard input (after
  `--` opencode sends it twice, and a Windows command line caps at 32,766 characters, both
  measured), while a Claude transcript's `# Command:` line carries the prompt as its last argument.
  Read from the code.
- **No seat events are emitted** with the family on opencode, so the seat figures in
  `research_status` (the time a seat was acquired, the expected start) say nothing about opencode
  turns. A family stage still counts as a local-seat tier, so an MCP call still detaches by
  default, which suits a long run. Inferred from the code; not tested.

### The MCP server on opencode

mantis-research launches its MCP server from `plugin.json`'s inline `mcpServers`; it has no
`.mcp.json`. On opencode it reaches an agent only through toolframe's adapter, and only if the
adapter reads `plugin.json`'s inline servers: its content delivery was measured with a
`.mcp.json` only. Measured there: the server's tool reaches the model under a name unlike Claude
Code's, hidden behind opencode's Code Mode (its `execute` tool) unless the adapter turns Code Mode
off, as toolframe's adapter contract does with `codemode: false`, and the first model request of a
run lacks the tool.

### The version

The tool map, the permission rules and the command line were measured on opencode 2.2.5 only.
Another version may change them; the preflight warns when the version it reads is not 2.2.5.
