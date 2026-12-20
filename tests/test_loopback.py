"""Boundaries for the isolated cold and warm CLI checks."""

import json
import subprocess

import pytest

import benchmark
from regression.loopback import gateway_instance, idle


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
