"""Regressions for snapshot-only resolution and the finite pandas replay language."""

import json

import pytest
from test_repository import process as process

READ = 'import pandas as pd\ndf=pd.read_csv("data.csv",usecols=["value"])\n'


def notebook(*parts):
    return json.dumps({"cells": [{"cell_type": "code", "source": src} for src in parts]})


@pytest.mark.parametrize(
    "path",
    [
        '"../data/a.csv"',
        r'r"..\data\a.csv"',
        'os.path.join("..","data","a.csv")',
        'Path("../data") / "a.csv"',
        'Path(__file__).resolve().parent.parent / "data" / "a.csv"',
    ],
)
def test_snapshot_parent(process, path):
    source = f"""import os
from pathlib import Path
import pandas as pd
df = pd.read_csv({path}, usecols=['qty'])
df.to_csv('../out/qty.csv', index=False)
"""
    r, folder, code = process({"src/clean.py": source, "data/a.csv": "qty\n8\n7\n"})
    assert code == 0, r
    row = r["entries"][0]
    assert row["inputs"]["data/a.csv"]["path"] == "data/a.csv"
    assert row["checks"][0]["rows"] == 2
    assert not list(folder.rglob("*.csv"))


def test_parent_missing_table_and_output(process):
    source = (
        READ.replace("data.csv", "../data/sales.csv") + 'df.to_csv("../other/summary.csv",index=False)'
    )
    r, folder, code = process({"app/reader.py": source})
    assert code == 0
    sub = folder / "case-01"
    assert (sub / "samples/data/sales.csv").is_file()
    assert (sub / "outputs/other/summary.csv").is_file()
    assert not (folder / "other").exists()


@pytest.mark.parametrize(
    "raw",
    [
        "../../escape.csv",
        "../data/../../escape.csv",
        "../.git/x.csv",
        r"C:\folder\data.csv",
        "//host/share.csv",
        "/etc/example.csv",
        "../NUL.csv",
        "https://example.com/a.csv",
    ],
)
def test_reject_escape_in_repo(process, raw):
    r, folder, code = process({"sub/main.py": READ.replace('"data.csv"', repr(raw))})
    assert code and not r["generated"]
    assert not list(folder.rglob("*.csv"))


def test_original_untrusted_parent_rule_still_applies(infer):
    assert infer('df=pd.read_csv("../data.csv",usecols=["qty"])').blocked


def test_snapshot_conditional_fallback_and_assert(process):
    source = """import os
import pandas as pd
if os.path.exists('/kaggle/input/data'):
    path='/kaggle/input/data/source.csv'
else:
    path='inputs.csv'
assert os.path.exists(path)
df=pd.read_csv(path,usecols=['qty'])
print(df.head(3))"""
    r, _, code = process({"notebooks/demo.ipynb": notebook(source)})
    assert code == 0 and r["entries"][0]["generated"] == ["inputs.csv"]
    assert r["entries"][0]["checks"][0]["rows"] == 3


@pytest.mark.parametrize("existing", [True, False])
def test_snapshot_path_exists_only_in_archive(process, existing):
    source = """import pandas as pd
from pathlib import Path
base=Path('../raw')
if (base/'train.csv').exists():
    table=base/'train.csv'
else:
    table=base/'fallback.csv'
df=pd.read_csv(table,usecols=['amount'])
"""
    f = {"a/main.py": source}
    if existing:
        f["raw/train.csv"] = "amount\n15\n"
    r, _, code = process(f)
    assert code == 0, r
    assert r["entries"][0]["reads"] == (["raw/train.csv"] if existing else ["raw/fallback.csv"])


def test_virtual_notebook_upload_path(process):
    r, folder, code = process({"demo.ipynb": notebook(READ.replace("data.csv", "/train.csv"))})
    assert code == 0 and r["entries"][0]["generated"] == ["train.csv"]
    assert any("虚拟" in item["message"] for item in r["entries"][0]["issues"])
    assert (folder / "case-01/samples/train.csv").is_file()
    assert process({"app.py": READ.replace("data.csv", "/train.csv")})[2] == 2


def samples(folder, name="data.csv"):
    import csv

    with (folder / "case-01" / "samples" / name).open(encoding="utf8", newline="") as f:
        return list(csv.DictReader(f))


def test_domains_and_trace(process):
    script = """import pandas as pd
d=pd.read_csv("data.csv",usecols=["PassengerId","Age","Survived","Name","Ticket","Cabin","Sex","Embarked","Fare","Pclass","Order Date","Quantity"])
print(d.groupby("Sex")["Survived"].mean())
age=d["Age"].mean()
"""
    r, p, code = process({"main.py": script})
    assert code == 0, r
    rows = samples(p)
    assert len(rows) == len({t["PassengerId"] for t in rows}) == 30
    assert all(0 < int(t["Age"]) <= 90 and float(t["Fare"]) >= 0 and "," in t["Name"] for t in rows)
    assert {t["Sex"] for t in rows} == {"male", "female"}
    assert {t["Survived"] for t in rows} == {"0", "1"}
    assert len({(row["Sex"], row["Survived"]) for row in rows}) == 4
    assert {t["Pclass"] for t in rows} == {"1", "2", "3"}
    assert {t["Embarked"] for t in rows} == {"C", "Q", "S"}
    assert {" " in t["Ticket"] for t in rows} == {True, False}
    assert "二元" in r["entries"][0]["inputs"]["data.csv"]["domains"]["Survived"]
    assert rows[0]["Order Date"].startswith("2025-")


def test_explicit_author_values_precede_domain(process):
    hints = {
        "columns": {
            "data.csv": {
                "Age": {"type": "integer", "values": [111]},
                "Survived": {"type": "string", "values": ["Yes", "No"]},
            }
        }
    }
    r, p, code = process({"a.py": READ.replace('["value"]', '["Age","Survived"]')}, hints=hints)
    assert code == 0
    assert {x["Age"] for x in samples(p)} == {"111"}
    assert {x["Survived"] for x in samples(p)} == {"Yes", "No"}


def test_age_filter_and_no_out_of_range_witness(process):
    source = READ.replace("value", "age") + "print(df[df.age>67])"
    r, p, code = process({"a.py": source})
    assert code == 0 and r["entries"][0]["checks"][0]["rows"] == 22
    assert all(0 <= float(x["age"]) <= 120 for x in samples(p))
    r, p, code = process({"a.py": source.replace("67", "200")})
    assert code and not r["generated"]


def test_chinese_and_rating_context(process):
    source = READ.replace('["value"]', '["年龄","性别","movieId","rating","时间","hour","year"]')
    r, p, code = process({"a.py": source})
    assert code == 0
    assert all(
        0 < int(x["年龄"]) <= 90 and 0.5 <= float(x["rating"]) <= 5 and 0 <= int(x["hour"]) <= 23
        for x in samples(p)
    )
    _, p, code = process({"a.py": READ.replace("value", "rating")})
    assert code == 0 and samples(p)[0]["rating"].startswith("sample_")


def test_split_and_swap_with_loc_and_numpy(process):
    code = """import pandas as pd
d=pd.read_csv("data.csv")
d[["prefix","num"]]=d["Ticket"].str.split(" ",n=1,expand=True)
d.loc[d["num"].isna(),["prefix","num"]]=d.loc[d["num"].isna(),["num","prefix"]].to_numpy()
d[["last","first"]]=d["Name"].str.split(",",n=1,expand=True)
d[["title","person"]]=d["first"].str.split(".",n=1,expand=True)
d["deck"]=d["Cabin"].str[0]
d["class"]=d["deck"].map({"A":5,"B":3}).fillna(0).astype(int)
d["sexCode"]=(d["Sex"]=="male").astype(int)
d["Age"]=d["Age"].fillna(d["Age"].mean().round())
print(d[["num","title","class","sexCode"]].head(4))
"""
    r, _, code = process({"a.py": code})
    assert code == 0, r["entries"][0]
    out = r["entries"][0]["preview"]["rows"]
    assert [x[0] for x in out] == ["10001", "10002", "10003", "10004"]
    assert [x[1] for x in out] == [" Mr", " Miss", " Mrs", " Master"]
    assert [x[2] for x in out] == ["5", "3", "0", "0"]
    assert [x[3] for x in out] == ["1", "0", "1", "0"]


def test_generic_literal_split(process):
    r, p, code = process(
        {
            "a.py": """import pandas as pd
df=pd.read_csv("data.csv")
df[['region','code','id']]=df['codepath'].str.split("/",n=2,expand=True)
print(df[['region','id']].head(1))
"""
        }
    )
    assert code == 0, r
    assert samples(p)[0]["codepath"].count("/") == 2


def test_row_slice_and_column_by_position(process):
    code = (
        READ
        + """tail=df.iloc[-7:]
window=tail.iloc[1:5,[0]]
window.iloc[0,0]=19
print(window)
"""
    )
    r, p, status = process({"analysis.py": code})
    assert status == 0, r
    assert r["entries"][0]["checks"][0]["rows"] == 4
    assert float(r["entries"][0]["preview"]["rows"][0][-1]) == 19


def test_quantile_clip(process):
    code = """import pandas as pd
df=pd.read_csv("data.csv")
df.info()
df["body"]=df["body"].fillna(df["body"].mode()[0])
def cap(t, key):
    low=t[key].quantile(0.25)
    high=t[key].quantile(0.75)
    print(f"{key}: {low} {high}")
    t[key]=t[key].clip(low,high)
    return t
df=cap(df,"amount")
print(df)
"""
    from statistics import quantiles

    r, p, status = process({"clean.py": code})
    assert status == 0, r["entries"][0]
    values = [float(row["amount"]) for row in samples(p)]
    low, _, high = quantiles(values, n=4, method="inclusive")
    expected = [max(low, min(v, high)) for v in values[:5]]
    preview = r["entries"][0]["preview"]
    assert [float(v[preview["columns"].index("amount")]) for v in preview["rows"]] == pytest.approx(
        expected
    )


@pytest.mark.parametrize(
    "op",
    [
        "df['value'].str.contains('test', regex=True)",
        "df['value'].str.split('a+', regex=True)",
        "df['value'].map(lambda x: x + 1)",
        "df['value'].apply(abs)",
        "df.iloc[lambda z: 0]",
        "df.to_numpy().dump('out')",
        "df.replace('a','b',regex=True)",
        "df.info(buf='x')",
        "df.to_csv('/out.csv')",
        "df.agg('to_html')",
    ],
)
def test_replay_extensions_remain_closed(process, op):
    r, p, code = process({"test.py": READ + op})
    assert code and r["status"] != "replayed"
    assert not list(p.rglob("out")) and not list(p.rglob("out.csv"))


PLOTS = """import pandas as pd
import matplotlib.pyplot as plt
import seaborn as sns
d=pd.read_csv('data.csv',usecols=['condition','price','mileage'])
plt.scatter(d.mileage,d.price,alpha=0.3)
plt.title('</title><script>alert(1)</script>')
plt.xlabel('Mileage')
plt.ylabel('Amount')
plt.show()
sns.boxplot(x=d.condition, y=d.price)
plt.xticks(rotation=90)
plt.show()
d.condition.value_counts().plot(kind='bar')
plt.show()
print(d.head(2))
"""


def test_charts_and_post_plot_data(process):
    from framesprout.repo_report import html_report

    r, p, code = process({"explore.ipynb": notebook(PLOTS)})
    assert code == 0, r
    entry = r["entries"][0]
    scatter, box, bar = entry["charts"]
    assert [c["kind"] for c in entry["charts"]] == ["scatter", "box", "bar"]
    assert len(scatter["data"]) == 30 and scatter["alpha"] == 0.3
    assert len(box["data"]) == 5 and sum(row[1] for row in bar["data"]) == 30
    assert entry["checks"][0]["rows"] == 2
    html = html_report(r)
    assert html.count("<svg ") == 3 and "<script>" not in html and "&lt;script&gt;" in html


def test_distribution_discovers_examples_without_test_fixtures():
    from conftest import ROOT
    from test_repository import archive

    from framesprout.snapshot import Snapshot

    files = {
        p.relative_to(ROOT).as_posix(): p.read_bytes()
        for folder in ("src", "tests", "desktop", "examples")
        for p in (ROOT / folder).rglob("*")
        if p.suffix in (".py", ".ipynb")
        and not any(k.startswith(".") for k in p.relative_to(ROOT).parts)
    }
    info, entries = Snapshot(archive(files)).discover(None, 8)
    assert info["candidates"] == 3
    assert {name for name, _ in entries} == {
        "examples/shop/main.py",
        "examples/warehouse/report.py",
        "examples/workshops/attendance.ipynb",
    }


def test_never_export_existing_chart_data(process):
    r, p, code = process(
        {"explore.py": PLOTS, "data.csv": "condition,price,mileage\n3,8675309,123\n3,222,300\n"}
    )
    assert code == 0
    assert "charts" not in r["entries"][0] and "8675309" not in json.dumps(r)


@pytest.mark.parametrize(
    "op",
    [
        "plt.savefig('data.svg')",
        "plt.scatter(df.value,df.value,url='https://example.org')",
        "plt.style.use('theme')",
        "plt.plot(df)",
    ],
)
def test_plot_actions_fail_closed(process, op):
    r, p, code = process({"app.py": READ + "import matplotlib.pyplot as plt\n" + op})
    assert code and r["status"] != "replayed" and not list(p.rglob("*.svg"))


def test_latin1_alias(process):
    script = READ.replace("usecols=", "encoding='latin1',usecols=")
    r, p, code = process({"main.py": script, "data.csv": b"value\ncaf\xe9\n"})
    assert code == 0 and not r["generated"]


BARE = 'import pandas as pd\ndf=pd.read_csv("data.csv")\nprint(df.describe())\n'


def test_share_only_static_schema_across_same_folder(process):
    files = {
        "src/first.py": BARE,
        "src/group.py": READ.replace('["value"]', '["value","category"]')
        + 'print(df.groupby("category").value.sum())',
    }
    files["src/group.py"] = files["src/group.py"].replace(".value.sum()", '["value"].sum()')
    r, p, code = process(files)
    assert code == 0, r
    first = next(e for e in r["entries"] if e["entry"] == "src/first.py")
    assert first["inputs"]["data.csv"]["columns"] == {"value": "number", "category": "string"}
    assert any("同目录" in issue["message"] for issue in first["issues"])
    assert first["evidence"]["data.csv"]["value"][0]["at"] == "src/group.py"


def test_incompatible_sibling_is_not_a_hint(process):
    for others in (
        {"other/a.py": READ},
        {"src/a.py": READ.replace("usecols=", "sep=';',usecols=")},
        {"src/a.py": READ + "x=df.value.mean()", "src/b.py": READ + "x=df.value.str.upper()"},
        {"src/a.py": READ.replace("data.csv", "other.csv")},
    ):
        r, _, code = process({"src/first.py": BARE, **others})
        target = next(e for e in r["entries"] if e["entry"] == "src/first.py")
        assert code and not target["generated"] and target["status"] == "needs_input"


def test_file_relative_parent_does_not_double_prefix(process):
    src = """import os
import pandas as pd
from pathlib import Path
p=os.path.join(os.path.dirname(os.path.abspath(__file__)), '..','data','t.csv')
def load_data(path=p):
    return pd.read_csv(path,usecols=['value'])
df=load_data()
d2=pd.read_csv(Path(__file__).parent/'..'/'data'/'t.csv',usecols=['value'])
print(df.head())
"""
    r, _, code = process(
        {
            "project/src/sales.py": src,
            "project/data/t.csv": "value\n4\n",
            "project/src/project/data/t.csv": "value\n66\n25\n",
        }
    )
    assert code == 0, r
    row = r["entries"][0]
    assert row["reads"] == ["project/data/t.csv"] and row["checks"][0]["rows"] == 1


def test_repeated_guard_cannot_change_choice(process):
    src = """import os
import pandas as pd
def load(p):
    if os.path.exists(p):
        df=pd.read_csv(p,usecols=['value'])
    else:
        df=pd.read_csv('fallback.csv',usecols=['value'])
    return df
x=load('yes.csv')
y=load('no.csv')
"""
    r, _, code = process({"t.py": src, "yes.csv": "value\n42\n"})
    assert code and r["status"] == "needs_input"


def test_literal_loop_and_string_concatenation(process):
    src = """import pandas as pd
df=pd.read_csv('data.csv')
names=['title','description','genre']
for col in names:
    df[col]=df[col].str.strip().str.lower()
df['text']=df['title']+' '+df['description']+' '+df['genre']
print(df[['text']].head())
"""
    r, p, code = process({"f.py": src})
    assert code == 0, r
    assert r["entries"][0]["preview"]["rows"][0][0].count("example") == 3


def test_monthly_and_setup_disclosures(process):
    src = """import pandas as pd
from pathlib import Path
import warnings
import os
import matplotlib.pyplot as plt
import seaborn as sns
from external import model
warnings.filterwarnings("ignore")
pd.set_option("display.max_columns",30)
sns.set_style("whitegrid")
plt.rcParams["figure.dpi"]=90
Path("not_created").mkdir(exist_ok=True)
os.makedirs("../not_created",exist_ok=True)
df=pd.read_csv("../sales.csv",encoding='latin1')
df['Order Date']=pd.to_datetime(df['Order Date'])
daily=df.groupby("Order Date")["Sales"].sum().asfreq("D").fillna(0)
monthly=daily.resample('MS').sum()
monthly.plot()
plt.show()
print(monthly)
x=model(monthly)
"""
    r, p, code = process({"src/time.py": src})
    row = r["entries"][0]
    assert code == 1 and row["status"] == "partial" and len(row["omitted"]) == 6, row
    assert row["charts"][0]["kind"] == "line" and "external.model" in row["error"]
    assert not list(p.rglob("not_created"))
    assert row["charts"][0]["data"][0][1] == pytest.approx(
        sum(float(v["Sales"]) for v in samples(p, "sales.csv"))
    )


def test_setup_cannot_count_as_success(process):
    src = 'import os\nos.makedirs("dummy",exist_ok=True)\n' + READ
    r, p, code = process({"m.py": src})
    assert code == 1 and r["entries"][0]["status"] == "partial"
    assert not (p / "dummy").exists()


def test_colab_upload_and_pip_are_not_run(process):
    r, p, code = process(
        {
            "f.ipynb": notebook(
                "from google.colab import files\nuploaded=files.upload()",
                READ,
                "!pip install samplelib\nimport samplelib",
            )
        }
    )
    row = r["entries"][0]
    assert code == 1 and row["status"] == "partial" and row["reads"] == ["data.csv"]
    assert "Colab" in row["omitted"][0]["op"] and "cell 3" in row["at"] and "安装" in row["error"]


def test_unknown_loops_stay_outside_subset(process):
    for tail in [
        "for i in range(2000):\n    print(i)",
        "for v in df.value:\n    print(v)",
        'for v in ["a"]:\n    for w in ["b"]:\n        print(w)',
    ]:
        r, p, code = process({"m.py": READ + tail})
        assert code and r["status"] != "replayed"
