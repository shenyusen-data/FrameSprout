import io
import json
import stat
import zipfile
from pathlib import Path

import pytest
from conftest import ROOT

from framesprout.gui import arguments, result_text
from framesprout.model import Problem
from framesprout.repo_engine import evaluate
from framesprout.repo_report import html_report
from framesprout.repository import summarize
from framesprout.snapshot import Snapshot, github_url

SHA = "a" * 40
CODE = 'import pandas as pd\ndf=pd.read_csv("a.csv",usecols=["id","value"])\n'
SHOP = (ROOT / "examples/shop/main.py").read_bytes()
NB = (ROOT / "examples/workshops/attendance.ipynb").read_bytes()
WAREHOUSE = (ROOT / "examples/warehouse/report.py").read_bytes()


def archive(files, sha=SHA):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.comment = sha.encode()
        for path, content in files.items():
            z.writestr("root/" + path, content)
    return buffer.getvalue()


@pytest.fixture
def process(tmp_path):
    def check(files, **opts):
        folder = tmp_path / f"trial{len(list(tmp_path.iterdir()))}"
        folder.mkdir()
        cfg = {"limit": 8, "rows": 30, "seed": 42, "mode": "replay", "synthetic": False, **opts}
        data = archive(files)
        result = evaluate(data, cfg, folder)
        result.update(version="test", mode=cfg["mode"], seed=42, rows=30, repo="demo/sample")
        result["status"], code = summarize(result)
        html_report(result)
        return result, folder, code

    return check


@pytest.mark.parametrize(
    "name", ["org/repo", "https://github.com/org/repo", "https://github.com/org/repo.git/"]
)
def test_valid_repo_url(name):
    assert github_url(name) == ("org/repo", "https://codeload.github.com/org/repo/zip/HEAD")
    assert github_url(name, "demo/v2")[1].endswith("/demo/v2")


@pytest.mark.parametrize(
    "name",
    [
        "http://github.com/a/b",
        "https://github.com/a/b?code=test",
        "https://github.com/a/b#x",
        "https://example.org/a/b",
        "https://github.com@other.example/a/b",
        "https://github.com/org/repo/tree/main",
        "https://github.com.evil.example/a/b",
        "/tmp/archive.zip",
        "a/..",
        "a/.",
        "a/name/../b",
        "a/%2e%2e",
        "https://token@github.com/a/b",
        "-h/a",
        "file:///a/b",
        "org/name:port",
    ],
)
def test_disallow_unsafe_remote(name):
    with pytest.raises(Problem):
        arguments(name)


@pytest.mark.parametrize("ref", ["..", "x/../y", "x%23", "a?key", "/other", "v1//x"])
def test_reject_bad_ref(ref):
    with pytest.raises(Problem):
        github_url("demo/app", ref)


@pytest.mark.parametrize("name", ["../x.py", "abc/../../x.py", "x\\y.py", "/root.py"])
def test_no_unsafe_archive_path(name):
    # Windows normalizes separators on ZIP creation. Put the original bytes in
    # both ZIP filename fields to exercise reading an externally produced file.
    data = archive({name: CODE})
    data = data.replace(name.replace(chr(92), "/").encode(), name.encode())
    assert name.encode() in data
    with pytest.raises(Problem):
        Snapshot(data)


def test_archive_collisions():
    with pytest.raises(Problem):
        Snapshot(archive({"a.py": "", "A.py": ""}))


def test_link_members_not_read(tmp_path):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        item = zipfile.ZipInfo("stub/link.py")
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(item, "../../outside.py")
        z.writestr("stub/entry.py", CODE)
    snap = Snapshot(data.getvalue())
    assert snap.entries == ["entry.py"] and snap.skipped == 1
    assert not list(tmp_path.iterdir())


def test_projects_with_separate_inputs(process):
    r, folder, code = process(
        {
            "a/main.py": SHOP,
            "b/report.py": WAREHOUSE,
            "c/demo.ipynb": NB,
            "tests/helper.py": 'source = "pd.read_csv(x)"',
            "setup.py": "raise AssertionError",
        }
    )
    assert code == 0 and r["counts"] == {"replayed": 3}
    assert r["missing"] == r["generated"] == 5
    by_entry = {i["entry"]: i for i in r["entries"]}
    assert by_entry["a/main.py"]["merge_rows"] == [22]
    assert by_entry["a/main.py"]["checks"][0]["rows"] == 3
    assert by_entry["c/demo.ipynb"]["checks"][0]["rows"] == 3
    assert by_entry["c/demo.ipynb"]["skipped_imports"] == []
    assert any("唯一同名列" in issue["message"] for issue in by_entry["c/demo.ipynb"]["issues"])
    assert (folder / by_entry["b/report.py"]["dir"] / "outputs/dispatch.csv").is_file()
    assert "回放通过 3 个" in result_text(r)


def test_boundary_between_frozen_and_repo_modes(infer, process):
    # Review is still required in the original local CLI.
    code = 'a=pd.read_csv("a.csv",usecols=["id"])\nb=pd.read_csv("b.csv", usecols=["id"])\nx=a.merge(b)'
    assert infer(code).blocked
    assert process({"demo.py": "import pandas as pd\n" + code})[2] == 0


def test_mixed_inputs_only_simulated_side_saved(process):
    r, folder, code = process(
        {
            "app/main.py": SHOP,
            "app/users.csv": "user_id,city\n9273291,InternalCity\n9273292,OtherCity\n",
        }
    )
    assert code == 0
    row = r["entries"][0]
    assert row["generated"] == ["orders.csv"] and row["existing"] == ["users.csv"]
    assert row["aligned"] and row["merge_rows"] == [22]
    assert row["inputs"]["users.csv"]["path"] == "app/users.csv"
    assert not (folder / row["dir"] / "samples/users.csv").exists()
    for path in folder.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert b"InternalCity" not in data
            assert b"9273291" not in data


def test_present_read_only(process):
    r, folder, code = process(
        {"app.py": CODE + 'df.to_csv("out.csv",index=False)', "a.csv": "id,value\n8,38\n"}
    )
    row = r["entries"][0]
    assert code == 0 and row["checks"][0]["rows"] == 1 and r["generated"] == 0
    assert not list(folder.rglob("*.csv"))


def test_existing_table_with_no_inferred_fields(process):
    r, _, code = process(
        {
            "main.py": 'import pandas as pd\nd=pd.read_csv("table.csv")\nprint(d.head(1))',
            "table.csv": "tag,cost\none,1\ntwo,2\n",
        }
    )
    assert code == 0 and r["entries"][0]["checks"][0]["rows"] == 1
    assert r["entries"][0]["checks"][0]["width"] == 2


def test_force_synthetic(process):
    r, _, code = process({"a.py": CODE, "a.csv": "id,value\n8,38\n"}, synthetic=True)
    assert code == 0 and r["missing"] == 0 and r["generated"] == 1
    assert r["entries"][0]["checks"][0]["rows"] == 30


@pytest.mark.parametrize(
    "content,state",
    [
        ("", "empty"),
        ("id,value\n", "empty"),
        ("version https://git-lfs.github.com/spec/v1\n", "lfs"),
        ("id,value\n1\n", "unusable"),
        ("x" * 2_100_000, "large"),
    ],
)
def test_unavailable_real_table(process, content, state):
    r, _, code = process({"a.py": CODE, "a.csv": content})
    assert code == 0 and r["generated"] == 1
    assert r["entries"][0]["inputs"]["a.csv"]["state"] == state


def test_ambiguous_file_paths(process):
    r, _, code = process({"app/main.py": CODE, "a.csv": "id,value\n4,5", "app/a.csv": "id,value\n1,3"})
    assert code == 2 and r["entries"][0]["inputs"]["a.csv"]["state"] == "ambiguous"


@pytest.mark.parametrize(
    "extra",
    [
        'open("flag", "w")',
        'from pathlib import Path\nPath("flag").write_text("bad")',
        'import os\nos.system("exit")',
        'df.to_json("flag")',
        'df.to_pickle("flag")',
        'df.agg("to_pickle","flag")',
        'df.to_csv("../flag.csv")',
        "df.__class__",
        'pd.read_csv("https://example.com/data.csv")',
        'df.to_csv("a.csv")',
        'exec("open(\\"flag\\",\\"w\\")")',
        'df.to_csv("flag.csv",compression="gzip")',
    ],
)
def test_no_repository_execution(process, tmp_path, monkeypatch, extra):
    monkeypatch.chdir(tmp_path)
    r, folder, code = process({"main.py": CODE + extra})
    assert code != 0 and r["status"] != "replayed"
    assert not list(tmp_path.rglob("flag")) and not list(folder.rglob("flag.csv"))


def test_partial_trace_no_false_pass(process):
    r, _, code = process(
        {"main.py": CODE + "print(df.head())\nimport unknown_library\nunknown_library.train(df)"}
    )
    row = r["entries"][0]
    assert code == 1 and row["status"] == "partial" and row["reads"] == ["a.csv"]
    assert row["trace"][-1]["rows"] == 5 and row["at"] == "main.py:5"


def test_replay_empty_output(process):
    r, _, code = process({"main.py": CODE + "result=df.head(0)"})
    assert code == 1 and r["status"] == "failed"
    assert r["entries"][0]["checks"][0]["rows"] == 0


def test_fallback_entry_and_limits(process):
    files = {"a.py": CODE, "main.py": CODE, "tests/reader.py": CODE, ".hidden/test.py": CODE}
    r, _, code = process(files, limit=1)
    assert code == 1 and r["inventory"]["deferred"] == 2 and r["entries"][0]["entry"] == "main.py"
    r, _, code = process(files, entry="a.py")
    assert code == 0 and r["entries"][0]["entry"] == "a.py"


def test_data_reader_not_found(process):
    r, _, code = process(
        {
            "a.py": 'import pandas as pd\nx=pd.read_excel("demo.xlsx")',
            "b.py": 's="pd.read_csv()"',
            "c.ipynb": '{"cells":[{"cell_type":"markdown","source":"read_csv"}]}',
        }
    )
    assert r["inventory"]["other_readers"] == {"a.py": ["read_excel"]}
    assert code == 2 and r["status"] == "no_entry"


def test_broken_entry_does_not_hide_good_results(process):
    r, _, code = process(
        {
            "demo.ipynb": "not JSON",
            "main.py": SHOP,
            "other.py": "import pandas as pd\nd=pd.read_csv(unknown)",
        }
    )
    assert code == 1 and r["counts"]["replayed"] == 1 and r["inventory"]["unreadable"] == ["demo.ipynb"]


def test_report_escaping(process):
    r, _, code = process(
        {"main.py": 'import pandas as pd\nd=pd.read_csv("d.csv",usecols=["<script>alert(1)</script>"])'}
    )
    assert code == 0
    text = html_report(r)
    assert "<script>" not in text and "&lt;script&gt;" in text


@pytest.mark.parametrize("mode", ["scan", "generate"])
def test_static_stages_no_pandas_work(process, mode):
    r, folder, code = process({"main.py": SHOP}, mode=mode)
    assert code == 0
    assert "trace" not in r["entries"][0]
    assert bool(list(folder.rglob("*.csv"))) == (mode == "generate")


def test_local_zip_cli_and_original_files(tmp_path, cli):
    path = tmp_path / "sample.zip"
    data = archive({"main.py": SHOP})
    path.write_bytes(data)
    r = cli("repo", "--archive", "sample.zip")
    assert path.read_bytes() == data and r["commit"] == SHA
    assert not (tmp_path / "users.csv").exists()
    assert r["entries"][0]["merge_rows"] == [22]
    assert (tmp_path / r["run"] / "report.html").is_file()


def test_public_url_shorthand(cli, monkeypatch):
    def fake(url):
        assert url == "https://codeload.github.com/org/repo/zip/HEAD"
        return archive({"main.py": SHOP})

    monkeypatch.setattr("framesprout.repository.download", fake)
    r = cli("https://github.com/org/repo")
    assert r["status"] == "replayed" and r["repo"] == "org/repo"


@pytest.mark.parametrize(
    "flags", [[], ["--entry", "main.py"], ["--ref", "main", "--entry", "main.py"], ["--ref", SHA]]
)
def test_trust_requires_reviewed_entry_and_commit(flags, cli, monkeypatch):
    monkeypatch.setattr("framesprout.repository.download", lambda url: pytest.fail("must not download"))
    r = cli("repo", "org/app", "--trusted", *flags, code=2)
    assert "--ref" in r["error"]


def test_trust_wrong_commit(cli, monkeypatch):
    monkeypatch.setattr("framesprout.repository.download", lambda url: archive({"main.py": SHOP}))
    r = cli("repo", "org/app", "--ref", "b" * 40, "--entry", "main.py", "--trusted", code=2)
    assert "快照" in r["error"]


@pytest.mark.parametrize(
    "path,content,rows", [("main.py", SHOP, 3), ("report.py", WAREHOUSE, 2), ("demo.ipynb", NB, 3)]
)
def test_reviewed_original_matches_replay(cli, monkeypatch, path, content, rows):
    data = archive({path: content})
    monkeypatch.setattr("framesprout.repository.download", lambda url: data)
    r = cli("repo", "org/app", "--ref", SHA, "--entry", path, "--trusted")
    assert r["status"] == "passed"
    entry = r["entries"][0]
    assert entry["execution"]["passed"] and entry["checks"][0]["rows"] == rows
    assert (Path(r["run"]) / entry["dir"] / "project" / path).is_file()


def test_json_options_checked_before_download(cli, monkeypatch, tmp_path):
    monkeypatch.setattr("framesprout.repository.download", lambda url: pytest.fail("must not download"))
    (tmp_path / "hint.json").write_text(json.dumps({"unexpected": []}))
    cli("repo", "org/app", "--entry", "a.py", "--hints", "hint.json", code=2)
    cli("repo", "org/app", "--rows", "1001", code=2)
    cli("repo", "org/app", "--limit", "0", code=2)
    cli("repo", "org/app", "--archive", "file.zip", code=2)


def test_preview_is_measured_not_invented(process):
    result, _, code = process({"main.py": SHOP})
    assert code == 0
    preview = result["entries"][0]["preview"]
    assert preview["columns"] == ["city", "amount"]
    totals = {city: round(float(amount), 2) for city, amount in preview["rows"]}
    assert totals == {"Northport": 1325.52, "Hillford": 1165.72, "Lakeview": 1332.79}


def test_no_data_preview_for_mixed_inputs(process):
    result, _, code = process({"main.py": SHOP, "users.csv": "user_id,city\n23,DoNotRecord\n"})
    assert code == 0
    assert "preview" not in result["entries"][0]
    assert "DoNotRecord" not in json.dumps(result)


def test_no_spurious_bytesio_input(process):
    r, _, code = process(
        {"main.py": 'import io\nimport pandas as pd\nx=pd.read_csv(io.BytesIO(b"id,value"))'}
    )
    assert code == 2 and r["status"] == "no_entry"


def test_aliased_csv_reader_across_cells(process):
    nb = {
        "cells": [
            {"cell_type": "code", "source": "from pandas import read_csv as read"},
            {"cell_type": "code", "source": "d=read('t.csv',usecols=['qty'])\nd.head(2)"},
        ]
    }
    r, _, code = process({"n.ipynb": json.dumps(nb)})
    assert code == 0 and r["entries"][0]["checks"][0]["rows"] == 2


def test_fstring_and_same_file_helper(process):
    code = """from pandas import read_csv
def get_table(tag):
    df=read_csv(f"{tag}.csv")
    return df[df.qty>4]
result=get_table("items")
"""
    r, _, status = process({"hello.py": code})
    assert status == 0 and r["entries"][0]["checks"][0]["rows"] == 22


def test_disabled_redirect():
    from framesprout.snapshot import NoRedirect

    with pytest.raises(Problem):
        NoRedirect().redirect_request(None, None, None, None, None, "https://example.org")


def test_network_error_is_explained(monkeypatch, cli):
    def offline(*args, **kwargs):
        raise TimeoutError()

    monkeypatch.setattr("urllib.request.OpenerDirector.open", offline)
    r = cli("repo", "org/app", code=2)
    assert "ZIP" in r["error"] and "run" not in r


def test_local_zip_integrity_errors_are_reported(tmp_path, cli):
    (tmp_path / "broken.zip").write_bytes(b"broken")
    r = cli("repo", "--archive", "broken.zip", code=2)
    assert "BadZipFile" in r["error"] and not r["entries"]


def test_no_evaluation_from_notebook(process):
    doc = {
        "cells": [
            {"cell_type": "code", "source": CODE},
            {"cell_type": "code", "source": "!echo no-shell"},
        ]
    }
    r, _, code = process({"d.ipynb": json.dumps(doc)})
    assert code == 2 and r["status"] == "needs_input"


def test_bad_json_config_cannot_be_auto_loaded(process):
    r, _, code = process({"main.py": SHOP, "framesprout.json": "{}", "reviewed.json": "invalid"})
    assert code == 0 and r["counts"] == {"replayed": 1}


def test_different_sample_seeds_are_independent(process):
    outputs = []
    for seed in (17, 17, 19):
        r, folder, code = process({"main.py": SHOP}, seed=seed)
        assert code == 0
        outputs.append((folder / r["entries"][0]["dir"] / "samples/orders.csv").read_bytes())
    assert outputs[0] == outputs[1] and outputs[0] != outputs[2]
