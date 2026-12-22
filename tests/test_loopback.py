"""Boundaries for the isolated cold and warm CLI checks."""

import json
import subprocess

import pytest

import benchmark
from regression.loopback import gateway_instance, idle
from regression.probe_twin import added_text


def test_idle_waits_for_test_gateway_without_contacting_it(tmp_path, monkeypatch):
    marker = tmp_path / "gateway.pid"
    marker.write_text("starting")
    waits = []

    def retire(delay):
        waits.append(delay)
        marker.unlink()

    monkeypatch.setattr("regression.loopback.time.sleep", retire)
    idle(tmp_path)
    assert waits == [0.25]


def test_busy_fixture_times_out_without_deleting_the_marker(tmp_path):
    marker = tmp_path / "gateway.pid"
    marker.write_text("draining")
    with pytest.raises(RuntimeError, match="did not become idle"):
        idle(tmp_path, timeout=0)
    assert marker.read_text() == "draining"


def test_gateway_instance_includes_start_time_not_arguments(tmp_path):
    marker = tmp_path / "gateway.pid"
    record = {
        "pid": 123,
        "kind": "hermes-gateway",
        "start_time": 160,
        "argv": ["sample"],
    }
    marker.write_text(json.dumps(record))
    first = gateway_instance(tmp_path)
    marker.write_text(json.dumps(dict(record, argv=["changed"])))
    assert gateway_instance(tmp_path) == first
    marker.write_text(json.dumps(dict(record, start_time=161)))
    assert gateway_instance(tmp_path) != first


def test_invalid_gateway_identity_fails_closed(tmp_path):
    marker = tmp_path / "gateway.pid"
    good = {"pid": 123, "kind": "hermes-gateway", "start_time": 160}
    for value in ("{", "null", "[]", "{}", '{"pid":123}'):
        marker.write_text(value)
        with pytest.raises(RuntimeError, match="Missing test gateway identity"):
            gateway_instance(tmp_path)
    for change in ({"pid": True}, {"kind": "worker"}, {"start_time": None}):
        marker.write_text(json.dumps(dict(good, **change)))
        with pytest.raises(RuntimeError, match="Missing test gateway identity"):
            gateway_instance(tmp_path)


def test_failed_resume_has_private_diagnostics_and_no_retry(tmp_path, monkeypatch):
    calls = []

    def fail(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(
            argv, 1, stdout="Gateway busy: SAMPLE_BODY", stderr="SAMPLE_ERROR"
        )

    monkeypatch.setattr(benchmark.subprocess, "run", fail)
    with pytest.raises(RuntimeError) as exc:
        benchmark.invoke(
            tmp_path / "hermes",
            tmp_path,
            "http://127.0.0.1:1",
            "SAMPLE_QUERY",
            resume=True,
        )
    assert len(calls) == 1
    assert calls[0][-2:] == ["--resume", "latest"]
    failure = str(exc.value)
    assert "gateway" in failure and "busy" in failure and "resume=True" in failure
    assert "SAMPLE" not in failure


def test_count_measures_different_draft_prefixes_and_quotes():
    for question in ("给客户回句话。", "另一条新消息", "引文\n\n[不要删掉]"):
        assert added_text(question, question) == ""
        assert added_text("[草稿]\n\n" + question, question) == "[草稿]\n\n"
        assert added_text(question + "\n\n[提示]", question) == "\n\n[提示]"


def test_count_includes_text_parts_and_excludes_images():
    question = "测试"
    data = [
        {"type": "input_text", "text": "[确认]"},
        {"type": "input_image"},
        {"type": "input_text", "text": question},
    ]
    assert added_text(data, question) == "[确认]\n\n"


def test_count_fails_instead_of_reporting_unknown_layout_as_free():
    with pytest.raises(AssertionError, match="cannot measure"):
        added_text("unexpected text", "question")


def test_wait_for_last_log_flush_after_marker_removal(tmp_path, monkeypatch):
    from regression import loopback

    path = tmp_path / "gateway.pid"
    path.write_text(
        json.dumps({"kind": "hermes-gateway", "pid": 123, "start_time": 456})
    )
    calls = []

    def closing(pid, start):
        calls.append((pid, start))
        return len(calls) == 1

    monkeypatch.setattr(loopback, "_exiting", closing)
    monkeypatch.setattr(loopback.time, "sleep", lambda _: path.unlink(missing_ok=True))
    idle(tmp_path)
    assert calls == [(123, 456)] * 2


@pytest.mark.parametrize(
    ("state", "birth", "expected"),
    [("S", 45, True), ("R", 77, False), ("Z", 45, False)],
)
def test_only_wait_for_the_exact_live_linux_gateway(
    monkeypatch, state, birth, expected
):
    from regression import loopback

    def proc(path):
        assert str(path) == "/proc/123/stat"
        return (f"123 (worker ) name) {state} " + "0 " * 18 + str(birth)).encode()

    monkeypatch.setattr(loopback.Path, "read_bytes", proc)
    assert loopback._exiting(123, 45) == expected
