"""Small, inert report charts. No plotting module, renderer settings or file operations."""

import math
from html import escape
from statistics import quantiles

from .model import require


def summarize_chart(kind, x, y, alpha=1.0):
    require(kind in {"scatter", "bar", "box", "line"}, "未知图表类型。")
    require(0 < len(x) == len(y) <= 1000, "图表需 1 至 1000 个对应的数据点。")
    require(0 < alpha <= 1, "图表透明度超出范围。")
    pairs = []
    for a, b in zip(x, y, strict=True):
        b = float(b)
        if kind == "scatter":
            a = float(a)
        else:
            a = str(a)[:64]
        require(
            math.isfinite(b)
            and abs(b) < 1e30
            and (kind != "scatter" or (math.isfinite(a) and abs(a) < 1e30)),
            "图表数值无效。",
        )
        pairs.append([a, b])
    if kind == "bar":
        require(len(pairs) <= 32, "柱状图超出 32 根上限。")
    if kind == "box":
        groups = {}
        for a, b in pairs:
            groups.setdefault(a, []).append(b)
        require(len(groups) <= 32, "箱线图类别过多。")
        pairs = []
        for a in sorted(groups, key=float if all(isinstance(z, (int, float)) for z in x) else str):
            values = sorted(groups[a])
            q1, q2, q3 = quantiles(values, n=4, method="inclusive") if len(values) > 1 else values * 3
            span = 1.5 * (q3 - q1)
            inside = [v for v in values if q1 - span <= v <= q3 + span]
            outliers = [v for v in values if v < q1 - span or v > q3 + span]
            pairs.append([a, min(inside), q1, q2, q3, max(inside), outliers])
    return {"kind": kind, "data": pairs, "n": len(y), "alpha": alpha}


def svg(chart):
    """Only interpolate escaped strings in text nodes and bounded coordinates in attributes."""
    kind = chart["kind"]
    data = chart["data"]
    title = escape(
        chart.get("title")
        or {"scatter": "散点图", "bar": "柱状图", "box": "箱线图", "line": "折线图"}[kind]
    )
    out = [
        f"<figure><figcaption>{title} · {chart['n']} 个模拟数据点</figcaption>",
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 620 315" width="100%" role="img"><title>{title}</title>',
    ]

    def text(x, y, value, align="middle", angle=0):
        out.append(
            f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="{align}" transform="rotate({angle} {x:.2f} {y:.2f})" font-size="12" fill="#365b4e">{escape(str(value))}</text>'
        )

    def line(x1, y1, x2, y2, color="#cddbd3", width=1):
        out.append(
            f'<line x1="{x1:.2f}" x2="{x2:.2f}" y1="{y1:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="{width}"/>'
        )

    def dot(x, y):
        out.append(
            f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3.4" fill="#08766a" opacity="{chart["alpha"]:.2f}"/>'
        )

    xvals = [row[0] for row in data] if kind == "scatter" else range(len(data))
    yvals = [v for r in data for v in (r[1], r[5], *r[6])] if kind == "box" else [r[1] for r in data]
    if kind == "bar":
        yvals.append(0)
    xmin, xmax = min(xvals), max(xvals)
    ymin, ymax = min(yvals), max(yvals)
    if ymin == ymax:
        pad = max(1, abs(ymin) * 0.1)
        ymin, ymax = ymin - pad, ymax + pad
    if xmin == xmax or kind in ("bar", "box"):
        pad = max(0.5, abs(xmin) * 0.1) if xmin == xmax else 0.5
        xmin, xmax = xmin - pad, xmax + pad

    def X(a):
        return 88 + 506 * (a - xmin) / (xmax - xmin)

    def Y(b):
        return 231 - 204 * (b - ymin) / (ymax - ymin)

    for i in range(5):
        t = ymin + (ymax - ymin) * i / 4
        line(88, Y(t), 594, Y(t))
        text(81, Y(t) + 4, f"{t:.4g}", "end")
        if kind == "scatter":
            a = xmin + (xmax - xmin) * i / 4
            text(X(a), 251, f"{a:.4g}")
    if kind == "scatter":
        for a, b in data:
            dot(X(a), Y(b))
    elif kind == "line":
        for i, (a, b) in enumerate(data):
            if i:
                line(X(i - 1), Y(data[i - 1][1]), X(i), Y(b), "#08766a", 2)
            dot(X(i), Y(b))
            if i in (0, len(data) // 2, len(data) - 1):
                text(X(i), 254, a[:10])
    else:
        w = min(23, 165 / len(data))
        for i, row in enumerate(data):
            x = X(i)
            if kind == "bar":
                lo, hi = sorted((Y(0), Y(row[1])))
                out.append(
                    f'<rect x="{x - w:.2f}" y="{lo:.2f}" width="{2 * w:.2f}" height="{hi - lo:.2f}" fill="#11826b"/>'
                )
            else:
                _, low, q1, med, q3, high, fliers = row
                line(x, Y(low), x, Y(high), "#08766a")
                for t in (low, high):
                    line(x - w / 2, Y(t), x + w / 2, Y(t), "#08766a")
                out.append(
                    f'<rect x="{x - w:.2f}" y="{Y(q3):.2f}" width="{2 * w:.2f}" height="{Y(q1) - Y(q3):.2f}" fill="#a3deca" stroke="#08766a"/>'
                )
                line(x - w, Y(med), x + w, Y(med), "#103c34", 2)
                for f in fliers:
                    dot(x, Y(f))
            angle = chart.get("rotation", 0)
            if len(data) <= 12 or i % 3 == 0:
                text(
                    x,
                    245 if angle else 254,
                    row[0][: 6 if angle else 10],
                    "start" if angle else "middle",
                    angle,
                )
    text(334, 306, chart.get("xlabel", "")[:60])
    text(17, 129, chart.get("ylabel", "")[:32], angle=-90)
    return "".join(out) + "</svg></figure>"
