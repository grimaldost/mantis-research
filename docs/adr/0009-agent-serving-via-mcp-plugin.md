# ADR-0009 — Serve the tool to agents via a local stdio MCP server, packaged as a Claude Code plugin

- **Status:** Accepted
- **Date:** 2026-07-03

## Context

The pivot (ADR-0002) repositioned the tool as an agent-facing deep-research
tool; ADR-0003 made the epistemic sidecar the agent-consumable return contract;
ADR-0004 added the `mantis research "<question>"` façade and **explicitly
deferred** the agent integration surface: "an MCP tool is the natural agent
integration, but it would wrap exactly this command's logic; building the CLI
façade first gives both a human entry point and the seam MCP will call." This
ADR takes that deferred decision.

Two properties of the pipeline constrain the answer:

1. **The auth-seat split.** `synthesis` / `journal` / `falsification` /
   `evaluation` / `claude-prior` shell out to the `claude -p` CLI and consume
   the host machine's **Claude Code subscription seat**. OpenRouter research is
   portable HTTP (`OPENROUTER_API_KEY`). So synthesis can only run where an
   authenticated `claude` CLI lives — the tool is **local-first**. A host with
   no seat cannot synthesize without an `ANTHROPIC_API_KEY` (API auth, not
   subscription) or a redesign.
2. **A single request runs for minutes** (async `TaskGroup` orchestration) and
   returns a potentially large structured JSON sidecar.

The near-term consumer is Claude Code agents co-located with the seat (and, via
the same MCP unit, the Agent SDK and claude.ai connectors later). The
`dispatch_stage_config(name, cfg: BatchConfig) -> int` seam (ADR-0004) already
runs a stage from an in-memory config with no path read — the wrapper wraps
this, it does not re-implement orchestration.

## Decision

Expose the tool through a **local stdio MCP server** with one primary tool,
`research(question, assurance)`, and **package that server as a Claude Code
plugin**. Build the MCP server first (the substance); the plugin is the
distribution layer over it.

- **Core — the MCP server.** A stdio server (module inside this package, e.g.
  `python -m mantis_research.interface.mcp`) exposes a `research` tool
  whose arguments are the request-level knobs (`question`, `assurance:
  fast|standard|high`, and the same optional substrate/primary/journal tuning).
  It calls a `run_research(...) -> manifest_dict` orchestrator **extracted from
  `research_cmd`** (today the manifest is assembled inside the typer command;
  the extraction is a prerequisite so both the CLI and the MCP server share one
  tested path). The tool result is the manifest plus the structured sidecar
  content (claims / divergences / verification_queue), with the long markdown
  brief referenced by path to stay within MCP result-size limits.
- **Local-first, seat-inheriting.** Stdio is chosen precisely because a local
  subprocess inherits the host's authenticated `claude` CLI — the synthesis
  stages consume the subscription seat with no extra auth wiring, and stdio
  servers are exempt from the MCP idle timeout, so a multi-minute run is fine.
- **Distribution — the plugin.** A `.claude-plugin/plugin.json` bundles the MCP
  server (`.mcp.json` / inline `mcpServers`) so one `/plugin install` registers
  the `research` tool automatically, plus a thin reference skill (usage,
  examples, the assurance-tier map). Agents discover the tool via tool search;
  it also travels to the Agent SDK / claude.ai as the same MCP unit.

## Alternatives considered

- **Standalone MCP server, no plugin** — the server is the substance either way;
  a plugin only adds one-command install + marketplace distribution. Kept as the
  build order (MCP first) but not the final shape: the plugin wrapper is cheap
  and is the idiomatic install path, so ship it.
- **Skill-based delivery** — rejected: a skill loads its body into the session
  and a multi-minute `research` call would **block the agent's context** for the
  duration; skills also aren't auto-discovered as tools and are Claude-Code-only.
  A skill is kept only as optional reference material inside the plugin.
- **Bare CLI-shelling** (agents run `mantis research` via Bash) — rejected as the
  primary surface: it works today but has no tool discovery, no typed schema, and
  no portability to non-CLI agents. It remains a valid fallback for a terminal.
- **Remote MCP with API-key synthesis** — deferred, not rejected: running
  synthesis on a seatless host needs an `ANTHROPIC_API_KEY` branch (API auth,
  different cost model) or synthesis-via-SDK, and there is no concrete remote use
  case yet. A future ADR revisits portability if one appears.

## Consequences

- Agents get one discoverable, typed `research` tool that returns the epistemic
  sidecar — the pivot's agent-consumable contract now has an agent-native caller.
- **A new public contract appears: the MCP tool schema and result shape.** Like
  the on-disk schemas (I4) and the sidecar (ADR-0003), it must evolve additively
  — new optional arguments/result fields, never a rename or a removed field —
  because agent callers will depend on it.
- `run_research(...)` must be extracted from `research_cmd` before the server can
  wrap it; the CLI then calls the same function (no behavior change intended).
- The local-seat coupling is now an explicit product property: the plugin's
  synthesis tiers require a co-located authenticated `claude` CLI. This is
  documented for installers; portability (API-key/remote) is out of scope here.
- Result-size handling (bounded structured return + brief-by-path) becomes a
  design requirement of the tool, not an afterthought.
- Depends on ADR-0004 (the seam), ADR-0003 (the sidecar as the return payload),
  and the Windows-Application-Control note in ADR-0004 (wrap in-process Python,
  never a blocked `.exe` shim). Implementation is specified and built as a
  separate governed change (a [keel](https://github.com/grimaldost/keel) spec), where the tool schema, result shape,
  error mapping, and dry-run/timeout behavior are pinned and pre-mortemed.

## Amendment (2027-01-02): an argument a tool does not take is refused

The Consequences above say the tool's schema evolves additively. This amendment
records a fourth deliberate exception.

Before it, both tools dropped an argument they did not know and ran without it,
which is what the SDK does. A dry run asked for as `dryrun` or `dry-run` was a
real run, and bought the research. After it, such a call is refused before
anything runs, naming every unknown argument and the one it resembles, without
repeating its value; both input schemas say `additionalProperties: false`. That
is not additive: a caller that passed an extra argument without knowing now gets
a refusal. The command line already refused an unknown option.

## Amendment (2026-12-25): a pair of briefs that could not be compared is `null`

The Consequences above say the tool's result shape evolves additively. This
amendment records a third deliberate exception.

Before it, `retrieval_overlap` scored a pair 0.0 when one of its briefs linked no
page, the same number as two briefs that linked different pages. After it, such a
pair's `jaccard` is `null`, `max` is taken over the measured pairs and is `null`
when there is none, and the synthesis prompt says "not measured". Retyping
`jaccard` and `max` from a number to a number or `null` is not an additive
change: a caller that compares them with a threshold has to handle `null` first.

The old 0.0 read as "these two read different sources", the opposite of what was
known, so a reader could count their agreement as independent confirmation. The
same block is persisted in `run.json`, which makes this an exception to I4
(ADR-0001) as well. Records already written keep their 0.0 and are not
rewritten; collecting a finished run recomputes the block from the briefs on
disk, so it can show `null` where the record has 0.0. The CHANGELOG marks the
change as breaking with a **For callers:** note, and the skill says what `null`
means.

## Amendment (2026-10-08): a research-tier result lists no synthesis or sidecar path

The Consequences above say the tool's result shape evolves additively. This
amendment records a second deliberate exception.

Before it, the manifest's `outputs` always carried `synthesis` and `sidecar`
beside `briefs`, whatever the tier. A `research`-tier run has no synthesis stage
and never writes either file, so both paths pointed at nothing. After it, those
two keys are present only when the run's `stages` include `synthesis`, the rule
`falsification` and `evaluation` already followed. The same holds in `run.json`,
the manifest `mantis research` prints and the MCP `research` result, and in a
run whose research stage failed and so stopped before synthesis. Removing a key
is not an additive change: a caller that reads `outputs.sidecar` unconditionally
now gets nothing back for a `research`-tier run.

Those callers were reading a path that could never be opened, and the field
evidence for the change is the same shape as ADR-0003's: a destination listed
beside real brief paths reads as a product. `produces_sidecar` keeps its meaning
and is the flag to test first. Records written before the change still carry the
keys and still resume and report status; a resume rebuilds the manifest from the
stages, so a collected `research`-tier run drops them. In the server,
`_agent_result` and `missing_product` treat an absent sidecar path on a run that
owes a sidecar as a missing one. The CHANGELOG marks the change as breaking with
a **For callers:** note, and the skill states that a `research`-tier result has
only `briefs`.

## Amendment (2026-10-07): a plain call to a seat tier returns a handle

The Consequences above say the tool's schema and result shape evolve additively.
This amendment records one deliberate exception to that rule.

Before it, a plain `research` call at `fast`, `standard` or `high` blocked and
returned the result. After it, `detach` defaults to automatic and such a call
returns a handle (`state`, `outputs_dir`, `batch_name`, a `seat` block) with no
epistemic payload. The input schema is additive (`detach` becomes `boolean |
null`, default `null`), but the result of an unchanged call changes shape, which
is not additive.

The additive rule exists so that agent callers keep working, and here the old
default was what broke them. A run with local-seat turns lasts many minutes,
longer than an MCP client holds one tool call open: the transcripts behind 0.4.0
recorded 18 non-dry-run calls that blocked, and none of them returned. Keeping
the blocking default and asking agents to opt in to `detach` left every agent
that did not read the description on the failing path.

The opt-out is `detach=false`, which blocks on any tier as before. A `research`
tier run and a dry run still block by default. Collecting is the same tool: a
`resume` of a finished run returns the full result in that call whatever `detach`
says. A finished run here is one that ended with `ok` true and a sidecar that did
not fail; a resume of a run whose sidecar failed re-enters the synthesis stage
for the sidecar (ADR-0011) and follows `detach` like a new run. The change is
marked as breaking in the CHANGELOG with a **For callers:** note, and the skill
documents poll-then-collect.
