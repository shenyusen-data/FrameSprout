import re

import yaml
from conftest import ROOT


def test_downstream_example_is_opt_in_and_main_only():
    path = ROOT / "docs" / "framesprout.yml"
    doc = yaml.load(path.read_text("utf8"), Loader=yaml.BaseLoader)
    assert set(doc["on"]) == {"push", "workflow_dispatch"}
    assert doc["on"]["push"]["branches"] == ["main"]
    assert doc["permissions"] == {"contents": "read"}
    job = doc["jobs"]["example"]
    assert job["if"] == "github.ref == 'refs/heads/main'"
    actions = [step for step in job["steps"] if "uses" in step]
    assert [a["uses"].split("@")[0] for a in actions] == ["actions/checkout", "actions/setup-python"]
    assert all(re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", a["uses"]) for a in actions)
    assert actions[0]["with"]["persist-credentials"] == "false"
    assert job["steps"][-1]["run"] == "framesprout check --trusted --frozen"
