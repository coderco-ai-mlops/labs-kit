"""pyspark.sql.functions, usually imported as F: from pyspark.sql import functions as F"""

import builtins
import re

import pyarrow as pa

from pyspark._practice import module_getattr, not_included
from pyspark.errors import PySparkTypeError
from pyspark.sql import _hashing
from pyspark.sql import types as T
from pyspark.sql._core import (PART, ROW, Column, _agg, _as_col, _case, _combine, _lit, _Pre, _q, _ref, _to_col, _window_fn)


def col(col: str) -> Column:
    if not isinstance(col, str):
        raise PySparkTypeError(f"[NOT_STR] Argument `col` should be a str, got {type(col).__name__}.")
    return _ref(col)


column = col


def lit(col) -> Column:
    return _lit(col)


def expr(str_expr: str) -> Column:
    """A piece of SQL. The practice version runs it with DuckDB, which reads the same simple expressions Spark SQL does."""
    text = str_expr.strip()
    found = re.fullmatch(r"(?is)(.+?)\s+as\s+`?(\w+)`?", text)
    body, name = (found.group(1), found.group(2)) if found else (text, text)
    sql = body.replace("`", '"')
    out = Column(lambda ctx: f"({sql})", name)
    return out


def _f(sql_fn, shown, *cols):
    cols = [_as_col(c) for c in cols]
    return _combine(cols, lambda ctx: f"{sql_fn}({', '.join(c._render(ctx) for c in cols)})", f"{shown}({', '.join(c._name for c in cols)})")


def _f_lits(sql_fn, shown, c, *values):
    c = _as_col(c)
    vals = [_to_col(v) for v in values]
    return _combine([c, *vals], lambda ctx: f"{sql_fn}({', '.join([c._render(ctx)] + [v._render(ctx) for v in vals])})",
                    f"{shown}({', '.join([c._name] + [v._name for v in vals])})")


# ---- aggregates ----

def sum(col):
    return _agg("sum", "sum", [_as_col(col)])


def avg(col):
    return _agg("avg", "avg", [_as_col(col)])


mean = avg


def min(col):
    return _agg("min", "min", [_as_col(col)])


def max(col):
    return _agg("max", "max", [_as_col(col)])


def count(col):
    if isinstance(col, str) and col == "*":
        return _agg("count", "count", [])
    c = _as_col(col)
    if c._name in ("1", "*"):
        return _agg("count", "count", [])
    return _agg("count", "count", [c])


def countDistinct(col, *cols):
    if cols:
        raise PySparkTypeError(not_included("countDistinct over more than one column"))
    return _agg("count", "count", [_as_col(col)], distinct=True)


count_distinct = countDistinct


def sum_distinct(col):
    return _agg("sum", "sum", [_as_col(col)], distinct=True)


sumDistinct = sum_distinct


def approx_count_distinct(col, rsd=None):
    return _agg("approx_count_distinct", "approx_count_distinct", [_as_col(col)])


def first(col, ignorenulls: bool = False):
    return _agg("any_value" if ignorenulls else "first", "first", [_as_col(col)], order_by_row=True)


def last(col, ignorenulls: bool = False):
    return _agg("last", "last", [_as_col(col)], order_by_row=True)


def stddev(col):
    return _agg("stddev_samp", "stddev", [_as_col(col)])


stddev_samp = stddev


def stddev_pop(col):
    return _agg("stddev_pop", "stddev_pop", [_as_col(col)])


def variance(col):
    return _agg("var_samp", "variance", [_as_col(col)])


var_samp = variance


def collect_list(col):
    c = _as_col(col)
    out = _agg("list", "collect_list", [c], order_by_row=True)
    render = out._render
    out._render = lambda ctx: f"coalesce(list_filter({render(ctx)}, x -> x IS NOT NULL), [])"
    return out


def collect_set(col):
    c = _as_col(col)
    out = _agg("list", "collect_set", [c], distinct=True)
    render = out._render
    out._render = lambda ctx: f"coalesce(list_filter({render(ctx)}, x -> x IS NOT NULL), [])"
    return out


# ---- maths ----

def round(col, scale: int = 0):
    c = _as_col(col)
    s = int(scale)

    def render(ctx):
        inner = c._render(ctx)
        kind = ctx.typeof(inner).split("(")[0]
        if kind in ("DOUBLE", "FLOAT", "REAL"):
            # Spark rounds the decimal it prints (2.675 -> 2.68), half away from zero.
            return f"CAST(round(CAST(CAST({inner} AS VARCHAR) AS DECIMAL(38,18)), {s}) AS DOUBLE)"
        return f"round({inner}, {s})"
    return _combine([c], render, f"round({c._name}, {s})")


def bround(col, scale: int = 0):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"round_even({c._render(ctx)}, {int(scale)})", f"bround({c._name}, {int(scale)})")


def abs(col):
    return _f("abs", "abs", col)


def floor(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"CAST(floor({c._render(ctx)}) AS BIGINT)", f"FLOOR({c._name})")


def ceil(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"CAST(ceil({c._render(ctx)}) AS BIGINT)", f"CEIL({c._name})")


ceiling = ceil


def sqrt(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"sqrt(CAST({c._render(ctx)} AS DOUBLE))", f"SQRT({c._name})")


def exp(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"exp({c._render(ctx)})", f"EXP({c._name})")


def log(arg1, arg2=None):
    if arg2 is None:
        c = _as_col(arg1)
        return _combine([c], lambda ctx: f"ln({c._render(ctx)})", f"ln({c._name})")
    c = _as_col(arg2)
    return _combine([c], lambda ctx: f"(ln({c._render(ctx)}) / ln({float(arg1)!r}))", f"LOG({arg1}, {c._name})")


def log10(col):
    return _f("log10", "LOG10", col)


def pow(col1, col2):
    a = _as_col(col1) if isinstance(col1, str) else _to_col(col1)
    b = _as_col(col2) if isinstance(col2, str) else _to_col(col2)
    return a ** b


power = pow


def greatest(*cols):
    return _f("greatest", "greatest", *cols)


def least(*cols):
    return _f("least", "least", *cols)


def coalesce(*cols):
    return _f("coalesce", "coalesce", *cols)


def isnull(col):
    return _as_col(col).isNull()


def isnan(col):
    return _f("isnan", "isnan", col)


def nanvl(col1, col2):
    a, b = _as_col(col1), _as_col(col2)
    return _combine([a, b], lambda ctx: f"CASE WHEN isnan({a._render(ctx)}) THEN {b._render(ctx)} ELSE {a._render(ctx)} END", f"nanvl({a._name}, {b._name})")


def when(condition, value):
    if not isinstance(condition, Column):
        raise PySparkTypeError(f"[NOT_COLUMN] Argument `condition` should be a Column, for example F.col(\"amount\") > 100, got {type(condition).__name__}.")
    return _case([(condition, _to_col(value))], None)


def asc(col):
    return _as_col(col).asc()


def desc(col):
    return _as_col(col).desc()


def asc_nulls_last(col):
    return _as_col(col).asc_nulls_last()


def desc_nulls_first(col):
    return _as_col(col).desc_nulls_first()


def broadcast(df):
    df._broadcast = True
    return df


# ---- text ----

def upper(col):
    return _f("upper", "upper", col)


def lower(col):
    return _f("lower", "lower", col)


def trim(col):
    return _f("trim", "trim", col)


def ltrim(col):
    return _f("ltrim", "ltrim", col)


def rtrim(col):
    return _f("rtrim", "rtrim", col)


def length(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"CAST(length({c._render(ctx)}) AS INTEGER)", f"length({c._name})")


def initcap(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"(SELECT string_agg(upper(w[1]) || lower(w[2:]), ' ') FROM (SELECT unnest(string_split({c._render(ctx)}, ' ')) AS w))",
                    f"initcap({c._name})")


def concat(*cols):
    cols = [_as_col(c) for c in cols]
    return _combine(cols, lambda ctx: "(" + " || ".join(f"CAST({c._render(ctx)} AS VARCHAR)" for c in cols) + ")",
                    f"concat({', '.join(c._name for c in cols)})")


def concat_ws(sep: str, *cols):
    cols = [_as_col(c) for c in cols]
    s = _lit(sep)
    return _combine(cols, lambda ctx: f"concat_ws({s._render(ctx)}, {', '.join(f'CAST({c._render(ctx)} AS VARCHAR)' for c in cols)})",
                    f"concat_ws({sep}, {', '.join(c._name for c in cols)})")


def substring(str, pos: int, len: int):
    c = _as_col(str)
    return _combine([c], lambda ctx: f"substring(CAST({c._render(ctx)} AS VARCHAR), {int(pos)}, {int(len)})", f"substring({c._name}, {pos}, {len})")


def regexp_replace(string, pattern, replacement):
    c = _as_col(string)
    p, r = _to_col(pattern), _to_col(replacement)
    return _combine([c, p, r], lambda ctx: f"regexp_replace({c._render(ctx)}, {p._render(ctx)}, {r._render(ctx)}, 'g')",
                    f"regexp_replace({c._name}, {p._name}, {r._name}, 1)")


def regexp_extract(str, pattern: str, idx: int):
    c = _as_col(str)
    p = _lit(pattern)
    return _combine([c], lambda ctx: f"coalesce(regexp_extract({c._render(ctx)}, {p._render(ctx)}, {int(idx)}), '')",
                    f"regexp_extract({c._name}, {pattern}, {idx})")


def split(str, pattern: str, limit: int = -1):
    c = _as_col(str)
    p = _lit(pattern)
    return _combine([c], lambda ctx: f"string_split_regex({c._render(ctx)}, {p._render(ctx)})", f"split({c._name}, {pattern}, {limit})")


def lpad(col, len: int, pad: str):
    return _f_lits("lpad", "lpad", col, int(len), pad)


def rpad(col, len: int, pad: str):
    return _f_lits("rpad", "rpad", col, int(len), pad)


def sha2(col, numBits: int):
    if numBits not in (0, 256):
        raise PySparkTypeError(not_included(f"sha2 with {numBits} bits (only 256)"))
    c = _as_col(col)
    return _combine([c], lambda ctx: f"sha256(CAST({c._render(ctx)} AS VARCHAR))", f"sha2({c._name}, {numBits})")


def md5(col):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"md5(CAST({c._render(ctx)} AS VARCHAR))", f"md5({c._name})")


# ---- dates ----

_JAVA = [("yyyy", "%Y"), ("yy", "%y"), ("MMMM", "%B"), ("MMM", "%b"), ("MM", "%m"), ("M", "%-m"), ("dd", "%d"), ("d", "%-d"),
         ("HH", "%H"), ("H", "%-H"), ("hh", "%I"), ("h", "%-I"), ("mm", "%M"), ("m", "%-M"), ("ss", "%S"), ("s", "%-S"),
         ("SSSSSS", "%f"), ("SSS", "%g"), ("EEEE", "%A"), ("EEE", "%a"), ("E", "%a"), ("a", "%p")]


def _java_format(fmt: str) -> str:
    out, i = "", 0
    while i < builtins.len(fmt):
        if fmt[i] == "'":
            j = fmt.find("'", i + 1)
            j = builtins.len(fmt) if j == -1 else j
            out += fmt[i + 1:j].replace("%", "%%")
            i = j + 1
            continue
        for java, c in _JAVA:
            if fmt.startswith(java, i):
                out += c
                i += builtins.len(java)
                break
        else:
            out += "%%" if fmt[i] == "%" else fmt[i]
            i += 1
    return out


def to_date(col, format=None):
    c = _as_col(col)
    if format is None:
        return _combine([c], lambda ctx: f"CAST({c._render(ctx)} AS DATE)", f"to_date({c._name})")
    f = _lit(_java_format(format))
    return _combine([c], lambda ctx: f"CAST(strptime(CAST({c._render(ctx)} AS VARCHAR), {f._render(ctx)}) AS DATE)", f"to_date({c._name}, {format})")


def to_timestamp(col, format=None):
    c = _as_col(col)
    if format is None:
        return _combine([c], lambda ctx: f"CAST({c._render(ctx)} AS TIMESTAMP)", f"to_timestamp({c._name})")
    f = _lit(_java_format(format))
    return _combine([c], lambda ctx: f"CAST(strptime(CAST({c._render(ctx)} AS VARCHAR), {f._render(ctx)}) AS TIMESTAMP)", f"to_timestamp({c._name}, {format})")


def date_format(date, format: str):
    c = _as_col(date)
    f = _lit(_java_format(format))
    return _combine([c], lambda ctx: f"strftime(CAST({c._render(ctx)} AS TIMESTAMP), {f._render(ctx)})", f"date_format({c._name}, {format})")


def _part(fn, shown, col, plus=0):
    c = _as_col(col)
    return _combine([c], lambda ctx: f"CAST({fn}(CAST({c._render(ctx)} AS TIMESTAMP)){' + ' + builtins.str(plus) if plus else ''} AS INTEGER)", f"{shown}({c._name})")


def year(col): return _part("year", "year", col)
def month(col): return _part("month", "month", col)
def dayofmonth(col): return _part("day", "dayofmonth", col)
def dayofweek(col): return _part("dayofweek", "dayofweek", col, plus=1)
def dayofyear(col): return _part("dayofyear", "dayofyear", col)
def hour(col): return _part("hour", "hour", col)
def minute(col): return _part("minute", "minute", col)
def second(col): return _part("second", "second", col)
def weekofyear(col): return _part("weekofyear", "weekofyear", col)
def quarter(col): return _part("quarter", "quarter", col)


day = dayofmonth


def date_add(start, days):
    c, d = _as_col(start), _to_col(days)
    return _combine([c, d], lambda ctx: f"CAST(CAST({c._render(ctx)} AS DATE) + CAST({d._render(ctx)} AS INTEGER) AS DATE)", f"date_add({c._name}, {d._name})")


def date_sub(start, days):
    c, d = _as_col(start), _to_col(days)
    return _combine([c, d], lambda ctx: f"CAST(CAST({c._render(ctx)} AS DATE) - CAST({d._render(ctx)} AS INTEGER) AS DATE)", f"date_sub({c._name}, {d._name})")


def datediff(end, start):
    e, s = _as_col(end), _as_col(start)
    return _combine([e, s], lambda ctx: f"CAST(datediff('day', CAST({s._render(ctx)} AS DATE), CAST({e._render(ctx)} AS DATE)) AS INTEGER)",
                    f"datediff({e._name}, {s._name})")


def date_trunc(format: str, timestamp):
    c = _as_col(timestamp)
    unit = {"yyyy": "year", "yy": "year", "mm": "month", "mon": "month", "dd": "day"}.get(format.lower(), format.lower())
    return _combine([c], lambda ctx: f"CAST(date_trunc('{unit}', CAST({c._render(ctx)} AS TIMESTAMP)) AS TIMESTAMP)", f"date_trunc({format}, {c._name})")


def trunc(date, format: str):
    c = _as_col(date)
    unit = {"yyyy": "year", "yy": "year", "mm": "month", "mon": "month"}.get(format.lower(), format.lower())
    return _combine([c], lambda ctx: f"CAST(date_trunc('{unit}', CAST({c._render(ctx)} AS DATE)) AS DATE)", f"trunc({c._name}, {format})")


def last_day(date):
    c = _as_col(date)
    return _combine([c], lambda ctx: f"last_day(CAST({c._render(ctx)} AS DATE))", f"last_day({c._name})")


def current_date():
    return Column(lambda ctx: "current_date", "current_date()")


def current_timestamp():
    return Column(lambda ctx: "CAST(current_timestamp AS TIMESTAMP)", "current_timestamp()")


def unix_timestamp(timestamp=None, format="yyyy-MM-dd HH:mm:ss"):
    if timestamp is None:
        return Column(lambda ctx: "CAST(epoch(current_timestamp) AS BIGINT)", f"unix_timestamp(current_timestamp(), {format})")
    c = _as_col(timestamp)
    return _combine([c], lambda ctx: f"CAST(epoch(CAST({c._render(ctx)} AS TIMESTAMP)) AS BIGINT)", f"unix_timestamp({c._name}, {format})")


# ---- window functions ----

def row_number():
    return _window_fn("row_number", "row_number", [], shown_args="")


def rank():
    return _window_fn("rank", "RANK", [], shown_args="")


def dense_rank():
    return _window_fn("dense_rank", "DENSE_RANK", [], shown_args="")


def percent_rank():
    return _window_fn("percent_rank", "PERCENT_RANK", [], shown_args="")


def cume_dist():
    return _window_fn("cume_dist", "CUME_DIST", [], shown_args="")


def ntile(n: int):
    return _window_fn("ntile", "ntile", [_lit(int(n))])


def _offset(fn, col, offset, default):
    c = _as_col(col)
    d = _to_col(default)
    o = _lit(int(offset))
    out = _window_fn(lambda ctx: f"{fn}({c._render(ctx)}, {int(offset)}, {d._render(ctx)})", fn, [c, o, d], shown_args=f"{c._name}, {offset}, {d._name}")
    return out


def lag(col, offset: int = 1, default=None):
    return _offset("lag", col, offset, default)


def lead(col, offset: int = 1, default=None):
    return _offset("lead", col, offset, default)


# ---- worked out in Python, the same way Spark does it ----

def hash(*cols):
    cols = [_as_col(c) for c in cols]

    def fn(arrays, kinds, table):
        return pa.array(_hashing.hash_rows(arrays, kinds), pa.int32())
    pre = _Pre(fn, cols, "hash")
    out = _combine(cols, lambda ctx: _q(pre.name), f"hash({', '.join(c._name for c in cols)})")
    out._pres = tuple(list(out._pres) + [pre])
    return out


def _nondet(col):
    col._nondet = True
    return col


def spark_partition_id():
    return _nondet(Column(lambda ctx: f"CAST({_q(PART)} AS INTEGER)", "SPARK_PARTITION_ID()"))


def monotonically_increasing_id():
    return _nondet(Column(lambda ctx: f"((CAST({_q(PART)} AS BIGINT) << 33) + row_number() OVER (PARTITION BY {_q(PART)} ORDER BY {_q(ROW)}) - 1)",
                          "monotonically_increasing_id()"))


def _random_column(seed, gaussian):
    if seed is None:
        import random as _r
        seed = _r.randrange(-2**63, 2**63)
    seed = int(seed)

    def fn(arrays, kinds, table):
        parts = table.column(PART).to_pylist()
        gens, out = {}, []
        for p in parts:
            if p not in gens:
                gens[p] = _hashing.XORShiftRandom(seed + p)
            out.append(gens[p].next_gaussian() if gaussian else gens[p].next_double())
        return pa.array(out, pa.float64())
    pre = _Pre(fn, [], "rand")
    out = Column(lambda ctx: _q(pre.name), f"{'randn' if gaussian else 'rand'}({seed})", pres=[pre])
    return _nondet(out)


def rand(seed=None):
    return _random_column(seed, False)


def randn(seed=None):
    return _random_column(seed, True)


def udf(f=None, returnType=T.StringType()):
    """A Python function applied to each row. On a real cluster a UDF is slower than built-in functions, because rows go to Python and back."""
    if f is None or isinstance(f, (str, T.DataType)):
        kind = f if f is not None else returnType
        return lambda fn: udf(fn, kind)
    kind = T.parse_type(returnType) if isinstance(returnType, str) else returnType
    target = T._spark_to_arrow(kind)

    def wrapper(*cols):
        cols = [_as_col(c) for c in cols]

        def fn(arrays, kinds, table):
            return pa.array([f(*values) for values in zip(*arrays)] if arrays else [f() for _ in range(table.num_rows)], target)
        pre = _Pre(fn, cols, "udf")
        out = _combine(cols, lambda ctx: _q(pre.name), f"{getattr(f, '__name__', 'udf')}({', '.join(c._name for c in cols)})")
        out._pres = tuple(list(out._pres) + [pre])
        return out
    wrapper.func = f
    wrapper.returnType = kind
    wrapper.__name__ = getattr(f, "__name__", "udf")
    return wrapper


__getattr__ = module_getattr("pyspark.sql.functions")
