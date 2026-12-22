"""Reviewable synthetic domains. No repository identity or external row values are used."""

import re

# Domains are defaults for missing CSVs, never validators for the user's own data.
LABELS = {
    "age": "年龄按 1–90 岁模拟，筛选边界限定在 0–120",
    "binary": "二元标签，仅取 0 和 1",
    "sex": "性别示例，两个分类",
    "gender": "性别示例，三个分类",
    "ticket": "混合带前缀和纯数字的票号",
    "person": "虚构姓名，包含逗号、称谓和句点",
    "code": "带大写分区字母的舱号",
    "port": "登船港口代号",
    "class": "舱位等级 1–3",
    "family": "家庭成员数 0–5",
    "year": "四位年份",
    "month": "月份 1–12",
    "day": "日期中的日 1–28",
    "hour": "小时 0–23",
    "id": "从 1 开始的编号",
    "date": "按指定格式或 ISO 日期生成",
    "odometer": "非负里程",
    "condition": "离散状况评分",
    "rating": "评分 0.5–5，步长 0.5",
    "category": "少量重复类别",
    "text": "虚构短文本",
    "number": "非负金额或度量",
    "split": "按代码中的分隔符生成可拆分文本",
}

CATEGORIES = {
    "sex": ("male", "female"),
    "gender": ("female", "male", "other"),
    "port": ("S", "Q", "C"),
    "binary": (0, 1),
    "class": (1, 2, 3),
    "family": (0, 1, 2, 3, 4, 5),
    "condition": (2, 3, 4, 5, 1),
    "rating": (3.5, 4, 4.5, 5, 2.5, 1, 2, 3, 1.5, 0.5),
}
TEXT_KEYS = {
    "title",
    "overview",
    "description",
    "text",
    "cast",
    "director",
    "writer",
    "writers",
    "producer",
    "producers",
    "genre",
    "genres",
    "keywords",
    "tagline",
}
AMOUNTS = {
    "price",
    "sellingprice",
    "saleprice",
    "fare",
    "cost",
    "totalcost",
    "mmr",
    "revenue",
    "unitprice",
    "salary",
    "sales",
    "balance",
    "income",
    "订单金额",
    "票价",
    "售价",
    "销售额",
}
ALIASES = {
    "age": "age",
    "年龄": "age",
    "ageyears": "age",
    "ageinyears": "age",
    "survived": "binary",
    "churned": "binary",
    "isfraud": "binary",
    "是否存活": "binary",
    "生存": "binary",
    "sex": "sex",
    "gender": "gender",
    "性别": "gender",
    "ticket": "ticket",
    "ticketno": "ticket",
    "ticketnumber": "ticket",
    "票号": "ticket",
    "cabin": "code",
    "舱号": "code",
    "embarked": "port",
    "pclass": "class",
    "parch": "family",
    "sibsp": "family",
    "year": "year",
    "releaseyear": "year",
    "年份": "year",
    "month": "month",
    "月份": "month",
    "day": "day",
    "hour": "hour",
    "odometer": "odometer",
    "mileage": "odometer",
    "里程": "odometer",
    "condition": "condition",
    "saledate": "date",
    "dateadded": "date",
    "orderdate": "date",
    "birthdate": "date",
    "createdat": "date",
    "date": "date",
    "日期": "date",
    "customername": "person",
    "fullname": "person",
    "passengername": "person",
    "姓名": "person",
}
INTEGER = {
    "binary",
    "family",
    "class",
    "year",
    "hour",
    "month",
    "day",
    "odometer",
    "id",
    "condition",
    "age",
}
BOUNDS = {
    "age": (0, 120),
    "year": (1000, 9999),
    "month": (1, 12),
    "day": (1, 31),
    "hour": (0, 23),
    "odometer": (0, 10**9),
    "rating": (0.5, 5),
    "binary": (0, 1),
    "class": (1, 3),
    "family": (0, 20),
}


def normalized(name):
    return re.sub(r"[\s_\-]+", "", name.casefold())


def suggest(c, siblings):
    k = normalized(c.name)
    if k in ALIASES:
        return ALIASES[k]
    if k == "name" and (
        c.separator == "," or siblings & {"age", "sex", "passengerid", "gender", "ticket"}
    ):
        return "person"
    if c.separator:
        return "split"
    if k in AMOUNTS:
        return "number"
    if k == "rating" and siblings & {"movieid", "userid", "itemid"}:
        return "rating"
    if k in {
        "make",
        "brand",
        "category",
        "type",
        "country",
        "color",
        "body",
        "transmission",
        "类别",
        "品牌",
        "status",
    }:
        return "category"
    if k in TEXT_KEYS:
        return "text"
    if c.name.lower().endswith(("_id", "编号")) or c.name.endswith(("Id", "ID")) or k == "id":
        return "id"
    if c.name.casefold().endswith(("_date", "_at", "日期")):
        return "date"
    return ""


def infer_domains(src):
    siblings = {normalized(n) for n in src.cols}
    for c in src.cols.values():
        if c.fixed:
            continue
        domain = suggest(c, siblings)
        if not domain:
            continue
        target = (
            "integer"
            if domain in INTEGER
            else "number"
            if domain in ("rating", "number")
            else "date"
            if domain == "date"
            else "string"
        )
        if c.kind and c.kind != target:
            if {c.kind, target} <= {"number", "integer"}:
                target = c.kind
            elif (
                domain == "date"
                and c.kind == "string"
                and all(not e["reason"].startswith("predicate") for e in c.evidence)
            ):
                target = "date"
            else:
                continue
        c.kind = target
        c.domain = domain
        c.mark(src.path, "模拟规则（推断） · " + LABELS[domain])


def in_domain(c, x):
    bound = BOUNDS.get(c.domain)
    if not bound:
        return True
    if type(x) not in (float, int) or not bound[0] <= x <= bound[1]:
        return False
    if c.domain == "rating":
        return (x * 2) % 1 == 0
    return int(x) == x


def example(c, i, rng):
    d = c.domain
    if d in CATEGORIES:
        items = CATEGORIES[d]
        return items[i % len(items)]
    if d == "age":
        return rng.randint(1, 90)
    if d == "year":
        return 1995 + i % 30
    if d == "month":
        return i % 12 + 1
    if d == "day":
        return i % 28 + 1
    if d == "hour":
        return i % 24
    if d == "odometer":
        return rng.randint(20, 240000)
    if d == "id":
        return i + 1
    if d == "person":
        title = ("Mr", "Miss", "Mrs", "Master")[i % 4]
        return f"Example{i + 1:03d}, {title}. Test{i + 1:03d}"
    if d == "ticket":
        return str(10001 + i) if i % 4 == 3 else f"EX{i % 3 + 1} {10001 + i}"
    if d == "code":
        return f"{'ABCDEFG'[i % 7]}{i + 1}"
    if d == "category":
        return f"Group_{i % 4 + 1}"
    if d == "text":
        return f"Example {i + 1} in group {i % 4 + 1}"
    if d == "split":
        return c.separator.join(f"part{n + 1}_{i + 1}" for n in range(c.parts))
    return None
