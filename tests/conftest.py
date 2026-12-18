import json
from pathlib import Path
from textwrap import dedent

import pytest

from framesprout.analyze import analyze
from framesprout.cli import main
from framesprout.config import validate_hints

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def infer(tmp_path):
    def walk(source, hints=None):
        target = tmp_path / "case.py"
        target.write_text("import pandas as pd\n" + dedent(source), encoding="utf-8")
        return analyze(target, target.name, validate_hints(hints or {}))

    return walk


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)

    def call(*args, code=0):
        actual = main([*args, "--json"])
        raw = capsys.readouterr().out
        assert actual == code, raw
        report = json.loads(raw)
        if "run" in report:
            saved = json.loads((tmp_path / report["run"] / "report.json").read_text("utf-8"))
            assert saved == report
        return report

    return call
