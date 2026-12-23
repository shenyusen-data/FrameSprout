import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def tool():
    spec = importlib.util.spec_from_file_location(
        "verify_replay", ROOT / "desktop" / "verify_replay.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_empty_stdout_preserves_actual_exit_and_partial_checkpoint(tmp_path):
    harness = tool()
    run = tmp_path / "trial"
    src = """
from pathlib import Path
import sys
d = Path('.framesprout/runs/demo')
(d / 'case-01').mkdir(parents=True)
(d / 'case-01/report.json').write_text('{}')
(d / 'checkpoint.json').write_text('{"checkpoint":{"stage":"audit","completed":3,"total":3}}')
sys.exit(17)
"""
    result = harness.observe([sys.executable, "-c", src], run)
    assert read(run / "target-exit.json")["returncode"] == 17
    assert (run / "stdout.raw").read_bytes() == b""
    assert (run / "stderr.raw").read_bytes() == b""
    assert result["verdict"] == "not_verified"
    assert {"unexpected_exit", "missing_stdout", "missing_root_report"} <= set(result["issues"])
    assert result["artifacts"]["checkpoint"] == {"stage": "audit", "completed": 3, "total": 3}
    assert result["artifacts"]["entry_reports"] == 1
    assert not (run / ".framesprout/runs/demo/report.json").exists()


def test_exit_receipt_precedes_parser_even_if_verifier_fails(tmp_path, monkeypatch):
    harness = tool()
    run = tmp_path / "trial"

    def fail(*args, **kwargs):
        assert read(run / "target-exit.json")["returncode"] == 23
        assert (run / "stdout.raw").read_bytes() == b"not JSON"
        raise RuntimeError("validator test failure")

    monkeypatch.setattr(harness, "verify", fail)
    with pytest.raises(RuntimeError, match="validator test failure"):
        harness.observe(
            [sys.executable, "-c", "import sys;sys.stdout.write('not JSON');sys.exit(23)"], run
        )
    assert read(run / "target-exit.json")["returncode"] == 23


def test_invalid_utf8_is_unverified_and_raw_bytes_retained(tmp_path):
    harness = tool()
    run = tmp_path / "trial"
    result = harness.observe(
        [sys.executable, "-c", "import sys;sys.stdout.buffer.write(bytes([255]))"], run
    )
    assert result["verdict"] == "not_verified"
    assert "invalid_stdout" in result["issues"]
    assert (run / "stdout.raw").read_bytes() == b"\xff"
    assert read(run / "target-exit.json")["returncode"] == 0


def test_verified_requires_matching_report_and_expected_counts_and_clean_temp(tmp_path):
    harness = tool()
    run = tmp_path / "trial"
    src = """
import json,sys
from pathlib import Path
d = Path('.framesprout/runs/example')
d.mkdir(parents=True)
r = {'status':'replayed','counts':{'replayed':3},'generated':5}
(d / 'report.json').write_text(json.dumps(r))
(d / 'report.html').write_text('example')
(d / 'run.log').write_text('status: replayed')
print(json.dumps(r))
"""
    result = harness.observe([sys.executable, "-c", src], run, entries=3, samples=5)
    assert result["verdict"] == "verified"
    assert read(run / "verification.json") == result
    assert not result["issues"]
    folder = run / ".framesprout/runs/example"
    (folder / "report.json").write_text("{}")
    (run / "temp/_MEI-test").mkdir()
    failure = harness.verify(run, 0, entries=4, samples=7)
    assert {"stdout_report_mismatch", "entry_count", "sample_count", "mei_remaining"} <= set(
        failure["issues"]
    )


def test_refuses_to_reuse_existing_evidence_directory(tmp_path):
    harness = tool()
    run = tmp_path / "trial"
    run.mkdir()
    marker = run / "stdout.raw"
    marker.write_bytes(b"previous evidence")
    with pytest.raises(FileExistsError):
        harness.observe([sys.executable, "-c", "print('would clobber')"], run)
    assert marker.read_bytes() == b"previous evidence"


@pytest.mark.parametrize(
    ("expect", "error", "code", "verified"),
    [
        ("invalid-zip", "BadZipFile", 2, True),
        ("invalid-zip", "BadZipFile", 0, False),
        ("invalid-zip", "unrelated", 2, False),
        ("reject-trusted", "不接受 --trusted", 2, True),
        ("reject-trusted", "unrelated", 2, False),
    ],
)
def test_negative_cases_require_both_correct_exit_and_intended_error(
    tmp_path, expect, error, code, verified
):
    harness = tool()
    dest = tmp_path
    folder = dest / ".framesprout/runs/example"
    folder.mkdir(parents=True)
    (dest / "temp").mkdir()
    (folder / "run.log").write_text("status: error")
    payload = json.dumps({"status": "error", "error": error})
    (dest / "stdout.raw").write_bytes(payload.encode("utf-8") if expect == "invalid-zip" else b"")
    (dest / "stderr.raw").write_bytes(error.encode("utf-8") if expect == "reject-trusted" else b"")
    if expect == "invalid-zip":
        (folder / "report.json").write_text(payload)
        (folder / "report.html").write_text("error")
    assert (harness.verify(dest, code, expect=expect)["verdict"] == "verified") is verified


def test_optional_audit_marks_original_boundary_without_claiming_completion(tmp_path):
    harness = tool()
    dest = tmp_path
    run = dest / ".framesprout/runs/test"
    for number in ("01", "02", "03"):
        for role in ("samples", "control"):
            directory = run / "evidence" / number / role
            directory.mkdir(parents=True)
            (directory / "a.csv").write_bytes(b"x\n1\n")
            (directory / "b.csv").write_bytes(b"x\n2\n")
    before, _ = harness.artifacts(dest)
    assert "audit_evidence" not in before
    state, _ = harness.artifacts(dest, watch_audit=True)
    assert state["audit_evidence"] == {"groups_seen": 3, "last_group": "03"}
    # Directory visibility is a lower bound, not proof that its CSVs were written.
    (run / "evidence/04").mkdir()
    state, _ = harness.artifacts(dest, watch_audit=True)
    assert state["audit_evidence"] == {"groups_seen": 4, "last_group": "04"}
    assert not (run / "evidence/04" / "samples").exists()
    assert not (run / "report.json").exists()


def test_observer_captures_final_audit_mark_even_when_no_timer_tick(tmp_path):
    harness = tool()
    dest = tmp_path / "observed"
    command = [
        sys.executable,
        "-c",
        "from pathlib import Path; Path('.framesprout/runs/a/evidence/01').mkdir(parents=True)",
    ]
    result = harness.observe(command, dest, watch_audit=True)
    assert result["artifacts"]["audit_evidence"] == {"groups_seen": 1, "last_group": "01"}
    assert result["verdict"] == "not_verified"
    assert read(dest / "target-exit.json")["returncode"] == 0
