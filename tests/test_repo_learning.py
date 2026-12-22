"""The runner uses bounded library calls, never callbacks sourced from the repository."""

import csv
import json

import pytest
from test_repository import process as process

from framesprout.forms import delimiters
from framesprout.repo_report import html_report

FEATURES = """import pandas as pd
import numpy as np
d=pd.read_csv('data.csv',usecols=['Age','Sex','Fare','Survived'])
d['Age']=d.groupby('Sex')['Age'].transform(lambda group: group.fillna(group.mean()))
d['Age']=d['Age'].astype(np.int16)
t=pd.get_dummies(d, columns=['Sex'],drop_first=True)
encoded=[col for col in t.columns if col.startswith(('Sex_', 'Age_'))]
X=t[['Age','Fare']+encoded]
y=d.Survived
"""
MODEL = """from sklearn.ensemble import RandomForestClassifier
classifier=RandomForestClassifier(n_estimators=9, min_samples_split=4, max_depth=5, random_state=17, n_jobs=-1)
classifier.fit(X,y)
predictions=classifier.predict(X)
results=pd.DataFrame({'age':d['Age'],'pred':predictions})
results.to_csv("predictions.csv",index=False)
"""
SPLIT = """from sklearn.model_selection import train_test_split
x1,x2,y1,y2=train_test_split(X,y,stratify=y,test_size=0.2,random_state=19)
print(x2)
"""


def test_column_grammar_and_group_fill(process):
    r, p, code = process({"analyse.py": FEATURES + "print(X)"})
    assert code == 0, r
    assert r["entries"][0]["checks"][0]["width"] == 3
    # Verify a nontrivial fill on existing data using only the pass/fail assertion.
    src = FEATURES + "print(d[d.Age>25])"
    r, _, code = process(
        {"main.py": src, "data.csv": "Age,Sex,Fare,Survived\n30,male,10,1\n,male,10,0\n17,female,5,0\n"}
    )
    assert code == 0 and r["entries"][0]["checks"][0]["rows"] == 2, r


def exported_rows(path):
    with path.open("r", encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def test_local_forest_matches_library_predictions(process):
    pytest.importorskip("sklearn")
    import pandas as pd
    from sklearn.ensemble import RandomForestClassifier

    r, p, code = process({"demo.py": FEATURES + MODEL})
    assert code == 0, r
    row = r["entries"][0]
    data = pd.DataFrame(exported_rows(p / "case-01/samples/data.csv")).astype(
        {"Age": "int16", "Fare": "float64", "Survived": "int64"}
    )
    X = pd.get_dummies(data[["Age", "Fare", "Sex"]], columns=["Sex"], drop_first=True)
    model = RandomForestClassifier(
        n_estimators=9, min_samples_split=4, max_depth=5, random_state=17, n_jobs=1
    )
    expected = model.fit(X, data.Survived).predict(X)
    result = exported_rows(p / "case-01/outputs/predictions.csv")
    assert len(expected) == 30 and [int(r["pred"]) for r in result] == expected.tolist()
    exported = exported_rows(p / "case-01/model" / row["predictions"][0])
    assert [int(r["synthetic_prediction"]) for r in exported] == expected.tolist()
    assert [int(r["sample_row"]) for r in exported] == list(range(1, 31))
    assert (
        row["learning"][0]["trees"] == 9
        and row["learning"][0]["jobs"] == 1
        and row["learning"][1]["rows"] == 30
    )
    assert "不代表真实预测能力" in html_report(r)


def test_stratified_split(process):
    pytest.importorskip("sklearn")
    r, _, code = process({"example.py": FEATURES + SPLIT})
    assert code == 0, r
    row = r["entries"][0]
    assert row["checks"][0]["rows"] == 6
    assert row["learning"] == [{"op": "train_test_split", "train": 24, "test": 6, "seed": 19}]


@pytest.mark.parametrize("source", [MODEL, SPLIT])
def test_existing_table_never_used_for_ml(process, source):
    r, p, code = process(
        {
            "analyse.py": FEATURES + source,
            "data.csv": "Age,Sex,Fare,Survived\n30,male,9321,1\n31,female,9223,0\n",
        }
    )
    row = r["entries"][0]
    assert code and row["learning"] == [] and "全模拟" in row["error"], row
    assert not row.get("partial_preview") and "9321" not in json.dumps(r)
    assert not list(p.rglob("*.csv"))


@pytest.mark.parametrize(
    "changes",
    [
        ("n_estimators=9", "n_estimators=123456"),
        ("max_depth=5", "max_depth=1000"),
        ("random_state=17", "random_state=None"),
        ("n_jobs=-1", "n_jobs=5"),
        ("min_samples_split=4", "class_weight='balanced'"),
        ("classifier.fit(X,y)", "classifier.fit(X,y)\nclassifier.fit(X,y)"),
        ("classifier.predict(X)", "classifier.predict(X[['Age']])"),
        ("classifier.predict(X)", "classifier.apply(X)"),
    ],
)
def test_classifier_is_closed(process, changes):
    r, p, code = process({"f.py": FEATURES + MODEL.replace(*changes)})
    row = r["entries"][0]
    assert code and row["status"] == "partial" and "partial_preview" in row
    assert not list(p.rglob("predictions.csv"))


def test_text_extractor(process):
    code = r"""import pandas as pd
import re
def get_tag(s):
    match=re.search(r":\s*([^;]+);",s)
    return match.group(1) if match else "None"
d=pd.read_csv('data.csv')
d['tag']=d['text'].apply(get_tag)
print(d[['tag']])
"""
    hints = {
        "columns": {
            "data.csv": {
                "text": {"type": "string", "values": ["prefix: blue; end", "plain", "title:green;"]}
            }
        }
    }
    r, _, code = process({"example.py": code}, hints=hints)
    assert code == 0, r
    assert [x[0] for x in r["entries"][0]["preview"]["rows"]][:3] == ["blue", "None", "green"]


@pytest.mark.parametrize(
    "pattern", [r"(a+)+$", r"\w+", r"A.*B", r":\s*([^;]+).", r":\s*([^;]+);.*", r":\s*([a]+);"]
)
def test_no_general_regex_passed_to_an_engine(pattern):
    assert delimiters(pattern) is None


@pytest.mark.parametrize(
    "expression",
    [
        'd.groupby("Sex")["Age"].transform(lambda z: z.fillna(z.to_csv("sentinel.csv")))',
        'd.groupby("Sex")["Age"].transform(lambda z: z.fillna(z.median(3)))',
        'd["Age"].apply(lambda x: x + 4)',
        '[i for i in d.columns if i.startswith("A") or True]',
        "[i for i in d.columns if i.startswith(str(1))]",
        "d.Age.astype(np.void)",
        'pd.get_dummies(d,columns=["Age"],prefix_sep=" ")',
        'pd.DataFrame({"x":d.values})',
        'np.save("sentinel",d)',
        're.search("a","b")',
    ],
)
def test_unrecognized_forms_stop_before_side_effect(process, expression):
    r, p, code = process({"a.py": FEATURES + expression})
    assert code and r["status"] != "replayed"
    assert not list(p.rglob("sentinel*"))


def test_never_invoke_custom_column_function(process):
    code = """import pandas as pd
import re
def label(s):
    match=re.search(r":([^;]+);",s)
    print('not run')
    return match.group(1) if match else "None"
d=pd.read_csv("data.csv",usecols=["text"])
d["result"]=d["text"].apply(label)
"""
    r, p, code = process({"a.py": code})
    assert code == 1 and "自定义" in r["entries"][0]["error"]
