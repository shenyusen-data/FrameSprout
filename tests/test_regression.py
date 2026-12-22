import hashlib
import json
from pathlib import Path

SCRIPT = """import pandas as pd

items = pd.read_csv("items.csv", usecols=["units", "price"])
items["total"] = items["units"] * items["price"]
print(items[["units", "total"]])
"""

CHANGED_SCRIPT = SCRIPT.replace(
    'items["total"] = items["units"] * items["price"]',
    'items["total"] = items["units"] * items["price"] + 1',
)


def write_notebook(path: Path, changed: bool = False) -> None:
    calculation = 'df["total"] = df["units"] * df["price"]'
    if changed:
        calculation += " + 1"
    doc = {
        "cells": [
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": (
                    'import pandas as pd\n\ndf = pd.read_csv("items.csv", '
                    'usecols=["units", "price"])\n'
                    f"{calculation}\n"
                ),
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": 'result = df[["units", "total"]]\nresult',
            },
        ],
        "metadata": {},
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    path.write_text(json.dumps(doc), encoding="utf8")


def staged_samples(report: dict, cid: str = "case-01") -> dict[str, bytes]:
    folder = Path(report["run"]) / cid / "samples"
    return {
        path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*.csv"))
    }


def test_script_lifecycle_integrity_and_missing_dependency(cli, tmp_path):
    entry = tmp_path / "main.py"
    original = SCRIPT.encode("utf8")
    entry.write_bytes(original)

    recorded = cli("record", "main.py", "--trusted", "--rows", "4", "--cases", "1", "--timeout", "60")
    assert recorded["status"] == "ready"
    assert recorded["mode"] == "trusted"
    assert recorded["entry"] == "main.py"
    assert [case["status"] for case in recorded["cases"]] == ["stable"]
    assert Path(recorded["run"], "candidate.json").is_file()
    assert Path(recorded["run"], "report.html").is_file()
    assert not Path("items.csv").exists()
    assert entry.read_bytes() == original

    run = Path(recorded["run"])
    candidate = run / "candidate.json"
    candidate_bytes = candidate.read_bytes()
    candidate.write_bytes(candidate_bytes + b"\n")
    tampered = cli("pin", recorded["run"], code=2)
    assert "Candidate changed. Record again." in tampered["error"]
    candidate.write_bytes(candidate_bytes)

    entry.write_bytes(CHANGED_SCRIPT.encode("utf8"))
    stale = cli("pin", recorded["run"], code=2)
    assert "Code changed since recording. Record again." in stale["error"]
    entry.write_bytes(original)

    unsafe_suite = cli("pin", recorded["run"], "--suite", "../outside.json", code=2)
    assert unsafe_suite["error"]
    assert not (tmp_path.parent / "outside.json").exists()

    pinned = cli("pin", recorded["run"])
    assert pinned["status"] == "pinned"
    assert pinned["suite"] == "framesprout.cases.json"
    assert pinned["selected"] == ["case-01"]
    suite_path = tmp_path / "framesprout.cases.json"
    suite_bytes = suite_path.read_bytes()
    suite = json.loads(suite_bytes)
    assert suite["config"]["mode"] == "trusted"
    assert suite["config"]["entry"] == "main.py"
    assert suite["source"].keys() == {"main.py"}
    assert len(suite["cases"]) == 1

    again = cli("pin", recorded["run"], code=2)
    assert "Existing suites are preserved." in again["error"]
    assert suite_path.read_bytes() == suite_bytes

    recorded_inputs = staged_samples(recorded)
    assert set(recorded_inputs) == {"items.csv"}
    saved_inputs = recorded_inputs["items.csv"]
    assert suite["cases"][0]["inputs"]["items.csv"].encode("utf8") == saved_inputs
    digest = hashlib.sha256(saved_inputs).hexdigest()
    assert suite["cases"][0]["sha256"] == {"items.csv": digest}
    assert recorded["cases"][0]["sha256"] == {"items.csv": digest}

    verified = cli("verify", "--trusted", "--timeout", "60")
    assert verified["status"] == "passed"
    assert [case["status"] for case in verified["cases"]] == ["passed"]
    assert verified["cases"][0]["sha256"] == {"items.csv": digest}
    assert verified["cases"][0]["results"]["variable:@display"]["status"] == "same"
    assert staged_samples(verified) == recorded_inputs
    assert suite_path.read_bytes() == suite_bytes
    assert not Path("items.csv").exists()

    entry.write_text(CHANGED_SCRIPT, encoding="utf8")
    changed = cli("verify", "--trusted", "--timeout", "60", code=1)
    assert changed["status"] == "failed"
    assert [case["status"] for case in changed["cases"]] == ["failed"]
    difference = changed["cases"][0]["results"]["variable:@display"]
    assert difference["status"] == "different"
    assert difference["count"] > 0
    assert staged_samples(changed) == recorded_inputs
    assert suite_path.read_bytes() == suite_bytes

    entry.write_bytes(original)
    restored = cli("verify", "--trusted", "--timeout", "60")
    assert restored["status"] == "passed"
    assert restored["cases"][0]["results"]["variable:@display"]["status"] == "same"
    assert staged_samples(restored) == recorded_inputs
    assert suite_path.read_bytes() == suite_bytes

    hostile_suite = cli("verify", "--trusted", "--suite", "../outside.json", code=2)
    assert hostile_suite["error"]
    assert not (tmp_path.parent / "outside.json").exists()

    tampered_suite = json.loads(suite_bytes)
    tampered_suite["cases"][0]["inputs"]["items.csv"] = "units,price\n999,1.0\n"
    suite_path.write_text(json.dumps(tampered_suite), encoding="utf8")
    rejected = cli("verify", "--trusted", code=2)
    assert "Input fingerprint mismatch. Review the saved CSV." in rejected["error"]
    assert not Path(rejected["run"], "project").exists()
    suite_path.write_bytes(suite_bytes)

    missing = "framesprout_dependency_not_installed_12345"
    entry.write_text(f"import {missing}\n{SCRIPT}", encoding="utf8")
    failure = cli("verify", "--trusted", "--timeout", "60", code=2)
    assert failure["status"] == "unverified"
    case = failure["cases"][0]
    assert case["status"] == "unverified"
    assert "ModuleNotFoundError" in case["reason"]
    assert f"module={missing}" in case["reason"]
    assert "Traceback" not in json.dumps(failure)
    assert not Path(failure["run"], "project").exists()


def test_notebook_record_pin_verify_and_mocked_change_recovery(cli, tmp_path, monkeypatch):
    entry = tmp_path / "analysis.ipynb"
    write_notebook(entry)
    original = entry.read_bytes()

    recorded = cli(
        "record", "analysis.ipynb", "--trusted", "--rows", "4", "--cases", "1", "--timeout", "60"
    )
    assert recorded["status"] == "ready"
    assert recorded["entry"] == "analysis.ipynb"
    assert [case["status"] for case in recorded["cases"]] == ["stable"]
    assert entry.read_bytes() == original
    recorded_inputs = staged_samples(recorded)

    pinned = cli("pin", recorded["run"])
    assert pinned["status"] == "pinned"
    suite_path = tmp_path / "framesprout.cases.json"
    suite_bytes = suite_path.read_bytes()
    suite = json.loads(suite_bytes)
    assert suite["config"]["entry"] == "analysis.ipynb"
    assert suite["cases"][0]["inputs"]["items.csv"].encode("utf8") == recorded_inputs["items.csv"]

    verified = cli("verify", "--trusted", "--timeout", "60")
    assert verified["status"] == "passed"
    assert verified["cases"][0]["results"]["variable:@display"]["status"] == "same"
    assert staged_samples(verified) == recorded_inputs
    assert entry.read_bytes() == original
    assert suite_path.read_bytes() == suite_bytes

    expected = suite["cases"][0]["expected"]

    def changed_run(root, attempt, model, expect, timeout, include, *, capture=None):
        tables = json.loads(json.dumps(expected))
        tables["variable:@display"]["rows"][0][1] += 1
        return {"passed": True, "tables": tables, "merge_rows": []}

    from framesprout import regression

    monkeypatch.setattr(regression, "run", changed_run)
    write_notebook(entry, changed=True)
    changed = cli("verify", "--trusted", "--timeout", "60", code=1)
    assert changed["status"] == "failed"
    assert changed["cases"][0]["results"]["variable:@display"]["status"] == "different"
    assert staged_samples(changed) == recorded_inputs

    def restored_run(root, attempt, model, expect, timeout, include, *, capture=None):
        return {
            "passed": True,
            "tables": json.loads(json.dumps(expected)),
            "merge_rows": [],
        }

    monkeypatch.setattr(regression, "run", restored_run)
    entry.write_bytes(original)
    restored = cli("verify", "--trusted", "--timeout", "60")
    assert restored["status"] == "passed"
    assert restored["cases"][0]["results"]["variable:@display"]["status"] == "same"
    assert staged_samples(restored) == recorded_inputs
    assert suite_path.read_bytes() == suite_bytes


def test_nondeterministic_record_is_not_ready(cli, tmp_path, monkeypatch):
    (tmp_path / "unstable.py").write_text(
        """import time
import pandas as pd

items = pd.read_csv("items.csv", usecols=["units", "price"])
items["nonce"] = time.time_ns()
print(items[["units", "nonce"]])
""",
        encoding="utf8",
    )

    from framesprout import regression

    calls = 0

    def unstable_run(root, attempt, model, expect, timeout, include, *, capture=None):
        nonlocal calls
        calls += 1
        table = {
            "columns": ["units", "total"],
            "keys": [],
            "ordered": False,
            "rows": [[1, calls]],
        }
        return {"passed": True, "tables": {"variable:@display": table}, "merge_rows": []}

    monkeypatch.setattr(regression, "run", unstable_run)
    report = cli("record", "unstable.py", "--trusted", "--rows", "4", "--cases", "1", code=2)
    assert report["status"] == "unverified"
    assert report["cases"][0]["status"] == "unverified"
    assert "Repeated executions disagree." in report["cases"][0]["reason"]
    assert not Path(report["run"], "candidate.json").exists()


def test_verify_reports_changed_output_shape_as_failure(cli, tmp_path, monkeypatch):
    (tmp_path / "main.py").write_text(SCRIPT, encoding="utf8")
    table = {
        "columns": ["units", "total"],
        "keys": [],
        "ordered": False,
        "rows": [[2, 20.0]],
    }

    def stable_run(root, attempt, model, expect, timeout, include, *, capture=None):
        return {"passed": True, "tables": {"variable:@display": table}, "merge_rows": []}

    from framesprout import regression

    monkeypatch.setattr(regression, "run", stable_run)
    recorded = cli("record", "main.py", "--trusted", "--rows", "2", "--cases", "1")
    cli("pin", recorded["run"])

    def changed_shape(root, attempt, model, expect, timeout, include, *, capture=None):
        return {
            "passed": False,
            "checks": [{"name": "total", "passed": False, "message": "Missing output columns: total"}],
            "merge_rows": [],
        }

    monkeypatch.setattr(regression, "run", changed_shape)
    result = cli("verify", "--trusted", code=1)
    assert result["status"] == "failed"
    assert result["cases"][0]["status"] == "failed"
    assert "Missing output columns: total" in result["cases"][0]["reason"]


def test_trusted_flag_unsafe_paths_and_missing_suite_are_rejected(cli, tmp_path):
    (tmp_path / "main.py").write_text(
        'open("executed.flag", "w", encoding="utf8").write("ran")\n',
        encoding="utf8",
    )
    untrusted = cli("record", "main.py", code=2)
    assert "Use --trusted" in untrusted["error"]
    no_verify = cli("verify", code=2)
    assert "Use --trusted" in no_verify["error"]
    assert not Path("executed.flag").exists()
    assert not Path(".framesprout").exists()

    for entry in ("../outside.py", "nested/../../outside.py", "C:/outside/main.py"):
        report = cli("record", entry, "--trusted", code=2)
        assert report["error"]
        assert not Path(report["run"], "project").exists()
    assert not Path("executed.flag").exists()

    for run in ("../run", ".framesprout/runs/../run", ".framesprout/runs/escape/extra"):
        report = cli("pin", run, code=2)
        assert "Choose a local record run." in report["error"]

    report = cli("verify", "--trusted", "--suite", "missing.cases.json", code=2)
    assert "Expected a regular file" in report["error"]
