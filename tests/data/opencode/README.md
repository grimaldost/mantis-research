# opencode event streams

Recorded output of `opencode run --format json`, read by `tests/unit/test_opencode_stream.py` to pin
`mantis_research.core.opencode_stream.parse_opencode_stream`.

- opencode version: 2.2.5, the native Windows executable.
- Model: toolframe's local stub model (`probes/stub_model/` in the public toolframe repository), a
  scripted endpoint that answers each request with the next step of its script. Every provider of
  the test home pointed at it; no real model was called and no request left the stub.
- Each run used an isolated test home (its own home, configuration and data folders, proxies
  pointed at the stub) and started in a fixed working folder inside it.

The command line, with placeholders:

```text
opencode run --standalone --auto --format json --model stub/stub-model "<prompt>"
```

for the second turn of a resumed session:

```text
opencode run --standalone --auto --format json --model stub/stub-model --session <session id> "<prompt>"
```

and, for the turn the model endpoint ends with an error (`stub-error.jsonl`), with a second provider,
`broken`, whose base URL names a path the stub answers with 404:

```text
opencode run --standalone --auto --format json --model broken/stub-model "<prompt>"
```

`<prompt>` carries the stub's conversation token, which selects the script the stub answers with.

| File | What it holds |
|---|---|
| `text-only.jsonl` | A turn whose one step answers with text. |
| `write-absolute-path.jsonl` | A turn whose first step calls `write` with an absolute path under the working folder, and whose second step answers. |
| `stub-error.jsonl` | A turn the model endpoint ends with an error: the provider's base URL names a path the stub answers with 404, so the stream holds a `step_start` and an `error` event and no `step_finish` (opencode exited 1). |
| `resume-first-turn.jsonl` | The first turn of a session. |
| `resume-second-turn.jsonl` | The second turn of the same session, run with `--session`; its events carry the first turn's session id. |
| `truncated-mid-object.jsonl` | Derived from `write-absolute-path.jsonl`: its last object cut in the middle, as a killed child leaves it, then a newline. |
| `non-json-line.jsonl` | Derived from `text-only.jsonl`: a plain-text line before the events, as a merged stdout and stderr can carry. |

Sanitised: the test home's working folder is replaced by `<workdir>` and its home folder by
`<home>`; nothing else was changed in the recorded streams. opencode writes CRLF line endings on
Windows; the repository stores these files with LF, and the parser accepts both. When the pinned
opencode version moves, record the same turns again against the stub and replace these files.
