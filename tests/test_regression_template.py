import re

import yaml
from conftest import ROOT


def test_regression_template_is_opt_in_trusted_and_read_only():
    path = ROOT / "docs" / "regression.yml"
    assert path.is_file()
    assert not (ROOT / ".github" / "workflows" / "regression.yml").exists()
    assert not (ROOT / ".github" / "workflows" / "framesprout-regression.yml").exists()

    raw = path.read_text("utf8")
    doc = yaml.load(raw, Loader=yaml.BaseLoader)
    assert set(doc["on"]) == {"push", "workflow_dispatch"}
    assert doc["on"]["push"]["branches"] == ["main"]
    assert doc["permissions"] == {"contents": "read"}

    job = doc["jobs"]["verify"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    assert 1 <= int(job["timeout-minutes"]) <= 10
    steps = job["steps"]
    actions = [step for step in steps if "uses" in step]
    assert [a["uses"].split("@")[0] for a in actions] == [
        "actions/checkout",
        "actions/setup-python",
    ]
    assert all(re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", a["uses"]) for a in actions)
    assert actions[0]["with"]["persist-credentials"] == "false"

    runs = [step["run"] for step in steps if "run" in step]
    assert runs == [
        'python -m pip install "./tools/framesprout[notebook]"',
        "framesprout verify --trusted",
    ]
    assert "secret" not in raw.casefold()
    assert "upload" not in raw.casefold()
    assert "${{" not in raw


def test_v03_template_keeps_its_frozen_check():
    path = ROOT / "docs" / "framesprout.yml"
    doc = yaml.load(path.read_text("utf8"), Loader=yaml.BaseLoader)
    assert doc["jobs"]["example"]["steps"][-1]["run"] == "framesprout check --trusted --frozen"
