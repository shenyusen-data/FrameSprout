"""Recognize a few exact column expressions. Never compile or invoke source callbacks."""

import ast
import string


def column_selection(node):
    """col for col in table.columns if col.startswith(literal), and its suffix counterpart."""
    if not isinstance(node, ast.ListComp) or len(node.generators) != 1:
        return None
    g = node.generators[0]
    if (
        g.is_async
        or not isinstance(g.target, ast.Name)
        or not isinstance(node.elt, ast.Name)
        or node.elt.id != g.target.id
    ):
        return None
    if len(g.ifs) != 1 or not isinstance(g.iter, ast.Attribute) or g.iter.attr != "columns":
        return None
    test = g.ifs[0]
    if (
        not isinstance(test, ast.Call)
        or not isinstance(test.func, ast.Attribute)
        or len(test.args) != 1
        or test.keywords
    ):
        return None
    if (
        test.func.attr not in ("startswith", "endswith")
        or not isinstance(test.func.value, ast.Name)
        or test.func.value.id != g.target.id
    ):
        return None
    spec = test.args[0]
    parts = spec.elts if isinstance(spec, ast.Tuple) else [spec]
    if not 1 <= len(parts) <= 32 or not all(
        isinstance(p, ast.Constant) and isinstance(p.value, str) and 0 < len(p.value) <= 128
        for p in parts
    ):
        return None
    return g.iter.value, test.func.attr, tuple(p.value for p in parts)


def unary_argument(args):
    if (
        len(args.args) != 1
        or args.posonlyargs
        or args.kwonlyargs
        or args.vararg
        or args.kwarg
        or args.defaults
    ):
        return None
    return args.args[0].arg


def attribute_call(node, owner, method, arity):
    return (
        isinstance(node, ast.Call)
        and len(node.args) == arity
        and not node.keywords
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == method
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == owner
    )


def group_fill(fn):
    """Return the reduction for lambda s: s.fillna(s.median()), etc."""
    if not isinstance(fn, ast.Lambda):
        return None
    param = unary_argument(fn.args)
    if param and attribute_call(fn.body, param, "fillna", 1):
        for op in ("mean", "median", "max", "min"):
            if attribute_call(fn.body.args[0], param, op, 0):
                return op
    return None


def delimiters(pattern):
    """Grammar: a literal, optional whitespace, one nonempty field, its end delimiter.

    Tokens are parsed as data. Nothing from the input is passed to a regex engine.
    """
    if not isinstance(pattern, str) or not 6 <= len(pattern) <= 24:
        return None

    def token(s):
        if s.startswith("\\") and len(s) > 1 and s[1] in string.punctuation:
            return s[1], s[2:]
        if s and s[0] in string.ascii_letters + string.digits + " ,:;=-_/@#":
            return s[0], s[1:]
        return None, ""

    left, rest = token(pattern)
    trim = rest.startswith(r"\s*")
    if trim:
        rest = rest[3:]
    if not left or not rest.startswith("([^"):
        return None
    right, rest = token(rest[3:])
    if not right or not rest.startswith("]+)") or token(rest[3:]) != (right, ""):
        return None
    if trim and right.isspace():
        return None
    return left, trim, right


def extraction(fn, imports):
    """Translate only a two-statement search + conditional group(1) with constant fallback."""
    if not isinstance(fn, ast.FunctionDef) or len(fn.body) != 2 or fn.decorator_list:
        return None
    arg = unary_argument(fn.args)
    assign, ret = fn.body
    if (
        not arg
        or not isinstance(assign, ast.Assign)
        or len(assign.targets) != 1
        or not isinstance(assign.targets[0], ast.Name)
    ):
        return None
    call = assign.value
    if not any(
        module == "re" and attribute_call(call, name, "search", 2) for name, module in imports.items()
    ):
        return None
    pat, col = call.args
    if not isinstance(pat, ast.Constant) or not isinstance(col, ast.Name) or col.id != arg:
        return None
    if not isinstance(ret, ast.Return) or not isinstance(ret.value, ast.IfExp):
        return None
    expr = ret.value
    binding = assign.targets[0].id
    if (
        not isinstance(expr.test, ast.Name)
        or expr.test.id != binding
        or not attribute_call(expr.body, binding, "group", 1)
    ):
        return None
    group = expr.body.args[0]
    other = expr.orelse
    if not isinstance(group, ast.Constant) or type(group.value) is not int or group.value != 1:
        return None
    if (
        not isinstance(other, ast.Constant)
        or not isinstance(other.value, str)
        or len(other.value) > 128
    ):
        return None
    parts = delimiters(pat.value)
    return (*parts, other.value) if parts else None
