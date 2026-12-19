"""Parsing opencode's ``run --format json`` event stream.

opencode 2.2.5 writes one JSON object per line: ``step_start``, ``tool_use``, ``text`` and
``step_finish`` events, each with ``type``, ``timestamp``, ``sessionID`` and ``part``, and an
``error`` event carrying ``error.message``. A turn ends well when its last step finishes with
reason ``stop``.

The recorded streams under ``tests/data/opencode/`` were captured from the real binary against a
local stub model (see the README there); the synthetic streams below are built from the same
schema to pin each rule of the summary on its own.
"""

from __future__ import annotations

import json
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from mantis_research.core.opencode_stream import OpencodeStreamSummary, parse_opencode_stream
from mantis_research.core.paths import project_root

_FIXTURES = project_root() / 'tests' / 'data' / 'opencode'
_SESSION = 'ses_d6f53e01cffee81hk4MrcRNpIj'


def _fixture(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding='utf-8')


def _event(kind: str, session: str = _SESSION, **fields: Any) -> str:
    payload: dict[str, Any] = {
        'type': kind,
        'timestamp': 1797722678440,
        'sessionID': session,
        **fields,
    }
    return json.dumps(payload)


def _start(session: str = _SESSION) -> str:
    return _event('step_start', session, part={'type': 'step-start'})


def _text(text: str, session: str = _SESSION) -> str:
    return _event('text', session, part={'type': 'text', 'text': text})


def _finish(reason: str = 'stop', cost: object = 0, session: str = _SESSION) -> str:
    part = {
        'type': 'step-finish',
        'reason': reason,
        'cost': cost,
        'tokens': {'input': 1, 'output': 1},
    }
    return _event('step_finish', session, part=part)


def _error(message: str, session: str = _SESSION) -> str:
    return _event('error', session, error={'type': 'provider.invalid-request', 'message': message})


def _stream(*lines: str) -> str:
    return '\n'.join(lines) + '\n'


class TestRecordedStreams:
    """Each recorded stream to its expected summary."""

    def test_a_text_only_turn(self) -> None:
        assert parse_opencode_stream(_fixture('text-only.jsonl')) == OpencodeStreamSummary(
            prose='TEXT-ONLY-REPLY',
            result_text='TEXT-ONLY-REPLY',
            is_error=False,
            cost_usd=0.0,
            native_session_id=_SESSION,
            session_id_conflict=False,
            step_count=1,
            error_message=None,
        )

    def test_a_turn_that_writes_a_file(self) -> None:
        # The tool call's output ("Created file successfully") is not prose: only text parts are.
        assert parse_opencode_stream(
            _fixture('write-absolute-path.jsonl')
        ) == OpencodeStreamSummary(
            prose='WRITE-DONE',
            result_text='WRITE-DONE',
            is_error=False,
            cost_usd=0.0,
            native_session_id='ses_d6f53dbe6ffePhwYYe4wGekspG',
            session_id_conflict=False,
            step_count=2,
            error_message=None,
        )

    def test_a_turn_the_model_endpoint_ends_with_an_error(self) -> None:
        assert parse_opencode_stream(_fixture('stub-error.jsonl')) == OpencodeStreamSummary(
            prose='stub: no such path',
            result_text=None,
            is_error=True,
            cost_usd=None,
            native_session_id='ses_d6f53d76effevfmeapsRRBPJQB',
            session_id_conflict=False,
            step_count=1,
            error_message='stub: no such path',
        )

    def test_a_resumed_turn_reports_the_session_of_the_first(self) -> None:
        first = parse_opencode_stream(_fixture('resume-first-turn.jsonl'))
        second = parse_opencode_stream(_fixture('resume-second-turn.jsonl'))
        assert (first.result_text, second.result_text) == ('TURN-1', 'TURN-2')
        assert (
            first.native_session_id == second.native_session_id == 'ses_d6f53d189ffeEyr8tmsP9IRdfT'
        )
        assert not first.is_error
        assert not second.is_error

    def test_a_killed_child_leaves_an_error_with_its_partial_line_in_the_prose(self) -> None:
        summary = parse_opencode_stream(_fixture('truncated-mid-object.jsonl'))
        assert summary.is_error is True
        assert summary.result_text == 'WRITE-DONE'
        assert summary.cost_usd == 0.0
        assert summary.step_count == 2
        assert summary.error_message is None
        lines = summary.prose.split('\n')
        assert lines[0] == 'WRITE-DONE'
        assert lines[1].startswith('{"type":"step_finish"')

    def test_a_plain_text_line_is_prose(self) -> None:
        summary = parse_opencode_stream(_fixture('non-json-line.jsonl'))
        assert summary.prose == 'opencode: a plain-text line on the merged output\nTEXT-ONLY-REPLY'
        assert summary.result_text == 'TEXT-ONLY-REPLY'
        assert summary.is_error is False

    def test_every_fixture_ends_with_a_newline_and_names_no_machine_path(self) -> None:
        names = sorted(path.name for path in _FIXTURES.glob('*.jsonl'))
        assert len(names) == 7
        for name in names:
            data = (_FIXTURES / name).read_bytes()
            assert data.endswith(b'\n'), name
            assert not data.endswith(b'\n\n'), name
            for needle in (b'C:\\', b'C:/', b'Users', b'/home/'):
                assert needle not in data, (name, needle)


class TestTheSummaryRules:
    """Each field's rule, on streams built from the recorded schema."""

    def test_the_result_is_the_text_of_the_last_step(self) -> None:
        stream = _stream(
            _start(),
            _text('first'),
            _finish('tool-calls'),
            _start(),
            _text('second'),
            _finish('stop'),
        )
        summary = parse_opencode_stream(stream)
        assert summary.result_text == 'second'
        assert summary.prose == 'first\nsecond'
        assert summary.step_count == 2

    def test_texts_of_one_step_are_joined_in_order(self) -> None:
        summary = parse_opencode_stream(_stream(_start(), _text('one'), _text('two'), _finish()))
        assert summary.result_text == 'one\ntwo'

    def test_a_last_step_without_text_has_no_result(self) -> None:
        stream = _stream(_start(), _text('early'), _finish('tool-calls'), _start(), _finish('stop'))
        assert parse_opencode_stream(stream).result_text is None

    def test_an_error_after_a_text_is_an_error_and_both_are_prose(self) -> None:
        summary = parse_opencode_stream(_stream(_start(), _text('partial'), _error('rate limited')))
        assert summary.is_error is True
        assert summary.prose == 'partial\nrate limited'
        assert summary.error_message == 'rate limited'
        assert summary.result_text == 'partial'

    def test_an_error_after_a_stop_is_still_an_error(self) -> None:
        summary = parse_opencode_stream(
            _stream(_start(), _text('done'), _finish('stop'), _error('late'))
        )
        assert summary.is_error is True

    def test_a_turn_whose_last_step_did_not_stop_is_an_error(self) -> None:
        stream = _stream(_start(), _text('calling a tool'), _finish('tool-calls'))
        assert parse_opencode_stream(stream).is_error is True

    def test_a_turn_with_no_step_finish_is_an_error(self) -> None:
        assert parse_opencode_stream(_stream(_start(), _text('cut off'))).is_error is True

    def test_a_step_begun_after_the_stop_leaves_the_turn_unfinished(self) -> None:
        stream = _stream(_start(), _text('done'), _finish('stop'), _start())
        assert parse_opencode_stream(stream).is_error is True

    def test_the_first_error_message_is_the_error(self) -> None:
        summary = parse_opencode_stream(_stream(_start(), _error('first'), _error('second')))
        assert summary.error_message == 'first'
        assert summary.prose == 'first\nsecond'

    def test_an_error_without_a_message_still_reaches_the_prose(self) -> None:
        line = _event('error', error={'type': 'unknown', 'data': {'code': 529}})
        summary = parse_opencode_stream(_stream(line))
        assert summary.is_error is True
        assert summary.error_message is not None
        assert '529' in summary.prose

    def test_a_nested_error_message_is_read(self) -> None:
        line = _event('error', error={'name': 'APIError', 'data': {'message': 'overloaded'}})
        assert parse_opencode_stream(_stream(line)).error_message == 'overloaded'

    def test_integer_and_float_costs_are_summed(self) -> None:
        stream = _stream(
            _start(), _finish('tool-calls', cost=1), _start(), _finish('stop', cost=0.25)
        )
        summary = parse_opencode_stream(stream)
        assert summary.cost_usd == 1.25
        assert isinstance(summary.cost_usd, float)

    def test_a_cost_that_is_not_a_number_is_skipped(self) -> None:
        stream = _stream(
            _start(),
            _finish('tool-calls', cost='0.5'),
            _start(),
            _finish('tool-calls', cost=True),
            _start(),
            _finish('stop', cost=0.5),
        )
        assert parse_opencode_stream(stream).cost_usd == 0.5

    def test_no_numeric_cost_gives_none(self) -> None:
        stream = _stream(_start(), _finish('stop', cost=None))
        assert parse_opencode_stream(stream).cost_usd is None

    def test_a_cost_too_large_for_a_float_is_skipped(self) -> None:
        line = _event('step_finish', part={'reason': 'stop', 'cost': 10**400})
        assert parse_opencode_stream(_stream(_start(), line)).cost_usd is None

    def test_disagreeing_session_ids_keep_the_first_and_are_flagged(self) -> None:
        stream = _stream(
            _start('ses_first'), _text('a', 'ses_other'), _finish('stop', session='ses_first')
        )
        summary = parse_opencode_stream(stream)
        assert summary.native_session_id == 'ses_first'
        assert summary.session_id_conflict is True

    def test_an_empty_session_id_is_not_a_session(self) -> None:
        # opencode prints `"sessionID": ""` on an error raised before any session exists.
        line = _event('error', session='', error={'type': 'unknown', 'message': 'bad session id'})
        summary = parse_opencode_stream(_stream(line))
        assert summary.native_session_id is None
        assert summary.session_id_conflict is False

    def test_a_bare_json_scalar_line_is_prose(self) -> None:
        summary = parse_opencode_stream(_stream('42', _start(), _text('ok'), _finish()))
        assert summary.prose == '42\nok'
        assert summary.is_error is False

    def test_an_empty_input(self) -> None:
        assert parse_opencode_stream('') == OpencodeStreamSummary(
            prose='',
            result_text=None,
            is_error=True,
            cost_usd=None,
            native_session_id=None,
            session_id_conflict=False,
            step_count=0,
            error_message=None,
        )

    def test_crlf_line_endings_parse_like_lf(self) -> None:
        # opencode 2.2.5 ends its lines with CRLF on Windows.
        lf = _fixture('write-absolute-path.jsonl').replace('\r\n', '\n')
        assert parse_opencode_stream(lf.replace('\n', '\r\n')) == parse_opencode_stream(lf)

    def test_a_line_separator_inside_a_text_does_not_split_the_event(self) -> None:
        # JSON.stringify leaves U+2028 unescaped; only a newline ends an event.
        text = 'before\u2028after'
        stream = (
            _start() + '\n' + _text(text).replace('\\u2028', '\u2028') + '\n' + _finish() + '\n'
        )
        assert parse_opencode_stream(stream).result_text == text

    def test_deeply_nested_json_does_not_raise(self) -> None:
        summary = parse_opencode_stream('[' * 100_000 + ']' * 100_000)
        assert summary.prose.startswith('[[[')

    def test_events_of_the_wrong_shape_are_ignored(self) -> None:
        stream = _stream(
            json.dumps({'type': 'text', 'part': 'not an object'}),
            json.dumps({'type': 'text', 'part': {'text': 7}}),
            json.dumps({'type': ['step_start']}),
            json.dumps({'type': 'step_finish', 'part': {'reason': None, 'cost': 'x'}}),
            json.dumps({'sessionID': 12}),
        )
        summary = parse_opencode_stream(stream)
        assert summary.prose == ''
        assert summary.native_session_id is None
        assert summary.is_error is True


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=10), children, max_size=4)
    ),
    max_leaves=12,
)
_KINDS = st.sampled_from(['step_start', 'step_finish', 'text', 'tool_use', 'error', 'other'])
_KEYS = st.sampled_from(['part', 'error', 'sessionID', 'text', 'reason', 'cost', 'message', 'data'])


@st.composite
def _event_lines(draw: st.DrawFn) -> str:
    lines = []
    for _ in range(draw(st.integers(min_value=0, max_value=6))):
        event: dict[str, Any] = {'type': draw(_KINDS)}
        event.update(draw(st.dictionaries(_KEYS, _JSON, max_size=4)))
        line = json.dumps(event)
        if draw(st.booleans()):
            line = line[: draw(st.integers(min_value=0, max_value=len(line)))]
        lines.append(line)
    return draw(st.sampled_from(['\n', '\r\n'])).join(lines)


class TestNeverRaises:
    """The parser runs on whatever a child left on the pipe, so it must never raise."""

    @settings(max_examples=300, deadline=None)
    @given(st.text())
    def test_arbitrary_text(self, output: str) -> None:
        summary = parse_opencode_stream(output)
        assert isinstance(summary, OpencodeStreamSummary)

    @settings(max_examples=300, deadline=None)
    @given(_event_lines())
    def test_arbitrary_event_shaped_lines(self, output: str) -> None:
        summary = parse_opencode_stream(output)
        assert isinstance(summary.prose, str)
        assert summary.cost_usd is None or isinstance(summary.cost_usd, float)
        assert summary.step_count >= 0
