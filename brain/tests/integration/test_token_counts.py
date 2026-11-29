"""Token counts in the evaluation report (measurement only; nothing about the turn changes).

The adapter reads Gemini's usage_metadata from every answered call, the chat graph adds a turn's
calls up, and `brain-worker eval-assistant` records them per question with totals and the average
per question in the .md and .json reports; a merged report sums its parts.
"""

import json
from datetime import UTC, datetime

import pytest
import time_machine

from brain.assistant.graph import run_turn
from brain.assistant.model import GeminiModel, ModelUnusable, ToolSpec, Usage
from brain.config import get_settings
from brain.jobs.cli import main

from evalset_scripts import SCRIPTS, all_steps
from fake_gemini import empty, function_call, text
from scripted_model import Call, Fail, ScriptedModel

FROZEN = datetime(2026, 11, 25, 9, 15, tzinfo=UTC)
PER_CALL = Usage(calls=1, input_tokens=1000, output_tokens=50, total_tokens=1050)
ORDER = ["E01", "A02", "A03", "E04", "E05", "A06", "E07", "A08", "E09", "A10"]
TOOLS = [ToolSpec("get_risk_list", "The newest risk rows.", {"type": "object", "properties": {}})]
ASK = [{"role": "user", "text": "Which products are at high risk?"}]


def _install(monkeypatch, fake_clock, steps, usage=PER_CALL, model_id="gemini-3.5-flash-lite"):
    stand_in = ScriptedModel(*steps, clock=fake_clock, usage=usage)
    stand_in.model_id = model_id
    monkeypatch.setattr("brain.assistant.model.model_from_settings", lambda: stand_in)
    return stand_in


def _generate():
    return GeminiModel(get_settings()).generate(
        system="You are a test.", contents=ASK, tools=TOOLS, timeout_s=5.0
    )


# ---------------------------------------------------------------- the adapter


def test_the_adapter_reads_usage_metadata(gemini_env) -> None:
    gemini_env.answer(
        text(
            "P003 is high.",
            usage={
                "promptTokenCount": 1200,
                "candidatesTokenCount": 45,
                "thoughtsTokenCount": 30,
                "totalTokenCount": 1275,
            },
        )
    )
    turn = _generate()
    assert turn.usage == Usage(calls=1, input_tokens=1200, output_tokens=75, total_tokens=1275)


def test_an_answer_without_counts_is_one_call_and_no_tokens(gemini_env) -> None:
    gemini_env.answer(function_call("get_risk_list", {}))
    assert _generate().usage == Usage(calls=1)


def test_an_unusable_answer_keeps_its_counts(gemini_env) -> None:
    gemini_env.answer(empty(usage={"promptTokenCount": 900, "totalTokenCount": 900}))
    with pytest.raises(ModelUnusable) as caught:
        _generate()
    assert caught.value.usage == Usage(calls=1, input_tokens=900, total_tokens=900)


# ---------------------------------------------------------------- one chat turn


def test_a_turn_adds_up_its_model_calls(first_night, worker_session, fake_clock) -> None:
    model = ScriptedModel(*SCRIPTS["E01"], clock=fake_clock, usage=PER_CALL)
    messages = [{"role": "manager", "text": "Which products are at high risk right now?"}]
    result = run_turn(worker_session, messages, model, get_settings())
    assert result.outcome == "answered"
    calls = len(SCRIPTS["E01"])
    assert model.calls == calls
    assert result.usage == Usage(calls, 1000 * calls, 50 * calls, 1050 * calls)


def test_an_offline_turn_keeps_the_calls_before_it(first_night, worker_session, fake_clock) -> None:
    first = Usage(calls=1, input_tokens=700, output_tokens=20, total_tokens=720)
    model = ScriptedModel(Call("get_risk_list", usage=first), Fail("unreachable"), clock=fake_clock)
    messages = [{"role": "manager", "text": "Which products are at high risk right now?"}]
    result = run_turn(worker_session, messages, model, get_settings())
    assert result.outcome == "offline" and result.usage == first


# ---------------------------------------------------------------- the report


def test_the_report_counts_tokens_per_question(
    first_night, monkeypatch, fake_clock, tmp_path, capsys
) -> None:
    _install(monkeypatch, fake_clock, all_steps())
    with time_machine.travel(FROZEN, tick=False):
        assert main(["eval-assistant", "--out", str(tmp_path)]) == 0
    data = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    calls = {qid: len(SCRIPTS[qid]) for qid in ORDER}
    for item in data["results"]:
        n = calls[item["id"]]
        assert (
            item["model_calls"],
            item["input_tokens"],
            item["output_tokens"],
            item["total_tokens"],
        ) == (n, 1000 * n, 50 * n, 1050 * n)
    total_calls = sum(calls.values())
    tokens = data["tokens"]
    assert tokens["measured_questions"] == 10
    assert tokens["model_calls"] == total_calls
    assert tokens["input_tokens"] == 1000 * total_calls
    assert tokens["output_tokens"] == 50 * total_calls
    assert tokens["total_tokens"] == 1050 * total_calls
    assert tokens["average_per_question"]["total_tokens"] == round(1050 * total_calls / 10, 1)
    assert tokens["average_per_question"]["model_calls"] == round(total_calls / 10, 1)

    report = next(tmp_path.glob("*.md")).read_text(encoding="utf-8")
    assert "| Tokens | Model calls | Input tokens | Output tokens | Total tokens |" in report
    assert (
        f"| Total | {total_calls:,} | {1000 * total_calls:,} | {50 * total_calls:,} "
        f"| {1050 * total_calls:,} |"
    ) in report
    assert f"| Average per question | {total_calls / 10:,.1f} |" in report
    assert "output tokens include thinking tokens" in report
    n = calls["E01"]
    assert f"- Model calls: {n}; tokens: input {1000 * n:,}, output {50 * n:,}" in report
    out = capsys.readouterr().out
    assert f"calls={total_calls} tokens={1050 * total_calls}" in out and "measured=10/10" in out


def _part(monkeypatch, fake_clock, folder, ids, when, usage=PER_CALL):
    _install(monkeypatch, fake_clock, [s for q in ids for s in SCRIPTS[q]], usage=usage)
    with time_machine.travel(when, tick=False):
        assert main(["eval-assistant", "--out", str(folder), "--only", ",".join(ids)]) == 0
    return next(folder.glob("*.json"))


def test_a_merged_report_sums_its_parts(first_night, monkeypatch, fake_clock, tmp_path) -> None:
    english = ["E01", "E04", "E05", "E07", "E09"]
    arabic = ["A02", "A03", "A06", "A08", "A10"]
    other = Usage(calls=1, input_tokens=2000, output_tokens=10, total_tokens=2010)
    one = _part(monkeypatch, fake_clock, tmp_path / "en", english, FROZEN)
    later = datetime(2026, 11, 26, 8, 0, tzinfo=UTC)
    two = _part(monkeypatch, fake_clock, tmp_path / "ar", arabic, later, usage=other)
    with time_machine.travel(later, tick=False):
        assert (
            main(["eval-assistant", "--out", str(tmp_path / "m"), "--merge", str(one), str(two)])
            == 0
        )
    merged = json.loads(next((tmp_path / "m").glob("*.json")).read_text(encoding="utf-8"))
    parts = [json.loads(p.read_text(encoding="utf-8"))["tokens"] for p in (one, two)]
    for key in ("model_calls", "input_tokens", "output_tokens", "total_tokens"):
        assert merged["tokens"][key] == parts[0][key] + parts[1][key]
    assert merged["tokens"]["measured_questions"] == 10
    assert merged["tokens"]["average_per_question"]["total_tokens"] == round(
        (parts[0]["total_tokens"] + parts[1]["total_tokens"]) / 10, 1
    )


def test_a_merge_with_an_older_part_says_what_was_measured(
    first_night, monkeypatch, fake_clock, tmp_path
) -> None:
    english = ["E01", "E04", "E05", "E07", "E09"]
    old = _part(monkeypatch, fake_clock, tmp_path / "en", english, FROZEN)
    data = json.loads(old.read_text(encoding="utf-8"))  # as written before tokens were counted
    data.pop("tokens")
    for item in data["results"]:
        for key in ("model_calls", "input_tokens", "output_tokens", "total_tokens"):
            item.pop(key)
    old.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    later = datetime(2026, 11, 26, 8, 0, tzinfo=UTC)
    new = _part(monkeypatch, fake_clock, tmp_path / "ar", ["A02", "A03"], later)
    with time_machine.travel(later, tick=False):
        assert (
            main(["eval-assistant", "--out", str(tmp_path / "m"), "--merge", str(old), str(new)])
            == 0
        )
    merged = json.loads(next((tmp_path / "m").glob("*.json")).read_text(encoding="utf-8"))
    measured = json.loads(new.read_text(encoding="utf-8"))["tokens"]
    assert merged["tokens"]["measured_questions"] == 2
    assert merged["tokens"]["total_tokens"] == measured["total_tokens"]
    assert merged["tokens"]["average_per_question"]["total_tokens"] == round(
        measured["total_tokens"] / 2, 1
    )
    report = next((tmp_path / "m").glob("*.md")).read_text(encoding="utf-8")
    assert "Measured for 2 of 7 questions" in report
    assert "- Model calls and tokens: not measured (an older report)" in report
