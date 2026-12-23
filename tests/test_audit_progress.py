import io
import json
import zipfile

import pytest

from framesprout import audit, cli, repo_engine, repository


def blob():
    return {"orders.csv": b"amount,user_id\n101,1\n"}


def saved(path):
    return json.loads((path / "audit-progress.json").read_bytes())


def checkpoint(folder, stage="audit"):
    folder.joinpath("checkpoint.json").write_text(
        json.dumps(
            {
                "inventory": {
                    "files": 1,
                    "inspected": 1,
                    "candidates": 1,
                    "skipped": 0,
                    "unreadable": [],
                    "other_readers": {},
                    "unscanned": 0,
                    "deferred": 0,
                },
                "entries": [
                    {
                        "entry": "demo.py",
                        "dir": "case-01",
                        "inputs": {},
                        "generated": [],
                        "status": "replayed",
                    }
                ],
                "checkpoint": {"completed": 1, "total": 1, "stage": stage},
            }
        ),
        encoding="utf-8",
    )


def test_group_count_is_written_only_after_all_files_and_finding(tmp_path):
    worker = audit.Audit(tmp_path, {})
    worker.evidence({"entry": "private/sample.py"}, blob(), blob())
    assert saved(tmp_path) == {"schema": 1, "confirmed_groups": 1}
    # A real filesystem conflict on the second control set must not advance the count.
    (tmp_path / "evidence/02/control").mkdir(parents=True)
    with pytest.raises(FileExistsError):
        worker.evidence({"entry": "not-persisted"}, blob(), blob())
    assert (tmp_path / "evidence/02/samples/orders.csv").is_file()
    assert len(worker.findings) == 1
    assert saved(tmp_path) == {"schema": 1, "confirmed_groups": 1}


def test_locked_progress_does_not_change_findings_or_retry(tmp_path, monkeypatch):
    worker = audit.Audit(tmp_path, {})
    worker.evidence({}, blob(), blob())
    before = (tmp_path / "audit-progress.json").read_bytes()
    original = repo_engine.os.replace
    attempts = []

    def deny(src, dest):
        if dest.name == "audit-progress.json":
            attempts.append(dest)
            raise PermissionError("temporary test lock")
        return original(src, dest)

    monkeypatch.setattr(repo_engine.os, "replace", deny)
    worker.evidence({}, blob(), blob())
    assert len(worker.findings) == 2 and len(attempts) == 1
    assert (tmp_path / "audit-progress.json").read_bytes() == before
    assert not list(tmp_path.glob("audit-progress.json.*.tmp"))


def test_only_partial_audit_checkpoint_can_use_a_progress_marker(tmp_path):
    (tmp_path / "audit-progress.json").write_text('{"schema":1,"confirmed_groups":3}', encoding="utf-8")
    assert repository._preserved_report(tmp_path) == {}
    checkpoint(tmp_path, "entries")
    assert "confirmed_evidence_groups" not in repository._preserved_report(tmp_path)["checkpoint"]
    checkpoint(tmp_path)
    part = repository._preserved_report(tmp_path)
    assert part["checkpoint"]["confirmed_evidence_groups"] == 3
    assert "audit" not in part and "status" not in part
    text = repository._completion_message("分析中断，", "请复核。", part)
    assert "至少 3 组" in text and "未完成" in text


@pytest.mark.parametrize(
    "bad",
    [
        b"{",
        b'{"schema":1,"confirmed_groups":true}',
        b'{"schema":true,"confirmed_groups":3}',
        b'{"schema":1,"confirmed_groups":33}',
        b'{"schema":2,"confirmed_groups":1}',
        b'{"schema":1,"confirmed_groups":5,"extra":"private"}',
        b" " * 300,
    ],
)
def test_unusable_metadata_is_never_a_success_signal(tmp_path, bad):
    checkpoint(tmp_path)
    (tmp_path / "audit-progress.json").write_bytes(bad)
    part = repository._preserved_report(tmp_path)
    assert part["checkpoint"] == {"completed": 1, "total": 1, "stage": "audit"}
    assert "status" not in part


def test_actual_worker_final_output_conflict_recovers_only_lower_bound(tmp_path, monkeypatch):
    original = cli.run_dir

    def conflicting_output(root):
        folder = original(root)
        (folder / "analysis.json").mkdir()
        return folder

    monkeypatch.setattr(cli, "run_dir", conflicting_output)
    code = (
        "import pandas as pd\n"
        'users=pd.read_csv("users.csv",usecols=["user_id","city"])\n'
        'orders=pd.read_csv("orders.csv",usecols=["user_id","amount"])\n'
        'joined=orders.merge(users,on="user_id")\n'
        'print(joined.groupby("city")["amount"].sum().reset_index())\n'
    )
    fixture = io.BytesIO()
    with zipfile.ZipFile(fixture, "w") as z:
        z.writestr("project/main.py", code)
    (tmp_path / "fixture.zip").write_bytes(fixture.getvalue())
    args = repository.desktop_arguments(["--archive", "fixture.zip", "--no-history", "--json"])
    result, exit_code = repository.run_repository(args, tmp_path)
    assert exit_code == 2 and result["status"] != "replayed"
    assert "audit" not in result and "数值对照未完成" in result["error"]
    folder = tmp_path / result["run"]
    lower = saved(folder)["confirmed_groups"]
    assert lower > 0 and result["checkpoint"]["confirmed_evidence_groups"] == lower
    assert json.loads((folder / "report.json").read_bytes()) == result
    assert (folder / "run.log").is_file() and (folder / "report.html").is_file()
