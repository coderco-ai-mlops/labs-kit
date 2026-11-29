"""The working parts of the practice version of PySpark.

A DataFrame here is an Arrow table plus, for every row, the number of the partition it lives in. Each
transformation runs as one DuckDB query over that table. Narrow transformations (select, filter,
withColumn) keep every row in its partition. Wide ones (repartition, groupBy, join, orderBy, window)
move rows between partitions the way Spark does: by Spark's Murmur3 hash of the key, so a hot key ends
up in one task, and then, with adaptive query execution on (the default), small shuffle partitions are
merged the way Spark merges them.
"""

import datetime as _dt
import decimal as _decimal
import difflib
import itertools
import json
import math
import os
import random as _random
import re
import shutil
import uuid

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from pyspark._practice import not_included
from pyspark.errors import AnalysisException, PySparkException, PySparkTypeError, PySparkValueError
from pyspark.sql import _hashing
from pyspark.sql import types as T

PART = "__spark_p"    # the partition a row lives in
ROW = "__spark_r"     # the row's position, so order is kept between queries
_HIDDEN = "__spark_"
_ids = itertools.count(1)


# ---- small helpers ---------------------------------------------------------

def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _user_cols(table) -> list:
    return [c for c in table.column_names if not c.startswith(_HIDDEN)]


_CON = None


def _con():
    global _CON
    if _CON is None:
        _CON = duckdb.connect()
    return _CON


def _fetch(result):
    getter = getattr(result, "to_arrow_table", None) or result.fetch_arrow_table
    return getter()


def _sql(sql):
    con = _con()
    relation = con.sql(sql) if hasattr(con, "sql") else None
    if relation is None:
        return _fetch(con.execute(sql))
    getter = getattr(relation, "to_arrow_table", None) or relation.arrow
    return getter()


def _normalise(table):
    """DuckDB returns sums of whole numbers as decimal(38,0); Spark returns bigint. Strings become plain strings."""
    cols, changed = [], False
    for i, field in enumerate(table.schema):
        col = table.column(i)
        t = field.type
        if pa.types.is_dictionary(t):
            col, t, changed = col.cast(t.value_type), t.value_type, True
        if pa.types.is_decimal(t) and t.scale == 0 and t.precision == 38:
            col, changed = col.cast(pa.int64()), True
        elif pa.types.is_large_string(t) or getattr(pa.types, "is_string_view", lambda _: False)(t):
            col, changed = col.cast(pa.string()), True
        elif pa.types.is_timestamp(t) and (t.unit != "us" or t.tz is not None):
            col, changed = col.cast(pa.timestamp("us")), True
        cols.append(col)
    return pa.Table.from_arrays(cols, names=table.column_names) if changed else table


def _translate(err: Exception, columns=None) -> Exception:
    text = str(err)
    first = text.strip().splitlines()[0] if text.strip() else type(err).__name__
    missing = re.search(r'Referenced column "?([^"\s]+)"? not found', text) or re.search(r'column "?([^"\s]+)"? not found', text, re.I)
    if missing:
        return _unresolved(missing.group(1), columns or [])
    table = re.search(r"Table with name (\S+) does not exist", text)
    if table:
        return AnalysisException(f"[TABLE_OR_VIEW_NOT_FOUND] The table or view `{table.group(1)}` cannot be found. Verify the spelling, "
                                 "and that you called createOrReplaceTempView with that name. SQLSTATE: 42P01", "TABLE_OR_VIEW_NOT_FOUND", "42P01")
    if "must appear in the GROUP BY clause" in text or "GROUP BY clause" in text:
        return AnalysisException(f"[MISSING_AGGREGATION] An expression is neither grouped nor aggregated. Add it to groupBy(...), "
                                 f"or wrap it in an aggregate function such as F.sum or F.first. ({first}) SQLSTATE: 42803", "MISSING_AGGREGATION", "42803")
    if "Conversion Error" in text or "Could not convert" in text:
        return PySparkException(f"[CAST_INVALID_INPUT] A value could not be converted to the type asked for: {first}. SQLSTATE: 22018", "CAST_INVALID_INPUT", "22018")
    return AnalysisException(f"{first} (The practice version of PySpark runs this step with DuckDB, and this is DuckDB's message.)")


def _unresolved(name: str, columns: list) -> AnalysisException:
    ranked = sorted(columns, key=lambda c: -difflib.SequenceMatcher(None, name.lower(), c.lower()).ratio())[:5]
    shown = ", ".join(f"`{c}`" for c in ranked)
    return AnalysisException(f"[UNRESOLVED_COLUMN.WITH_SUGGESTION] A column, variable, or function parameter with name `{name}` cannot be resolved. "
                             f"Did you mean one of the following? [{shown}]. SQLSTATE: 42703", "UNRESOLVED_COLUMN.WITH_SUGGESTION", "42703")


def _java_double(x: float) -> str:
    if x != x:
        return "NaN"
    if x in (math.inf, -math.inf):
        return "Infinity" if x > 0 else "-Infinity"
    if x == 0:
        return "-0.0" if math.copysign(1, x) < 0 else "0.0"
    a = abs(x)
    if 1e-3 <= a < 1e7:
        s = repr(x)
        if "e" in s or "E" in s:
            s = format(_decimal.Decimal(s), "f")
        return s if "." in s else s + ".0"
    d = _decimal.Decimal(repr(x))
    sign, digits, exp = d.as_tuple()
    digits = "".join(map(str, digits)).rstrip("0") or "0"
    e10 = exp + len(d.as_tuple().digits) - 1
    mant = digits[0] + "." + (digits[1:] or "0")
    return ("-" if sign else "") + mant + "E" + str(e10)


def _cell(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return _java_double(v)
    if isinstance(v, _dt.datetime):
        text = v.strftime("%Y-%m-%d %H:%M:%S")
        if v.microsecond:
            text += ("." + f"{v.microsecond:06d}").rstrip("0")
        return text
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_cell(x) for x in v) + "]"
    if isinstance(v, (bytes, bytearray)):
        return "[" + " ".join(f"{b:02X}" for b in v) + "]"
    return str(v)


def _kind(arrow_type) -> str:
    spark = T._arrow_to_spark(arrow_type)
    return "decimal" if isinstance(spark, T.DecimalType) else spark.simpleString()


def _bytes(text) -> int:
    text = str(text).strip().lower()
    found = re.fullmatch(r"(\d+)\s*([kmgt]?)b?", text)
    if not found:
        return int(float(text))
    return int(found.group(1)) * {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}[found.group(2)]


# ---- Row -------------------------------------------------------------------

class Row(tuple):
    """A row of a DataFrame. Read a field as row.amount, row["amount"] or row[0]."""

    def __new__(cls, *args, **kwargs):
        if args and kwargs:
            raise PySparkValueError("[CANNOT_SET_TOGETHER] args and kwargs should not be set together.")
        if kwargs:
            row = tuple.__new__(cls, list(kwargs.values()))
            row.__fields__ = list(kwargs)
            return row
        return tuple.__new__(cls, args)

    @classmethod
    def _make(cls, fields, values):
        row = tuple.__new__(cls, values)
        row.__fields__ = list(fields)
        return row

    def asDict(self, recursive: bool = False) -> dict:
        if not hasattr(self, "__fields__"):
            raise PySparkTypeError("[CANNOT_CONVERT_TYPE] Cannot convert a Row without field names into a dict.")
        out = {}
        for k, v in zip(self.__fields__, self):
            out[k] = v.asDict(True) if recursive and isinstance(v, Row) else v
        return out

    def __call__(self, *values):
        # Row("name", "age")("Ann", 30), as in the real Row
        return Row._make(list(self), values)

    def __getitem__(self, item):
        if isinstance(item, (int, slice)):
            return tuple.__getitem__(self, item)
        try:
            return tuple.__getitem__(self, self.__fields__.index(item))
        except (ValueError, AttributeError):
            raise KeyError(item) from None

    def __getattr__(self, item):
        if item.startswith("__"):
            raise AttributeError(item)
        try:
            return tuple.__getitem__(self, self.__fields__.index(item))
        except (ValueError, AttributeError):
            raise AttributeError(item) from None

    def __contains__(self, item):
        return item in getattr(self, "__fields__", tuple(self))

    def __repr__(self):
        if hasattr(self, "__fields__"):
            return "Row(" + ", ".join(f"{k}={v!r}" for k, v in zip(self.__fields__, self)) + ")"
        return "<Row(" + ", ".join(repr(v) for v in self) + ")>"

    def __reduce__(self):
        return (Row._make, (getattr(self, "__fields__", []), tuple(self)))


# ---- Column ----------------------------------------------------------------

class _Pre:
    """A value worked out in Python before the query runs (hash, rand, a UDF)."""

    def __init__(self, fn, args, label):
        self.fn, self.args, self.label = fn, list(args), label
        self.name = f"{_HIDDEN}x{next(_ids)}"


class Column:
    def __init__(self, render, name, refs=(), agg=False, win=False, pres=(), aggfn=None, winfn=None):
        self._render = render     # ctx -> SQL
        self._name = name         # the column name Spark would give it
        self._refs = tuple(refs)
        self._agg = agg           # contains an aggregate outside a window
        self._win = win
        self._pres = tuple(pres)
        self._aggfn = aggfn       # (sql function, display name, args, distinct) for an aggregate that can go over a window
        self._winfn = winfn       # (sql function, display name, args, needs order) for row_number, lag, ...
        self._sort = None         # (ascending, nulls_first) once asc()/desc() is called
        self._case = None         # the WHEN branches of F.when, until otherwise()

    # names
    def alias(self, *alias, **kwargs):
        if len(alias) != 1:
            raise PySparkValueError(not_included("alias with more than one name"))
        out = self._copy()
        out._name = alias[0]
        return out

    name = alias

    def _copy(self):
        out = Column(self._render, self._name, self._refs, self._agg, self._win, self._pres, self._aggfn, self._winfn)
        out._sort, out._case = self._sort, self._case
        out._nondet = getattr(self, "_nondet", False)
        return out

    def __repr__(self):
        return f"Column<'{self._name}'>"

    def __bool__(self):
        raise PySparkValueError("[CANNOT_CONVERT_COLUMN_INTO_BOOL] Cannot convert column into bool: please use '&' for 'and', '|' for 'or', "
                                "'~' for 'not' when building DataFrame boolean expressions.", "CANNOT_CONVERT_COLUMN_INTO_BOOL")

    def __iter__(self):
        raise PySparkTypeError("[NOT_ITERABLE] Column is not iterable.", "NOT_ITERABLE")

    __hash__ = object.__hash__

    # operators
    def _bin(self, other, sql_op, shown, swap=False):
        a, b = (_to_col(other), self) if swap else (self, _to_col(other))
        return _combine([a, b], lambda ctx: f"({a._render(ctx)} {sql_op} {b._render(ctx)})", f"({a._name} {shown} {b._name})")

    def __add__(self, o): return self._bin(o, "+", "+")
    def __radd__(self, o): return self._bin(o, "+", "+", True)
    def __sub__(self, o): return self._bin(o, "-", "-")
    def __rsub__(self, o): return self._bin(o, "-", "-", True)
    def __mul__(self, o): return self._bin(o, "*", "*")
    def __rmul__(self, o): return self._bin(o, "*", "*", True)
    def __truediv__(self, o):
        b = _to_col(o)
        return _combine([self, b], lambda ctx: f"(CAST({self._render(ctx)} AS DOUBLE) / {b._render(ctx)})", f"({self._name} / {b._name})")
    def __rtruediv__(self, o):
        a = _to_col(o)
        return _combine([a, self], lambda ctx: f"(CAST({a._render(ctx)} AS DOUBLE) / {self._render(ctx)})", f"({a._name} / {self._name})")
    def __mod__(self, o): return self._bin(o, "%", "%")
    def __rmod__(self, o): return self._bin(o, "%", "%", True)
    def __pow__(self, o):
        b = _to_col(o)
        return _combine([self, b], lambda ctx: f"power({self._render(ctx)}, {b._render(ctx)})", f"POWER({self._name}, {b._name})")
    def __neg__(self):
        return _combine([self], lambda ctx: f"(- {self._render(ctx)})", f"(- {self._name})")
    def __eq__(self, o): return self._bin(o, "=", "=")
    def __ne__(self, o):
        b = _to_col(o)
        return _combine([self, b], lambda ctx: f"(NOT ({self._render(ctx)} = {b._render(ctx)}))", f"(NOT ({self._name} = {b._name}))")
    def __lt__(self, o): return self._bin(o, "<", "<")
    def __le__(self, o): return self._bin(o, "<=", "<=")
    def __gt__(self, o): return self._bin(o, ">", ">")
    def __ge__(self, o): return self._bin(o, ">=", ">=")
    def __and__(self, o): return self._bin(o, "AND", "AND")
    def __rand__(self, o): return self._bin(o, "AND", "AND", True)
    def __or__(self, o): return self._bin(o, "OR", "OR")
    def __ror__(self, o): return self._bin(o, "OR", "OR", True)
    def __invert__(self):
        return _combine([self], lambda ctx: f"(NOT {self._render(ctx)})", f"(NOT {self._name})")

    def eqNullSafe(self, o):
        b = _to_col(o)
        return _combine([self, b], lambda ctx: f"({self._render(ctx)} IS NOT DISTINCT FROM {b._render(ctx)})", f"({self._name} <=> {b._name})")

    def isNull(self):
        return _combine([self], lambda ctx: f"({self._render(ctx)} IS NULL)", f"({self._name} IS NULL)")

    def isNotNull(self):
        return _combine([self], lambda ctx: f"({self._render(ctx)} IS NOT NULL)", f"({self._name} IS NOT NULL)")

    def isNaN(self):
        return _combine([self], lambda ctx: f"isnan({self._render(ctx)})", f"isnan({self._name})")

    def isin(self, *values):
        if len(values) == 1 and isinstance(values[0], (list, tuple, set)):
            values = list(values[0])
        cols = [_to_col(v) for v in values]
        if not cols:
            return _combine([self], lambda ctx: "FALSE", f"({self._name} IN ())")
        return _combine([self, *cols], lambda ctx: f"({self._render(ctx)} IN ({', '.join(c._render(ctx) for c in cols)}))",
                        f"({self._name} IN ({', '.join(c._name for c in cols)}))")

    def between(self, low, high):
        lo, hi = _to_col(low), _to_col(high)
        return _combine([self, lo, hi], lambda ctx: f"({self._render(ctx)} BETWEEN {lo._render(ctx)} AND {hi._render(ctx)})",
                        f"(({self._name} >= {lo._name}) AND ({self._name} <= {hi._name}))")

    def like(self, pattern: str):
        p = _lit(pattern)
        return _combine([self], lambda ctx: f"({self._render(ctx)} LIKE {p._render(ctx)})", f"{self._name} LIKE {pattern}")

    def ilike(self, pattern: str):
        p = _lit(pattern)
        return _combine([self], lambda ctx: f"({self._render(ctx)} ILIKE {p._render(ctx)})", f"ilike({self._name}, {pattern})")

    def rlike(self, pattern: str):
        p = _lit(pattern)
        return _combine([self], lambda ctx: f"regexp_matches({self._render(ctx)}, {p._render(ctx)})", f"RLIKE({self._name}, {pattern})")

    def contains(self, other):
        b = _to_col(other)
        return _combine([self, b], lambda ctx: f"contains({self._render(ctx)}, {b._render(ctx)})", f"contains({self._name}, {b._name})")

    def startswith(self, other):
        b = _to_col(other)
        return _combine([self, b], lambda ctx: f"starts_with({self._render(ctx)}, {b._render(ctx)})", f"startswith({self._name}, {b._name})")

    def endswith(self, other):
        b = _to_col(other)
        return _combine([self, b], lambda ctx: f"ends_with({self._render(ctx)}, {b._render(ctx)})", f"endswith({self._name}, {b._name})")

    def substr(self, start, length):
        s, n = _to_col(start), _to_col(length)
        return _combine([self, s, n], lambda ctx: f"substring(CAST({self._render(ctx)} AS VARCHAR), {s._render(ctx)}, {n._render(ctx)})",
                        f"substr({self._name}, {s._name}, {n._name})")

    def cast(self, dataType):
        target = T.parse_type(dataType) if isinstance(dataType, str) else dataType
        if not isinstance(target, T.DataType):
            raise PySparkTypeError(f"[NOT_DATATYPE_OR_STR] Argument `dataType` should be a DataType or a str, got {type(dataType).__name__}.")
        whole = target.simpleString() in ("bigint", "int", "smallint", "tinyint")

        def render(ctx):
            inner = self._render(ctx)
            if whole and ctx.typeof(inner).split("(")[0] in ("DOUBLE", "FLOAT", "DECIMAL", "REAL"):
                inner = f"trunc({inner})"   # Spark drops the fraction; it does not round
            if target.simpleString() == "string" and ctx.typeof(inner) == "BOOLEAN":
                return f"lower(CAST({inner} AS VARCHAR))"
            return f"CAST({inner} AS {target._duck})"
        out = _combine([self], render, self._name)
        return out

    astype = cast

    def _sorted(self, ascending, nulls_first):
        out = self._copy()
        out._sort = (ascending, nulls_first)
        return out

    def asc(self): return self._sorted(True, True)
    def asc_nulls_first(self): return self._sorted(True, True)
    def asc_nulls_last(self): return self._sorted(True, False)
    def desc(self): return self._sorted(False, False)
    def desc_nulls_first(self): return self._sorted(False, True)
    def desc_nulls_last(self): return self._sorted(False, False)

    def when(self, condition, value):
        if self._case is None or self._case[1] is not None:
            raise PySparkValueError("[INVALID_WHEN_USAGE] when() can only be applied on a Column previously generated by when() function, "
                                    "and cannot be applied once otherwise() is applied.")
        return _case(self._case[0] + [(_to_col(condition), _to_col(value))], None)

    def otherwise(self, value):
        if self._case is None or self._case[1] is not None:
            raise PySparkValueError("[INVALID_WHEN_USAGE] otherwise() can only be applied on a Column previously generated by when(), and only once.")
        return _case(self._case[0], _to_col(value))

    def over(self, window):
        from pyspark.sql.window import WindowSpec
        if not isinstance(window, WindowSpec):
            raise PySparkTypeError(f"[NOT_WINDOWSPEC] Argument `window` should be a WindowSpec, got {type(window).__name__}.")
        if self._winfn is None and self._aggfn is None:
            raise AnalysisException(f"[UNSUPPORTED_EXPR_FOR_WINDOW] Expression \"{self._name}\" not supported within a window function. "
                                    "Use an aggregate such as F.sum, or a window function such as F.row_number. SQLSTATE: 42P20")
        return _windowed(self, window)

    def getItem(self, key):
        k = _to_col(key)
        return _combine([self, k], lambda ctx: f"({self._render(ctx)})[{k._render(ctx)} + 1]", f"{self._name}[{k._name}]")

    def __getitem__(self, key):
        return self.getItem(key)

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        raise AttributeError(not_included(f"`Column.{item}`"))


def _combine(children, render, name, agg=None, win=None):
    refs, pres = [], []
    for c in children:
        refs += c._refs
        pres += [p for p in c._pres if p not in pres]
    out = Column(render, name, refs, any(c._agg for c in children) if agg is None else agg,
                 any(c._win for c in children) if win is None else win, pres)
    out._nondet = any(getattr(c, "_nondet", False) for c in children)
    return out


def _ref(name: str, dfid=None) -> Column:
    if name == "*":
        col = Column(lambda ctx: "*", "*")
        col._star = dfid
        return col
    return Column(lambda ctx: ctx.col(name, dfid), name, refs=[(name, dfid)])


def _lit_parts(value):
    if value is None:
        return "NULL", "NULL"
    if isinstance(value, bool):
        return ("TRUE" if value else "FALSE"), ("true" if value else "false")
    if isinstance(value, int):
        return (str(value) if -2**31 <= value < 2**31 else f"CAST({value} AS BIGINT)"), str(value)
    if isinstance(value, float):
        if value != value or value in (math.inf, -math.inf):
            return f"CAST('{'nan' if value != value else ('inf' if value > 0 else '-inf')}' AS DOUBLE)", _java_double(value)
        return f"CAST({value!r} AS DOUBLE)", _java_double(value)
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'", value
    if isinstance(value, _dt.datetime):
        return f"TIMESTAMP '{value.isoformat(sep=' ')}'", f"TIMESTAMP '{value.isoformat(sep=' ')}'"
    if isinstance(value, _dt.date):
        return f"DATE '{value.isoformat()}'", f"DATE '{value.isoformat()}'"
    if isinstance(value, _decimal.Decimal):
        sign, digits, exp = value.as_tuple()
        scale = max(0, -exp)
        return f"CAST('{value}' AS DECIMAL({max(len(digits), scale + 1, 1)},{scale}))", str(value)
    if isinstance(value, (list, tuple)):
        parts = [_lit_parts(v) for v in value]
        return "[" + ", ".join(p[0] for p in parts) + "]", "array(" + ", ".join(p[1] for p in parts) + ")"
    raise PySparkTypeError(f"[UNSUPPORTED_LITERAL] Unsupported literal type {type(value).__name__}: {value!r}")


def _lit(value) -> Column:
    if isinstance(value, Column):
        return value
    sql, name = _lit_parts(value)
    return Column(lambda ctx: sql, name)


def _to_col(value) -> Column:
    return value if isinstance(value, Column) else _lit(value)


def _as_col(value) -> Column:
    """A column name (str) or a Column, as most functions accept."""
    if isinstance(value, Column):
        return value
    if isinstance(value, str):
        return _ref(value)
    raise PySparkTypeError(f"[NOT_COLUMN_OR_STR] Argument should be a Column or a column name (str), got {type(value).__name__}: {value!r}.")


def _case(branches, default):
    cols = [c for pair in branches for c in pair] + ([default] if default is not None else [])

    def render(ctx):
        body = " ".join(f"WHEN {c._render(ctx)} THEN {v._render(ctx)}" for c, v in branches)
        tail = f" ELSE {default._render(ctx)}" if default is not None else ""
        return f"CASE {body}{tail} END"
    shown = " ".join(f"WHEN {c._name} THEN {v._name}" for c, v in branches)
    out = _combine(cols, render, f"CASE {shown}{' ELSE ' + default._name if default is not None else ''} END")
    out._case = (branches, default)
    return out


def _agg(sql_fn, shown, args, distinct=False, order_by_row=False):
    """An aggregate function: sum, count, avg... It can also be used over a window."""
    def render(ctx):
        inner = ", ".join(a._render(ctx) for a in args) if args else "*"
        order = f" ORDER BY {_q(ROW)}" if order_by_row and ctx.has_row else ""
        return f"{sql_fn}({'DISTINCT ' if distinct else ''}{inner}{order})"
    name = f"{shown}({'DISTINCT ' if distinct else ''}{', '.join(a._name for a in args) if args else '1'})"
    for a in args:
        if getattr(a, "_nondet", False):
            raise AnalysisException(f"[AGGREGATE_FUNCTION_WITH_NONDETERMINISTIC_EXPRESSION] Non-deterministic expression \"{name}\" should not appear "
                                    "in the arguments of an aggregate function. Add it as a column with withColumn first. SQLSTATE: 42845")
    out = _combine(args, render, name, agg=True)
    out._aggfn = (sql_fn, shown, list(args), distinct)
    return out


def _window_fn(sql_fn, shown, args, needs_order=True, shown_args=None):
    def render(ctx):
        raise AnalysisException(f"[WINDOW_FUNCTION_WITHOUT_OVER_CLAUSE] Window function \"{shown}\" requires an OVER clause. "
                                f"Add .over(window), where window = Window.partitionBy(...).orderBy(...). SQLSTATE: 42601")
    names = shown_args if shown_args is not None else ", ".join(a._name for a in args)
    out = _combine(args, render, f"{shown}({names})")
    out._winfn = (sql_fn, shown, list(args), needs_order)
    return out


_UNBOUNDED = 1 << 62


def _bound(value, side):
    if value <= -_UNBOUNDED:
        return ("UNBOUNDED PRECEDING", "UNBOUNDED PRECEDING")
    if value >= _UNBOUNDED:
        return ("UNBOUNDED FOLLOWING", "UNBOUNDED FOLLOWING")
    if value == 0:
        return ("CURRENT ROW", "CURRENT ROW")
    if value < 0:
        return (f"{-value} PRECEDING", f"{-value} PRECEDING")
    return (f"{value} FOLLOWING", f"{value} FOLLOWING")


def _windowed(col: Column, spec) -> Column:
    parts = [_as_col(c) for c in spec._partition]
    orders = [_as_col(c) for c in spec._order]
    children = parts + orders
    if col._winfn is not None:
        sql_fn, shown, args, needs_order = col._winfn
        if needs_order and not orders:
            raise AnalysisException(f"[WINDOW_FUNCTION_AND_FRAME_MISMATCH] Window function {shown}() requires the window to be ordered. "
                                    "Add .orderBy(...) to the window, for example Window.partitionBy(\"account_id\").orderBy(\"ts\"). SQLSTATE: 42K0E")
        children += args
    else:
        sql_fn, shown, args, distinct = col._aggfn
        children += args

    def order_sql(ctx, tiebreak):
        items = []
        for o in orders:
            asc, nulls_first = o._sort if o._sort else (True, True)
            items.append(f"{o._render(ctx)} {'ASC' if asc else 'DESC'} NULLS {'FIRST' if nulls_first else 'LAST'}")
        if tiebreak and ctx.has_row:
            items.append(_q(ROW))
        return ("ORDER BY " + ", ".join(items)) if items else ""

    def frame_sql():
        if spec._frame is None:
            return ""
        kind, start, end = spec._frame
        return f"{kind} BETWEEN {_bound(start, 0)[0]} AND {_bound(end, 1)[0]}"

    def render(ctx):
        part = ("PARTITION BY " + ", ".join(p._render(ctx) for p in parts)) if parts else ""
        if col._winfn is not None:
            body = col._winfn[0](ctx) if callable(col._winfn[0]) else f"{sql_fn}({', '.join(a._render(ctx) for a in args)})"
            frame = ""
            tiebreak = True
        else:
            inner = ", ".join(a._render(ctx) for a in args) if args else "*"
            fn = {"first": "first_value", "last": "last_value"}.get(sql_fn, sql_fn)
            body = f"{fn}({'DISTINCT ' if distinct else ''}{inner})"
            frame = frame_sql()
            tiebreak = bool(frame) and spec._frame[0] == "ROWS"
        return f"{body} OVER ({' '.join(x for x in (part, order_sql(ctx, tiebreak), frame) if x)})"

    def shown_order():
        out = []
        for o in orders:
            asc, nulls_first = o._sort if o._sort else (True, True)
            out.append(f"{o._name} {'ASC' if asc else 'DESC'} NULLS {'FIRST' if nulls_first else 'LAST'}")
        return out

    if spec._frame is not None:
        kind, start, end = spec._frame
        frame_name = f"{kind} BETWEEN {_bound(start, 0)[1]} AND {_bound(end, 1)[1]}"
    elif col._winfn is not None:
        frame_name = "ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW"
    elif orders:
        frame_name = "RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW"
    else:
        frame_name = "ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING"
    pieces = []
    if parts:
        pieces.append("PARTITION BY " + ", ".join(p._name for p in parts))
    if orders:
        pieces.append("ORDER BY " + ", ".join(shown_order()))
    pieces.append(frame_name)
    out = _combine(children, render, f"{col._name} OVER ({' '.join(pieces)})", agg=False, win=True)
    out._window_keys = parts
    return out


# ---- running a query -------------------------------------------------------

class _Ctx:
    """Turns column references into SQL for one query, and checks that each one exists."""

    def __init__(self, work, columns, dfid, sides=None):
        self.work, self.columns, self.dfid, self.sides = work, columns, dfid, sides
        self.has_row = sides is None

    def col(self, name, dfid=None):
        if self.sides is None:
            return _q(self._find(name, self.columns))
        left, right = self.sides
        if dfid is not None:
            for alias, side_id, cols in (("l", *left), ("r", *right)):
                if dfid == side_id:
                    return f"{alias}.{_q(self._find(name, cols))}"
        in_left = self._match(name, left[1])
        in_right = self._match(name, right[1])
        if in_left and in_right:
            raise AnalysisException(f"[AMBIGUOUS_REFERENCE] Reference `{name}` is ambiguous: both sides of the join have it. "
                                    f"Use df[\"{name}\"] from the DataFrame you mean, or join on the name with on=\"{name}\". SQLSTATE: 42704")
        if in_left:
            return f"l.{_q(in_left)}"
        if in_right:
            return f"r.{_q(in_right)}"
        raise _unresolved(name, left[1] + right[1])

    @staticmethod
    def _match(name, cols):
        for c in cols:
            if c == name:
                return c
        for c in cols:
            if c.lower() == name.lower():
                return c
        return None

    def _find(self, name, cols):
        found = self._match(name, cols)
        if found is None:
            raise _unresolved(name, cols)
        return found

    def typeof(self, sql):
        return self.work.typeof(sql)


class _Work:
    """A table registered in DuckDB for the length of one step."""

    def __init__(self, table):
        if ROW not in table.column_names:
            table = table.append_column(ROW, pa.array(range(table.num_rows), pa.int64()))
        self.table = table
        self.name = f"{_HIDDEN}t{next(_ids)}"
        self.others = []

    def __enter__(self):
        _con().register(self.name, self.table)
        return self

    def __exit__(self, *_):
        for name in [self.name, *self.others]:
            try:
                _con().unregister(name)
            except Exception:
                pass

    def add(self, table):
        name = f"{_HIDDEN}t{next(_ids)}"
        if ROW not in table.column_names:
            table = table.append_column(ROW, pa.array(range(table.num_rows), pa.int64()))
        _con().register(name, table)
        self.others.append(name)
        return name

    def run(self, sql, columns=None):
        try:
            return _normalise(_sql(sql))
        except duckdb.Error as err:
            raise _translate(err, columns or _user_cols(self.table)) from None

    def typeof(self, sql):
        try:
            got = _con().execute(f"DESCRIBE SELECT {sql} AS v FROM {self.name}").fetchall()
        except duckdb.Error:
            return ""
        return str(got[0][1]).upper() if got else ""


def _all_pres(cols):
    out = []
    for c in cols:
        for p in c._pres:
            if p not in out:
                out.append(p)
    return out


def _prepare(table, cols, dfid):
    """Work out every Python-side value (hash, rand, udf) the columns need, as hidden columns."""
    for pre in _all_pres(cols):
        if pre.name in table.column_names:
            continue
        table = _prepare(table, pre.args, dfid)
        with _Work(table) as w:
            table = w.table
            ctx = _Ctx(w, _user_cols(table), dfid)
            arrays, kinds = [], []
            if pre.args:
                sql = ", ".join(f"{a._render(ctx)} AS a{i}" for i, a in enumerate(pre.args))
                got = w.run(f"SELECT {sql} FROM {w.name} ORDER BY {_q(ROW)}")
                arrays = [got.column(i).to_pylist() for i in range(got.num_columns)]
                kinds = [_kind(got.schema.field(i).type) for i in range(got.num_columns)]
        values = pre.fn(arrays, kinds, table)
        table = table.append_column(pre.name, values)
    return table


# ---- partitions --------------------------------------------------------------

def _positions(length: int, slices: int) -> list:
    return [((i * length) // slices, ((i + 1) * length) // slices) for i in range(slices)]


def _parallelize_parts(n: int, slices: int) -> list:
    """Which partition each row of a local list goes to, as SparkContext.parallelize batches and slices it."""
    if n == 0:
        return []
    batch = max(1, min(n // slices, 1024))
    items = math.ceil(n / batch)
    out = []
    for p, (start, end) in enumerate(_positions(items, slices)):
        for item in range(start, end):
            out += [p] * (min(batch, n - item * batch))
    return out


def _row_bytes(table) -> list:
    """Roughly what each row takes in a shuffle: Spark's UnsafeRow is 8 bytes a field plus the text."""
    cols = _user_cols(table)
    base = 8 + 8 * len(cols)
    sizes = [base] * table.num_rows
    for c in cols:
        t = table.schema.field(c).type
        if pa.types.is_string(t) or pa.types.is_large_string(t) or pa.types.is_binary(t):
            for i, v in enumerate(table.column(c).to_pylist()):
                if v is not None:
                    sizes[i] += (len(v) + 7) // 8 * 8
    return sizes


def _aqe(session, table, parts, count):
    """Adaptive query execution: merge neighbouring shuffle partitions until each is about the target size."""
    if not session._flag("spark.sql.adaptive.enabled") or not session._flag("spark.sql.adaptive.coalescePartitions.enabled") or count <= 1:
        return parts, count
    sizes = [0] * count
    for p, b in zip(parts, _row_bytes(table)):
        sizes[p] += b
    total = sum(sizes)
    advisory = _bytes(session.conf.get("spark.sql.adaptive.advisoryPartitionSizeInBytes", "64MB"))
    minimum = _bytes(session.conf.get("spark.sql.adaptive.coalescePartitions.minPartitionSize", "1MB"))
    target = max(min(math.ceil(total / max(1, session.sparkContext.defaultParallelism)), advisory), minimum)
    mapping, current, size = [], 0, 0
    for i, s in enumerate(sizes):
        if size > 0 and size + s > target:
            current += 1
            size = 0
        mapping.append(current)
        size += s
    return [mapping[p] for p in parts], current + 1


def _hash_parts(arrays, kinds, n):
    return [h % n for h in _hashing.hash_rows(arrays, kinds)] if arrays else [0] * (len(arrays[0]) if arrays else 0)


def _with_parts(table, parts, order=None):
    """Put the new partition numbers on the table and sort it by partition, keeping order inside each one."""
    if PART in table.column_names:
        table = table.drop_columns([PART])
    keep = [c for c in table.column_names if not c.startswith(_HIDDEN)]
    table = table.select(keep)
    index = sorted(range(len(parts)), key=lambda i: (parts[i], order[i] if order else i))
    table = table.take(pa.array(index, pa.int64())) if index else table
    return table.append_column(PART, pa.array([parts[i] for i in index], pa.int32()))


# ---- DataFrame ---------------------------------------------------------------

_REAL_DATAFRAME = {"sample", "sampleBy", "randomSplit", "pivot", "unpivot", "melt", "crossJoin", "intersect", "intersectAll", "subtract",
                   "exceptAll", "cube", "rollup", "observe", "checkpoint", "localCheckpoint", "withWatermark", "writeStream", "mapInPandas",
                   "mapInArrow", "foreach", "foreachPartition", "hint", "repartitionByRange", "sortWithinPartitions", "approxQuantile",
                   "corr", "cov", "crosstab", "freqItems", "stat", "toJSON", "writeTo", "mergeInto", "dropDuplicatesWithinWatermark",
                   "inputFiles", "sameSemantics", "semanticHash", "isStreaming", "tail", "toLocalIterator", "pandas_api", "to_koalas",
                   "summary", "describe", "groupingSets", "lateralJoin", "asTable", "scalar", "exists", "metadataColumn", "transpose"}


class DataFrame:
    def __init__(self, session, table, partitions: int, plan):
        self.sparkSession = session
        self._t = table
        self._n = max(1, partitions)
        self._plan = plan
        self._id = next(_ids)
        self._broadcast = False

    def _new(self, table, partitions, plan):
        return DataFrame(self.sparkSession, table, partitions, plan)

    # ---- what it is
    @property
    def columns(self) -> list:
        return _user_cols(self._t)

    @property
    def schema(self):
        fields = []
        for c in self.columns:
            fields.append(T.StructField(c, T._arrow_to_spark(self._t.schema.field(c).type), True))
        return T.StructType(fields)

    @property
    def dtypes(self) -> list:
        return [(f.name, f.dataType.simpleString()) for f in self.schema.fields]

    def printSchema(self, level=None):
        lines = ["root"]
        for f in self.schema.fields:
            name = f.dataType.typeName() if not isinstance(f.dataType, T.DecimalType) else f.dataType.simpleString()
            lines.append(f" |-- {f.name}: {name} (nullable = {'true' if f.nullable else 'false'})")
        print("\n".join(lines) + "\n")

    @property
    def rdd(self):
        rows = self._rows()
        parts = self._t.column(PART).to_pylist()
        grouped = [[] for _ in range(self._n)]
        for p, row in zip(parts, rows):
            grouped[p].append(row)
        return RDD(grouped, self.sparkSession.sparkContext)

    @property
    def write(self):
        return DataFrameWriter(self)

    @property
    def na(self):
        return DataFrameNaFunctions(self)

    @property
    def storageLevel(self):
        return StorageLevel.MEMORY_AND_DISK if getattr(self, "_cached", False) else StorageLevel.NONE

    @property
    def is_cached(self):
        return getattr(self, "_cached", False)

    def __getitem__(self, item):
        if isinstance(item, str):
            if item != "*" and _Ctx._match(item, self.columns) is None:
                raise _unresolved(item, self.columns)
            return _ref(item, self._id)
        if isinstance(item, Column):
            return self.filter(item)
        if isinstance(item, (list, tuple)):
            return self.select(*item)
        if isinstance(item, int):
            return _ref(self.columns[item], self._id)
        raise PySparkTypeError(f"[NOT_COLUMN_OR_INT_OR_LIST_OR_STR] Unexpected key {item!r}.")

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name in _REAL_DATAFRAME:
            raise AttributeError(not_included(f"`DataFrame.{name}`"))
        if name in self.columns:
            return _ref(name, self._id)
        raise AttributeError(f"'DataFrame' object has no attribute '{name}'")

    def __repr__(self):
        return "DataFrame[" + ", ".join(f"{n}: {t}" for n, t in self.dtypes) + "]"

    # ---- running SQL over this DataFrame
    def _items(self, cols):
        out = []
        for c in cols:
            if isinstance(c, (list, tuple)):
                out += self._items(c)
                continue
            col = _as_col(c) if isinstance(c, (str, Column)) else None
            if col is None:
                raise PySparkTypeError(f"[NOT_COLUMN_OR_STR] Argument `col` should be a Column or str, got {type(c).__name__}: {c!r}.")
            if getattr(col, "_star", 0) != 0 and col._name == "*":
                out += [_ref(n, self._id) for n in self.columns]
            else:
                out.append(col)
        return out

    def _project(self, cols, plan_text):
        """A narrow step: every row stays in its partition."""
        if any(c._agg for c in cols):
            return self._aggregate([], cols, global_agg=True)
        if any(c._win for c in cols):
            return self._window_project(cols, plan_text)
        table = _prepare(self._t, cols, self._id)
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            sql = ", ".join(f"{c._render(ctx)} AS {_q('c' + str(i))}" for i, c in enumerate(cols))
            got = w.run(f"SELECT {sql}{', ' if sql else ''}{_q(PART)} FROM {w.name} ORDER BY {_q(ROW)}")
        got = got.rename_columns([c._name for c in cols] + [PART])
        return self._new(got, self._n, (plan_text, [self._plan]))

    def _window_project(self, cols, plan_text):
        table = _prepare(self._t, cols, self._id)
        win = next(c for c in cols if c._win)
        keys = getattr(win, "_window_keys", None) or []
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            sql = ", ".join(f"{c._render(ctx)} AS {_q('c' + str(i))}" for i, c in enumerate(cols))
            key_sql = "".join(f", {k._render(ctx)} AS {_q(_HIDDEN + 'k' + str(i))}" for i, k in enumerate(keys))
            got = w.run(f"SELECT {sql}{key_sql}, {_q(ROW)} FROM {w.name} ORDER BY {_q(ROW)}")
        n = len(cols)
        key_arrays = [got.column(n + i).to_pylist() for i in range(len(keys))]
        key_kinds = [_kind(got.schema.field(n + i).type) for i in range(len(keys))]
        rows = got.column(ROW).to_pylist()
        result = got.select(list(range(n))).rename_columns([c._name for c in cols])
        if keys:
            count = self.sparkSession._shuffle_partitions()
            parts = _hash_parts(key_arrays, key_kinds, count)
            parts, count = _aqe(self.sparkSession, result, parts, count)
        else:
            parts, count = [0] * result.num_rows, 1
        names = ", ".join(k._name for k in keys)
        exchange = f"Exchange hashpartitioning({names}, {self.sparkSession._shuffle_partitions()}), ENSURE_REQUIREMENTS" if keys else "Exchange SinglePartition, ENSURE_REQUIREMENTS"
        plan = (plan_text, [("Window [" + win._name + "]", [("Sort", [(exchange, [self._plan])])])])
        return self._new(_with_parts(result, parts, rows), count, plan)

    def _aggregate(self, keys, aggs, global_agg=False):
        items = list(keys) + list(aggs)
        table = _prepare(self._t, items, self._id)
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            sql = ", ".join(f"{c._render(ctx)} AS {_q('c' + str(i))}" for i, c in enumerate(items))
            group = (" GROUP BY " + ", ".join(str(i + 1) for i in range(len(keys)))) if keys else ""
            got = w.run(f"SELECT {sql}, min({_q(ROW)}) AS {_q(ROW)} FROM {w.name}{group} ORDER BY {_q(ROW)} NULLS LAST")
        n = len(items)
        order = got.column(ROW).to_pylist()
        result = got.select(list(range(n))).rename_columns([c._name for c in items])
        if keys:
            count = self.sparkSession._shuffle_partitions()
            parts = _hash_parts([result.column(i).to_pylist() for i in range(len(keys))],
                                [_kind(result.schema.field(i).type) for i in range(len(keys))], count)
            parts, count = _aqe(self.sparkSession, result, parts, count)
        else:
            parts, count = [0] * result.num_rows, 1
        names = ", ".join(k._name for k in keys)
        funcs = ", ".join(a._name for a in aggs)
        exchange = (f"Exchange hashpartitioning({names}, {self.sparkSession._shuffle_partitions()}), ENSURE_REQUIREMENTS" if keys
                    else "Exchange SinglePartition, ENSURE_REQUIREMENTS")
        plan = (f"HashAggregate(keys=[{names}], functions=[{funcs}])",
                [(exchange, [(f"HashAggregate(keys=[{names}], functions=[{', '.join('partial_' + a._name for a in aggs)}])", [self._plan])])])
        return self._new(_with_parts(result, parts, order), count, plan)

    # ---- transformations
    def select(self, *cols):
        items = self._items(cols)
        return self._project(items, "Project [" + ", ".join(c._name for c in items) + "]")

    def selectExpr(self, *exprs):
        from pyspark.sql.functions import expr
        if len(exprs) == 1 and isinstance(exprs[0], (list, tuple)):
            exprs = exprs[0]
        return self.select(*[expr(e) for e in exprs])

    def withColumn(self, colName: str, col):
        if not isinstance(col, Column):
            raise PySparkTypeError(f"[NOT_COLUMN] Argument `col` should be a Column, got {type(col).__name__}. Wrap a fixed value in F.lit(...).", "NOT_COLUMN")
        return self.withColumns({colName: col})

    def withColumns(self, *colsMap):
        mapping = colsMap[0] if colsMap else {}
        items, done = [], set()
        for c in self.columns:
            match = next((k for k in mapping if k.lower() == c.lower()), None)
            if match is not None:
                items.append(mapping[match].alias(c if match.lower() == c.lower() and match == c else match))
                done.add(match)
            else:
                items.append(_ref(c, self._id))
        for k, v in mapping.items():
            if k not in done:
                if not isinstance(v, Column):
                    raise PySparkTypeError(f"[NOT_COLUMN] The value for `{k}` should be a Column. Wrap a fixed value in F.lit(...).", "NOT_COLUMN")
                items.append(v.alias(k))
        return self._project(items, "Project [" + ", ".join(c._name for c in items) + "]")

    def withColumnRenamed(self, existing: str, new: str):
        if _Ctx._match(existing, self.columns) is None:
            return self
        items = [_ref(c, self._id).alias(new) if c.lower() == existing.lower() else _ref(c, self._id) for c in self.columns]
        return self._project(items, "Project [" + ", ".join(c._name for c in items) + "]")

    def withColumnsRenamed(self, colsMap: dict):
        out = self
        for k, v in colsMap.items():
            out = out.withColumnRenamed(k, v)
        return out

    def toDF(self, *cols):
        if len(cols) != len(self.columns):
            raise AnalysisException(f"[LENGTH_SHOULD_BE_THE_SAME] toDF got {len(cols)} names for {len(self.columns)} columns.")
        return self.select(*[_ref(c, self._id).alias(n) for c, n in zip(self.columns, cols)])

    def drop(self, *cols):
        names = set()
        for c in cols:
            names.add((c if isinstance(c, str) else c._name).lower())
        keep = [_ref(c, self._id) for c in self.columns if c.lower() not in names]
        return self._project(keep, "Project [" + ", ".join(c._name for c in keep) + "]")

    def filter(self, condition):
        if isinstance(condition, str):
            from pyspark.sql.functions import expr
            condition = expr(condition)
        if not isinstance(condition, Column):
            raise PySparkTypeError(f"[NOT_COLUMN_OR_STR] Argument `condition` should be a Column or str, got {type(condition).__name__}.")
        table = _prepare(self._t, [condition], self._id)
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            keep = ", ".join(_q(c) for c in _user_cols(w.table))
            got = w.run(f"SELECT {keep}{', ' if keep else ''}{_q(PART)} FROM {w.name} WHERE {condition._render(ctx)} ORDER BY {_q(ROW)}")
        return self._new(got, self._n, (f"Filter {condition._name}", [self._plan]))

    where = filter

    def groupBy(self, *cols):
        if len(cols) == 1 and isinstance(cols[0], (list, tuple)):
            cols = cols[0]
        return GroupedData(self, [_as_col(c) for c in cols])

    groupby = groupBy

    def agg(self, *exprs):
        return self.groupBy().agg(*exprs)

    def _sort_cols(self, cols, ascending):
        cols = self._items(cols)
        if isinstance(ascending, (list, tuple)):
            if len(ascending) != len(cols):
                raise PySparkValueError("[INVALID_ARGUMENT] ascending should have one value for each column.")
            cols = [c._sorted(bool(a), bool(a)) if c._sort is None else c for c, a in zip(cols, ascending)]
        elif ascending is not None and not ascending:
            cols = [c._sorted(False, False) if c._sort is None else c for c in cols]
        return cols

    def orderBy(self, *cols, ascending=None, **kwargs):
        if len(cols) == 1 and isinstance(cols[0], (list, tuple)):
            cols = cols[0]
        cols = self._sort_cols(cols, ascending)
        table = _prepare(self._t, cols, self._id)
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            order = []
            for c in cols:
                asc, nulls_first = c._sort if c._sort else (True, True)
                order.append(f"{c._render(ctx)} {'ASC' if asc else 'DESC'} NULLS {'FIRST' if nulls_first else 'LAST'}")
            keep = ", ".join(_q(c) for c in _user_cols(w.table))
            got = w.run(f"SELECT {keep} FROM {w.name} ORDER BY {', '.join(order + [_q(ROW)])}")
        count = self.sparkSession._shuffle_partitions()
        n = got.num_rows
        parts = [min(count - 1, (i * count) // max(1, n)) for i in range(n)]
        parts, count = _aqe(self.sparkSession, got, parts, count)
        shown = ", ".join(f"{c._name} {'ASC' if (c._sort or (True,))[0] else 'DESC'} NULLS {'FIRST' if (c._sort or (True, True))[1] else 'LAST'}" for c in cols)
        plan = (f"Sort [{shown}], true", [(f"Exchange rangepartitioning({shown}, {self.sparkSession._shuffle_partitions()}), ENSURE_REQUIREMENTS", [self._plan])])
        return self._new(_with_parts(got, parts), count, plan)

    sort = orderBy

    def sortWithinPartitions(self, *cols, ascending=None):
        cols = self._sort_cols(cols, ascending)
        table = _prepare(self._t, cols, self._id)
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            order = [_q(PART)]
            for c in cols:
                asc, nulls_first = c._sort if c._sort else (True, True)
                order.append(f"{c._render(ctx)} {'ASC' if asc else 'DESC'} NULLS {'FIRST' if nulls_first else 'LAST'}")
            keep = ", ".join(_q(c) for c in _user_cols(w.table))
            got = w.run(f"SELECT {keep}, {_q(PART)} FROM {w.name} ORDER BY {', '.join(order + [_q(ROW)])}")
        return self._new(got, self._n, ("Sort", [self._plan]))

    def limit(self, num: int):
        got = self._t.slice(0, max(0, int(num))).drop_columns([PART])
        return self._new(_with_parts(got, [0] * got.num_rows), 1, (f"CollectLimit {num}", [self._plan]))

    def distinct(self):
        return self.dropDuplicates()

    def dropDuplicates(self, subset=None):
        if subset is not None and not isinstance(subset, (list, tuple)):
            raise PySparkTypeError("[NOT_LIST_OR_TUPLE] Argument `subset` should be a list or tuple of column names.")
        keys = [_ref(c, self._id) for c in (subset or self.columns)]
        with _Work(self._t) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            part = ", ".join(k._render(ctx) for k in keys)
            keep = ", ".join(_q(c) for c in _user_cols(w.table))
            got = w.run(f"SELECT {keep}, {_q(ROW)} FROM {w.name} QUALIFY row_number() OVER (PARTITION BY {part} ORDER BY {_q(ROW)}) = 1 ORDER BY {_q(ROW)}")
            key_got = w.run(f"SELECT {part} FROM {w.name} QUALIFY row_number() OVER (PARTITION BY {part} ORDER BY {_q(ROW)}) = 1 ORDER BY {_q(ROW)}")
        order = got.column(ROW).to_pylist()
        result = got.drop_columns([ROW])
        count = self.sparkSession._shuffle_partitions()
        parts = _hash_parts([key_got.column(i).to_pylist() for i in range(key_got.num_columns)],
                            [_kind(key_got.schema.field(i).type) for i in range(key_got.num_columns)], count)
        parts, count = _aqe(self.sparkSession, result, parts, count)
        names = ", ".join(k._name for k in keys)
        plan = (f"HashAggregate(keys=[{names}], functions=[])", [(f"Exchange hashpartitioning({names}, {self.sparkSession._shuffle_partitions()}), ENSURE_REQUIREMENTS", [self._plan])])
        return self._new(_with_parts(result, parts, order), count, plan)

    drop_duplicates = dropDuplicates

    def repartition(self, numPartitions=None, *cols):
        if isinstance(numPartitions, (str, Column)):
            cols, numPartitions = (numPartitions, *cols), None
        if numPartitions is not None and (not isinstance(numPartitions, int) or numPartitions < 1):
            raise PySparkValueError(f"[VALUE_NOT_POSITIVE] Value for `numPartitions` must be positive, got {numPartitions!r}.")
        if not cols:
            count = numPartitions or self.sparkSession._shuffle_partitions()
            sizes = [0] * self._n
            for p in self._t.column(PART).to_pylist():
                sizes[p] += 1
            parts = []
            for pid, m in enumerate(sizes):
                position = _hashing.XORShiftRandom(pid).next_int(count)
                for _ in range(m):
                    position += 1
                    parts.append(position % count)
            plan = (f"Exchange RoundRobinPartitioning({count}), REPARTITION_BY_NUM", [self._plan])
            return self._new(_with_parts(self._t, parts), count, plan)
        keys = self._items(cols)
        table = _prepare(self._t, keys, self._id)
        with _Work(table) as w:
            ctx = _Ctx(w, _user_cols(w.table), self._id)
            got = w.run(f"SELECT {', '.join(k._render(ctx) for k in keys)} FROM {w.name} ORDER BY {_q(ROW)}")
        count = numPartitions or self.sparkSession._shuffle_partitions()
        parts = _hash_parts([got.column(i).to_pylist() for i in range(got.num_columns)],
                            [_kind(got.schema.field(i).type) for i in range(got.num_columns)], count)
        mode = "REPARTITION_BY_NUM"
        if numPartitions is None:
            parts, count = _aqe(self.sparkSession, self._t, parts, count)
            mode = "REPARTITION_BY_COL"
        plan = (f"Exchange hashpartitioning({', '.join(k._name for k in keys)}, {numPartitions or self.sparkSession._shuffle_partitions()}), {mode}", [self._plan])
        return self._new(_with_parts(self._t, parts), count, plan)

    def coalesce(self, numPartitions: int):
        if numPartitions >= self._n:
            return self._new(self._t, self._n, (f"Coalesce {numPartitions}", [self._plan]))
        mapping = {}
        for new, (start, end) in enumerate(_positions(self._n, numPartitions)):
            for old in range(start, end):
                mapping[old] = new
        parts = [mapping[p] for p in self._t.column(PART).to_pylist()]
        return self._new(_with_parts(self._t, parts), numPartitions, (f"Coalesce {numPartitions}", [self._plan]))

    def union(self, other):
        if len(other.columns) != len(self.columns):
            raise AnalysisException(f"[NUM_COLUMNS_MISMATCH] UNION can only be performed on inputs with the same number of columns, "
                                    f"but the first input has {len(self.columns)} columns and the second input has {len(other.columns)} columns. SQLSTATE: 42826")
        right = other._t.drop_columns([PART]).rename_columns(self.columns)
        left = self._t.drop_columns([PART])
        try:
            right = right.cast(left.schema)
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError, pa.ArrowTypeError):
            with _Work(left) as w:
                name = w.add(right)
                got = w.run(f"SELECT * FROM (SELECT {', '.join(_q(c) for c in self.columns)} FROM {w.name} UNION ALL BY NAME SELECT {', '.join(_q(c) for c in self.columns)} FROM {name}) LIMIT 0")
            left, right = left.cast(got.schema), right.cast(got.schema)
        table = pa.concat_tables([left, right])
        parts = self._t.column(PART).to_pylist() + [p + self._n for p in other._t.column(PART).to_pylist()]
        return self._new(table.append_column(PART, pa.array(parts, pa.int32())), self._n + other._n, ("Union", [self._plan, other._plan]))

    unionAll = union

    def unionByName(self, other, allowMissingColumns: bool = False):
        missing = [c for c in self.columns if c not in other.columns]
        extra = [c for c in other.columns if c not in self.columns]
        if (missing or extra) and not allowMissingColumns:
            name = (missing or extra)[0]
            raise AnalysisException(f"[NUM_COLUMNS_MISMATCH] Cannot resolve column name `{name}` in both inputs of unionByName. "
                                    "Pass allowMissingColumns=True to fill the missing columns with nulls. SQLSTATE: 42826")
        from pyspark.sql.functions import lit
        left = self
        for c in extra:
            left = left.withColumn(c, lit(None))
        right = other
        for c in missing:
            right = right.withColumn(c, lit(None))
        return left.union(right.select(*left.columns))

    def join(self, other, on=None, how=None):
        if not isinstance(other, DataFrame):
            raise PySparkTypeError(f"[NOT_DATAFRAME] Argument `other` should be a DataFrame, got {type(other).__name__}.")
        how = (how or "inner").lower().replace("_", "")
        kinds = {"inner": "INNER", "left": "LEFT", "leftouter": "LEFT", "right": "RIGHT", "rightouter": "RIGHT",
                 "full": "FULL", "outer": "FULL", "fullouter": "FULL", "cross": "CROSS",
                 "leftsemi": "SEMI", "semi": "SEMI", "leftanti": "ANTI", "anti": "ANTI"}
        if how not in kinds:
            raise PySparkValueError(f"[UNSUPPORTED_JOIN_TYPE] Unsupported join type '{how}'. Supported join types include: inner, left, right, full, "
                                    "left_semi, left_anti, cross.")
        kind = kinds[how]
        if isinstance(on, str):
            on = [on]
        using = None
        if isinstance(on, (list, tuple)) and on and all(isinstance(x, str) for x in on):
            using = list(on)
            for side, df in (("left", self), ("right", other)):
                for k in using:
                    if _Ctx._match(k, df.columns) is None:
                        raise AnalysisException(f"[UNRESOLVED_USING_COLUMN_FOR_JOIN] USING column `{k}` cannot be resolved on the {side} side of the join. "
                                                f"The {side}-side columns: [{', '.join(f'`{c}`' for c in df.columns)}]. SQLSTATE: 42703")
        elif isinstance(on, (list, tuple)) and on:
            cond = on[0]
            for c in on[1:]:
                cond = cond & c
            on = cond
        if using is None and isinstance(on, Column) and kind not in ("SEMI", "ANTI"):
            clash = [c for c in self.columns if _Ctx._match(c, other.columns)]
            if clash:
                raise AnalysisException(not_included(f"two columns with the same name after a join (`{clash[0]}` is on both sides). "
                                                     f"Join on the name with on=\"{clash[0]}\", or rename one side first with withColumnRenamed"))
        if on is None and kind != "CROSS":
            kind = "CROSS"
        right_broadcast = other._broadcast or getattr(other, "_small", False)
        with _Work(self._t) as w:
            rname = w.add(other._t)
            sides = ((self._id, self.columns), (other._id, other.columns))
            ctx = _Ctx(w, self.columns + other.columns, self._id, sides=sides)
            if using:
                lk = [_Ctx._match(k, self.columns) for k in using]
                rk = [_Ctx._match(k, other.columns) for k in using]
                cond_sql = " AND ".join(f"l.{_q(a)} = r.{_q(b)}" for a, b in zip(lk, rk))
                if kind == "RIGHT":
                    key_sql = [f"r.{_q(b)} AS {_q(a)}" for a, b in zip(lk, rk)]
                elif kind == "FULL":
                    key_sql = [f"COALESCE(l.{_q(a)}, r.{_q(b)}) AS {_q(a)}" for a, b in zip(lk, rk)]
                else:
                    key_sql = [f"l.{_q(a)} AS {_q(a)}" for a in lk]
                cols_sql = key_sql + [f"l.{_q(c)}" for c in self.columns if c not in lk] + \
                    ([f"r.{_q(c)}" for c in other.columns if c not in rk] if kind not in ("SEMI", "ANTI") else [])
                names = lk + [c for c in self.columns if c not in lk] + ([c for c in other.columns if c not in rk] if kind not in ("SEMI", "ANTI") else [])
                keys_shown = ", ".join(lk)
            else:
                cond_sql = on._render(ctx) if isinstance(on, Column) else "TRUE"
                cols_sql = [f"l.{_q(c)}" for c in self.columns] + ([f"r.{_q(c)}" for c in other.columns] if kind not in ("SEMI", "ANTI") else [])
                names = list(self.columns) + (list(other.columns) if kind not in ("SEMI", "ANTI") else [])
                keys_shown = on._name if isinstance(on, Column) else ""
            select = ", ".join(cols_sql)
            if kind == "SEMI":
                sql = f"SELECT {select}, l.{_q(ROW)} AS lr, l.{_q(PART)} AS lp FROM {w.name} l WHERE EXISTS (SELECT 1 FROM {rname} r WHERE {cond_sql}) ORDER BY lr"
            elif kind == "ANTI":
                sql = f"SELECT {select}, l.{_q(ROW)} AS lr, l.{_q(PART)} AS lp FROM {w.name} l WHERE NOT EXISTS (SELECT 1 FROM {rname} r WHERE {cond_sql}) ORDER BY lr"
            elif kind == "CROSS":
                sql = f"SELECT {select}, l.{_q(ROW)} AS lr, l.{_q(PART)} AS lp FROM {w.name} l CROSS JOIN {rname} r ORDER BY lr, r.{_q(ROW)}"
            else:
                sql = (f"SELECT {select}, l.{_q(ROW)} AS lr, l.{_q(PART)} AS lp FROM {w.name} l {kind} JOIN {rname} r ON {cond_sql} "
                       f"ORDER BY lr NULLS LAST, r.{_q(ROW)} NULLS LAST")
            got = w.run(sql, self.columns + other.columns)
        n = len(names)
        result = got.select(list(range(n))).rename_columns(names)
        left_parts = got.column("lp").to_pylist()
        if right_broadcast and kind in ("INNER", "LEFT", "SEMI", "ANTI"):
            parts, count = left_parts, self._n
            plan = (f"BroadcastHashJoin [{keys_shown}], {kind.title()}, BuildRight", [self._plan, ("BroadcastExchange HashedRelationBroadcastMode", [other._plan])])
        else:
            count = self.sparkSession._shuffle_partitions()
            if using:
                key_cols = [result.column(i).to_pylist() for i in range(len(using))]
                parts = _hash_parts(key_cols, [_kind(result.schema.field(i).type) for i in range(len(using))], count)
            else:
                parts = [0] * result.num_rows
            parts, count = _aqe(self.sparkSession, result, parts, count)
            ex = f"Exchange hashpartitioning({keys_shown}, {self.sparkSession._shuffle_partitions()}), ENSURE_REQUIREMENTS"
            plan = (f"SortMergeJoin [{keys_shown}], {kind.title()}", [("Sort", [(ex, [self._plan])]), ("Sort", [(ex, [other._plan])])])
        return self._new(_with_parts(result, parts), count, plan)

    def crossJoin(self, other):
        return self.join(other, how="cross")

    def fillna(self, value, subset=None):
        return DataFrameNaFunctions(self).fill(value, subset)

    def dropna(self, how="any", thresh=None, subset=None):
        return DataFrameNaFunctions(self).drop(how, thresh, subset)

    def alias(self, alias):
        raise AttributeError(not_included("`DataFrame.alias` (it is used for self-joins). Rename the columns of one side with withColumnRenamed instead"))

    def transform(self, func, *args, **kwargs):
        result = func(self, *args, **kwargs)
        if not isinstance(result, DataFrame):
            raise PySparkTypeError(f"[NOT_DATAFRAME] The function passed to transform should return a DataFrame, got {type(result).__name__}.")
        return result

    def cache(self):
        self._cached = True
        return self

    def persist(self, storageLevel=None):
        return self.cache()

    def unpersist(self, blocking: bool = False):
        self._cached = False
        return self

    def createOrReplaceTempView(self, name: str):
        self.sparkSession._views[name.lower()] = self

    def createTempView(self, name: str):
        if name.lower() in self.sparkSession._views:
            raise AnalysisException(f"[TEMP_TABLE_OR_VIEW_ALREADY_EXISTS] Cannot create the temporary view `{name}` because it already exists. "
                                    "Use createOrReplaceTempView to replace it. SQLSTATE: 42P07")
        self.createOrReplaceTempView(name)

    createOrReplaceGlobalTempView = createOrReplaceTempView

    def explain(self, extended=None, mode=None):
        lines = []

        def walk(node, prefix, child_prefix):
            text, children = node
            lines.append(prefix + text)
            for i, child in enumerate(children):
                last = i == len(children) - 1
                walk(child, child_prefix + ("+- " if last else ":- "), child_prefix + ("   " if last else ":  "))

        has_exchange = []

        def find(node):
            if node[0].startswith(("Exchange", "BroadcastExchange")):
                has_exchange.append(1)
            for child in node[1]:
                find(child)
        find(self._plan)
        if has_exchange:
            lines.append("AdaptiveSparkPlan isFinalPlan=false")
            walk(self._plan, "+- ", "   ")
        else:
            walk(self._plan, "", "")
        print("== Physical Plan ==\n" + "\n".join(lines) + "\n")

    # ---- actions
    def _rows(self):
        cols = self.columns
        data = self._t.select(cols).to_pylist() if cols else [{} for _ in range(self._t.num_rows)]
        return [Row._make(cols, [r[c] for c in cols]) for r in data]

    def collect(self) -> list:
        return self._rows()

    def count(self) -> int:
        return self._t.num_rows

    def isEmpty(self) -> bool:
        return self._t.num_rows == 0

    def take(self, num: int) -> list:
        return self.limit(num)._rows()

    def head(self, n=None):
        if n is None:
            rows = self.take(1)
            return rows[0] if rows else None
        return self.take(n)

    def first(self):
        return self.head()

    def toPandas(self):
        return self._t.select(self.columns).to_pandas()

    def toArrow(self):
        return self._t.select(self.columns)

    def show(self, n: int = 20, truncate=True, vertical: bool = False):
        print(self._show_string(n, truncate, vertical))

    def _show_string(self, n=20, truncate=True, vertical=False):
        width = 20 if truncate is True else (0 if truncate is False else int(truncate))
        rows = self.take(n + 1)
        more = len(rows) > n
        rows = rows[:n]
        header = self.columns

        def cut(text):
            if width > 0 and len(text) > width:
                return text[:width] if width < 4 else text[:width - 3] + "..."
            return text
        cells = [[cut(_cell(v)) for v in r] for r in rows]
        if vertical:
            out = []
            hw = max([len(h) for h in header] or [0])
            for i, r in enumerate(cells):
                out.append(f"-RECORD {i}" + "-" * 10)
                out += [f" {h.ljust(hw)} | {v}" for h, v in zip(header, r)]
            if not cells:
                out.append("(0 rows)")
            return "\n".join(out)
        widths = [max(3, len(h), *(len(r[i]) for r in cells)) for i, h in enumerate(header)]
        sep = "+" + "+".join("-" * w for w in widths) + "+"
        pad = (lambda s, w: s.rjust(w)) if width > 0 else (lambda s, w: s.ljust(w))
        out = [sep, "|" + "|".join(pad(h, w) for h, w in zip(header, widths)) + "|", sep]
        out += ["|" + "|".join(pad(c, w) for c, w in zip(r, widths)) + "|" for r in cells]
        out.append(sep)
        if more:
            out.append(f"only showing top {n} row{'s' if n != 1 else ''}")
        else:
            out.append("")
        return "\n".join(out)


class GroupedData:
    def __init__(self, df, keys):
        self._df, self._keys = df, keys

    def agg(self, *exprs):
        if len(exprs) == 1 and isinstance(exprs[0], dict):
            from pyspark.sql import functions as F
            names = {"avg": F.avg, "mean": F.avg, "sum": F.sum, "count": F.count, "min": F.min, "max": F.max, "first": F.first,
                     "last": F.last, "stddev": F.stddev, "countDistinct": F.countDistinct}
            out = []
            for col, fn in exprs[0].items():
                if fn not in names:
                    raise AnalysisException(not_included(f"the aggregate '{fn}' in agg({{...}})"))
                out.append(names[fn](col))
            exprs = out
        if not exprs:
            raise PySparkValueError("[CANNOT_BE_EMPTY] At least one aggregate expression is needed, for example F.sum(\"amount\").")
        for e in exprs:
            if not isinstance(e, Column):
                raise PySparkTypeError(f"[NOT_COLUMN] agg() takes Columns such as F.sum(\"amount\"), got {type(e).__name__}: {e!r}.")
        return self._df._aggregate(self._keys, list(exprs))

    def count(self):
        from pyspark.sql import functions as F
        return self.agg(F.count(F.lit(1)).alias("count"))

    def _each(self, fn, cols):
        from pyspark.sql import functions as F
        if not cols:
            cols = [c for c, t in self._df.dtypes if t in ("bigint", "int", "double", "float", "smallint", "tinyint") or t.startswith("decimal")]
        return self.agg(*[getattr(F, fn)(c) for c in cols])

    def sum(self, *cols): return self._each("sum", cols)
    def avg(self, *cols): return self._each("avg", cols)
    mean = avg
    def min(self, *cols): return self._each("min", cols)
    def max(self, *cols): return self._each("max", cols)

    def pivot(self, *args, **kwargs):
        raise AttributeError(not_included("`GroupedData.pivot`"))

    def applyInPandas(self, *args, **kwargs):
        raise AttributeError(not_included("`GroupedData.applyInPandas`"))


class DataFrameNaFunctions:
    def __init__(self, df):
        self._df = df

    def fill(self, value, subset=None):
        from pyspark.sql import functions as F
        if isinstance(subset, str):
            subset = [subset]
        mapping = value if isinstance(value, dict) else None
        items = []
        for name, kind in self._df.dtypes:
            target = None
            if mapping is not None:
                target = mapping.get(name, None) if name in mapping else None
                use = name in mapping
            else:
                use = subset is None or name in subset
                target = value
                numeric = kind in ("bigint", "int", "double", "float", "smallint", "tinyint") or kind.startswith("decimal")
                if isinstance(value, bool):
                    use = use and kind == "boolean"
                elif isinstance(value, (int, float)):
                    use = use and numeric
                elif isinstance(value, str):
                    use = use and kind == "string"
            col = _ref(name, self._df._id)
            if use and target is not None:
                filled = F.coalesce(col, F.lit(target))
                if kind in ("bigint", "int") and isinstance(target, float):
                    filled = F.coalesce(col, F.lit(int(target)))
                items.append(filled.cast(kind).alias(name))
            else:
                items.append(col)
        return self._df._project(items, "Project [" + ", ".join(c._name for c in items) + "]")

    def drop(self, how="any", thresh=None, subset=None):
        if isinstance(subset, str):
            subset = [subset]
        cols = subset or self._df.columns
        from pyspark.sql import functions as F
        nonnull = None
        for c in cols:
            term = F.when(_ref(c, self._df._id).isNotNull(), 1).otherwise(0)
            nonnull = term if nonnull is None else nonnull + term
        if thresh is None:
            thresh = len(cols) if how == "any" else 1
        return self._df.filter(nonnull >= thresh)


# ---- RDD ---------------------------------------------------------------------

class RDD:
    """Just enough of an RDD to look at partitions: df.rdd.getNumPartitions() and df.rdd.glom().map(len).collect()."""

    def __init__(self, partitions, context=None):
        self._parts = [list(p) for p in partitions]
        self.context = context

    def getNumPartitions(self) -> int:
        return len(self._parts)

    def glom(self):
        return RDD([[p] for p in self._parts], self.context)

    def map(self, f, preservesPartitioning=False):
        return RDD([[f(x) for x in p] for p in self._parts], self.context)

    def filter(self, f):
        return RDD([[x for x in p if f(x)] for p in self._parts], self.context)

    def flatMap(self, f, preservesPartitioning=False):
        return RDD([[y for x in p for y in f(x)] for p in self._parts], self.context)

    def mapPartitions(self, f, preservesPartitioning=False):
        return RDD([list(f(iter(p))) for p in self._parts], self.context)

    def mapPartitionsWithIndex(self, f, preservesPartitioning=False):
        return RDD([list(f(i, iter(p))) for i, p in enumerate(self._parts)], self.context)

    def collect(self) -> list:
        return [x for p in self._parts for x in p]

    def count(self) -> int:
        return sum(len(p) for p in self._parts)

    def take(self, num: int) -> list:
        return self.collect()[:num]

    def first(self):
        items = self.take(1)
        if not items:
            raise PySparkValueError("[CANNOT_BE_EMPTY] RDD is empty")
        return items[0]

    def sum(self):
        return sum(self.collect())

    def max(self):
        return max(self.collect())

    def min(self):
        return min(self.collect())

    def foreach(self, f):
        for x in self.collect():
            f(x)

    def toDF(self, schema=None):
        from pyspark.sql.session import SparkSession
        return SparkSession.active().createDataFrame(self.collect(), schema)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise AttributeError(not_included(f"`RDD.{name}`. In this course you use DataFrames; the RDD is only for looking at partitions"))


class StorageLevel:
    def __init__(self, useDisk, useMemory, useOffHeap, deserialized, replication=1):
        self.useDisk, self.useMemory, self.useOffHeap, self.deserialized, self.replication = useDisk, useMemory, useOffHeap, deserialized, replication

    def __repr__(self):
        return f"StorageLevel({self.useDisk}, {self.useMemory}, {self.useOffHeap}, {self.deserialized}, {self.replication})"


StorageLevel.NONE = StorageLevel(False, False, False, False)
StorageLevel.DISK_ONLY = StorageLevel(True, False, False, False)
StorageLevel.MEMORY_ONLY = StorageLevel(False, True, False, False)
StorageLevel.MEMORY_AND_DISK = StorageLevel(True, True, False, False)
StorageLevel.MEMORY_AND_DISK_DESER = StorageLevel(True, True, False, True)


# ---- creating DataFrames -----------------------------------------------------

_ACCEPT = {"bigint": (int,), "int": (int,), "smallint": (int,), "tinyint": (int,), "double": (float,), "float": (float,),
           "string": (str,), "boolean": (bool,), "date": (_dt.date,), "timestamp": (_dt.datetime,), "timestamp_ntz": (_dt.datetime,),
           "binary": (bytes, bytearray)}


def _infer(value):
    if isinstance(value, bool):
        return T.BooleanType()
    if isinstance(value, int):
        return T.LongType()
    if isinstance(value, float):
        return T.DoubleType()
    if isinstance(value, str):
        return T.StringType()
    if isinstance(value, _dt.datetime):
        return T.TimestampType()
    if isinstance(value, _dt.date):
        return T.DateType()
    if isinstance(value, _decimal.Decimal):
        return T.DecimalType(38, 18)
    if isinstance(value, (bytes, bytearray)):
        return T.BinaryType()
    if isinstance(value, (list, tuple)):
        inner = next((v for v in value if v is not None), None)
        return T.ArrayType(_infer(inner) if inner is not None else T.NullType())
    raise PySparkTypeError(not_included(f"columns holding {type(value).__name__} values"))


def _verify(name, data_type, value):
    if value is None:
        return
    kind = data_type.simpleString()
    if isinstance(data_type, T.DecimalType):
        ok = isinstance(value, _decimal.Decimal)
    elif isinstance(data_type, T.ArrayType):
        ok = isinstance(value, (list, tuple))
    else:
        accepted = _ACCEPT.get(kind)
        ok = accepted is None or (isinstance(value, accepted) and not (isinstance(value, bool) and kind != "boolean"))
    if not ok:
        raise PySparkTypeError(f"[FIELD_DATA_TYPE_UNACCEPTABLE_WITH_NAME] field {name}: {data_type!r} can not accept object {value!r} in type {type(value)}.",
                               "FIELD_DATA_TYPE_UNACCEPTABLE_WITH_NAME")


def _rows_to_table(data, schema):
    """Local rows (tuples, lists, dicts or Rows) and an optional schema, as an Arrow table."""
    names = None
    struct = None
    if isinstance(schema, str):
        struct = T.parse_ddl(schema)
    elif isinstance(schema, T.StructType):
        struct = schema
    elif isinstance(schema, (list, tuple)):
        names = list(schema)
    elif isinstance(schema, T.DataType):
        struct = T.StructType([T.StructField("value", schema)])
        data = [(v,) for v in data]
    elif schema is not None:
        raise PySparkTypeError(f"[NOT_LIST_OR_NONE_OR_STRUCT] Argument `schema` should be a list, a StructType or a string, got {type(schema).__name__}.")
    rows = []
    for item in data:
        if isinstance(item, Row) and hasattr(item, "__fields__"):
            if names is None and struct is None:
                names = list(item.__fields__)
            rows.append(list(item))
        elif isinstance(item, dict):
            if names is None and struct is None:
                names = sorted(item)
            keys = struct.names if struct is not None else names
            rows.append([item.get(k) for k in keys])
        elif isinstance(item, (list, tuple)):
            rows.append(list(item))
        else:
            if struct is not None and len(struct.fields) == 1:
                rows.append([item])
            else:
                raise PySparkTypeError(f"[CANNOT_INFER_SCHEMA_FOR_TYPE] Can not infer schema for type: `{type(item).__name__}`. "
                                       "Give each row as a tuple, for example [(1, 'a'), (2, 'b')].")
    width = len(struct.fields) if struct is not None else (len(names) if names is not None else (len(rows[0]) if rows else 0))
    for r in rows:
        if len(r) != width:
            raise PySparkValueError(f"[LENGTH_SHOULD_BE_THE_SAME] Every row should have {width} values, one for each column. A row has {len(r)}: {r!r}.")
    if struct is None:
        if not rows:
            raise PySparkValueError("[CANNOT_INFER_EMPTY_SCHEMA] Can not infer schema from an empty dataset. Pass a schema, for example \"order_id bigint, amount double\".")
        names = names or [f"_{i + 1}" for i in range(width)]
        fields = []
        for i, name in enumerate(names):
            found = None
            for r in rows:
                if r[i] is None:
                    continue
                t = _infer(r[i])
                if found is None:
                    found = t
                elif found != t and not isinstance(found, T.ArrayType):
                    raise PySparkTypeError(f"[CANNOT_MERGE_TYPE] Can not merge type `{type(found).__name__}` and `{type(t).__name__}` (in the column `{name}`). "
                                           "Write every value in a column the same way (5.0 for a double, not 5), or pass a schema.", "CANNOT_MERGE_TYPE")
            if found is None:
                raise PySparkValueError(f"[CANNOT_DETERMINE_TYPE] Some of types cannot be determined after inferring: the column `{name}` holds only None. Pass a schema.",
                                        "CANNOT_DETERMINE_TYPE")
            fields.append(T.StructField(name, found, True))
        struct = T.StructType(fields)
    arrays = []
    for i, field in enumerate(struct.fields):
        values = [r[i] for r in rows]
        for v in values:
            _verify(field.name, field.dataType, v)
        target = T._spark_to_arrow(field.dataType)
        if field.dataType.simpleString() == "date":
            values = [v.date() if isinstance(v, _dt.datetime) else v for v in values]
        arrays.append(pa.array(values, type=target))
    return pa.Table.from_arrays(arrays, names=[f.name for f in struct.fields]) if arrays else pa.table({})


# ---- files -------------------------------------------------------------------

_ESCAPE = set('"#%\'*/:=?\\\x7f{[]^') | {chr(i) for i in range(32)}


def _escape(text: str) -> str:
    return "".join(f"%{ord(ch):02X}" if ch in _ESCAPE else ch for ch in text)


def _unescape(text: str) -> str:
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), text)


def _partition_value(v) -> str:
    if v is None:
        return "__HIVE_DEFAULT_PARTITION__"
    return _escape(_cell(v))


def _infer_partition(values: list):
    """Spark's partition column type inference: int, bigint, double, date, timestamp, then string."""
    present = [v for v in values if v is not None]

    def all_ok(fn):
        try:
            for v in present:
                fn(v)
            return True
        except (ValueError, TypeError, OverflowError):
            return False

    if present and all_ok(lambda v: int(v) if re.fullmatch(r"-?\d+", v) else (_ for _ in ()).throw(ValueError())):
        big = any(not (-2**31 <= int(v) < 2**31) for v in present)
        return (pa.int64() if big else pa.int32()), [None if v is None else int(v) for v in values]
    if present and all_ok(lambda v: float(v) if re.fullmatch(r"-?\d+\.\d*(e-?\d+)?", v, re.I) else (_ for _ in ()).throw(ValueError())):
        return pa.float64(), [None if v is None else float(v) for v in values]
    if present and all_ok(lambda v: _dt.date.fromisoformat(v) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) else (_ for _ in ()).throw(ValueError())):
        return pa.date32(), [None if v is None else _dt.date.fromisoformat(v) for v in values]
    if present and all_ok(lambda v: _dt.datetime.fromisoformat(v) if re.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?", v) else (_ for _ in ()).throw(ValueError())):
        return pa.timestamp("us"), [None if v is None else _dt.datetime.fromisoformat(v) for v in values]
    return pa.string(), values


def _list_files(path: str, suffixes=None) -> list:
    path = _local(path)
    if os.path.isfile(path):
        return [path]
    if not os.path.isdir(path):
        raise AnalysisException(f"[PATH_NOT_FOUND] Path does not exist: file:{os.path.abspath(path)}. SQLSTATE: 42K03", "PATH_NOT_FOUND", "42K03")
    out = []
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if not d.startswith(("_", ".")) or "=" in d)
        for f in sorted(files):
            if f.startswith(("_", ".")) or f.endswith(".crc"):
                continue
            if suffixes and not f.endswith(suffixes) and "." in f and f.rsplit(".", 1)[1] in ("crc", "json", "csv", "parquet") and not f.endswith(suffixes):
                continue
            out.append(os.path.join(root, f))
    return out


def _local(path: str) -> str:
    return path[5:] if str(path).startswith("file:") else str(path)


def _plan_files(session, files: list) -> list:
    """Spark packs files into read partitions: sorted by size, each file costing its size plus 4 MB to open."""
    open_cost = _bytes(session.conf.get("spark.sql.files.openCostInBytes", "4194304"))
    max_bytes = _bytes(session.conf.get("spark.sql.files.maxPartitionBytes", "128MB"))
    sizes = {f: os.path.getsize(f) for f in files}
    total = sum(sizes[f] + open_cost for f in files)
    per_core = total / max(1, session.sparkContext.defaultParallelism)
    split = min(max_bytes, max(open_cost, per_core))
    ordered = sorted(files, key=lambda f: -sizes[f])
    parts, current, size = [], [], 0
    for f in ordered:
        if current and size + sizes[f] > split:
            parts.append(current)
            current, size = [], 0
        current.append(f)
        size += sizes[f] + open_cost
    if current:
        parts.append(current)
    return parts


class DataFrameReader:
    def __init__(self, session):
        self._session = session
        self._format = "parquet"
        self._options = {}
        self._schema = None

    def format(self, source: str):
        self._format = source.lower()
        return self

    def option(self, key, value):
        self._options[key.lower()] = value
        return self

    def options(self, **options):
        for k, v in options.items():
            self.option(k, v)
        return self

    def schema(self, schema):
        self._schema = T.parse_ddl(schema) if isinstance(schema, str) else schema
        return self

    def load(self, path=None, format=None, schema=None, **options):
        if format:
            self.format(format)
        if schema is not None:
            self.schema(schema)
        self.options(**options)
        if path is None:
            raise PySparkValueError("[CANNOT_BE_EMPTY] Give load() a path.")
        return {"parquet": self.parquet, "csv": self.csv, "json": self.json}.get(self._format, self._unknown)(path)

    def _unknown(self, path):
        raise AnalysisException(not_included(f"reading the format '{self._format}' (only parquet, csv and json)"))

    def table(self, tableName: str):
        return self._session.table(tableName)

    def _bool(self, key, default=False):
        value = self._options.get(key, default)
        return value if isinstance(value, bool) else str(value).lower() == "true"

    def _assemble(self, paths, reader, kind):
        files = []
        bases = []
        for p in paths:
            found = _list_files(p)
            files += found
            bases += [(_local(p), f) for f in found]
        if not files:
            raise AnalysisException(f"[UNABLE_TO_INFER_SCHEMA] Unable to infer schema for {kind.title()}. It must be specified manually. SQLSTATE: 42KD9")
        base_of = {f: b for b, f in bases}
        tables, part_values = {}, {}
        keys = []
        for f in files:
            rel = os.path.relpath(os.path.dirname(f), base_of[f]) if os.path.isdir(base_of[f]) else "."
            pairs = []
            for piece in ([] if rel == "." else rel.split(os.sep)):
                if "=" in piece:
                    k, v = piece.split("=", 1)
                    pairs.append((_unescape(k), None if v == "__HIVE_DEFAULT_PARTITION__" else _unescape(v)))
            part_values[f] = dict(pairs)
            for k, _ in pairs:
                if k not in keys:
                    keys.append(k)
            tables[f] = reader(f)
        plan = _plan_files(self._session, files)
        ordered = [f for group in plan for f in group]
        part_of = {f: i for i, group in enumerate(plan) for f in group}
        inferred = {}
        for k in keys:
            typ, vals = _infer_partition([part_values[f].get(k) for f in ordered])
            inferred[k] = (typ, dict(zip(ordered, vals)))
        pieces = []
        for f in ordered:
            t = tables[f]
            for k in keys:
                if k in t.column_names:
                    continue
                typ, vals = inferred[k]
                t = t.append_column(k, pa.array([vals[f]] * t.num_rows, typ))
            pieces.append(t)
        table = pa.concat_tables(pieces, promote_options="default") if len(pieces) > 1 else pieces[0]
        parts = [part_of[f] for f, t in zip(ordered, pieces) for _ in range(t.num_rows)]
        if self._schema is not None:
            table = table.select([c for c in self._schema.names if c in table.column_names])
        table = _normalise(table)
        df = DataFrame(self._session, table.append_column(PART, pa.array(parts, pa.int32())), len(plan),
                       (f"FileScan {kind} [{','.join(table.column_names)}] Location: InMemoryFileIndex[{', '.join(paths)}]", []))
        return df

    def parquet(self, *paths, **options):
        self.options(**options)

        def read(f):
            try:
                return pq.ParquetFile(f).read()
            except Exception as err:
                raise AnalysisException(f"[CANNOT_READ_FILE_FOOTER] Could not read the Parquet file {f}: {err}") from None
        return self._assemble(list(paths), read, "parquet")

    def csv(self, path, schema=None, sep=None, header=None, inferSchema=None, **options):
        if schema is not None:
            self.schema(schema)
        for k, v in (("sep", sep), ("header", header), ("inferschema", inferSchema)):
            if v is not None:
                self.option(k, v)
        self.options(**options)
        import csv as _csv
        delimiter = self._options.get("sep", self._options.get("delimiter", ","))
        has_header = self._bool("header")
        infer = self._bool("inferschema")
        schema_given = self._schema

        def read(f):
            with open(f, newline="", encoding="utf-8") as handle:
                rows = list(_csv.reader(handle, delimiter=delimiter))
            names = rows[0] if has_header and rows else [f"_c{i}" for i in range(len(rows[0]) if rows else 0)]
            body = rows[1:] if has_header else rows
            cols = {n: [r[i] if i < len(r) and r[i] != "" else None for r in body] for i, n in enumerate(names)}
            if schema_given is not None:
                arrays = []
                for i, field in enumerate(schema_given.fields):
                    raw = list(cols.values())[i] if i < len(cols) else [None] * len(body)
                    arrays.append(_convert_text(raw, field.dataType))
                return pa.Table.from_arrays(arrays, names=schema_given.names)
            arrays = [_infer_text(v) if infer else pa.array(v, pa.string()) for v in cols.values()]
            return pa.Table.from_arrays(arrays, names=names)
        return self._assemble([path] if isinstance(path, str) else list(path), read, "csv")

    def json(self, path, schema=None, **options):
        if schema is not None:
            self.schema(schema)

        def read(f):
            records = []
            with open(f, encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if line:
                        records.append(json.loads(line))
            names = sorted({k for r in records for k in r})
            arrays = []
            for n in names:
                values = [r.get(n) for r in records]
                if any(isinstance(v, dict) for v in values):
                    raise AnalysisException(not_included("nested JSON objects (struct columns)"))
                if any(isinstance(v, float) for v in values):
                    values = [float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v for v in values]
                arrays.append(pa.array(values))
            return pa.Table.from_arrays(arrays, names=names)
        return self._assemble([path] if isinstance(path, str) else list(path), read, "json")


def _infer_text(values):
    present = [v for v in values if v is not None]
    for typ, test, conv in ((pa.int32(), r"-?\d+", int), (pa.int64(), r"-?\d+", int), (pa.float64(), r"-?(\d+\.?\d*|\.\d+)([eE]-?\d+)?", float),
                            (pa.bool_(), r"(?i)true|false", lambda v: v.lower() == "true"),
                            (pa.date32(), r"\d{4}-\d{2}-\d{2}", _dt.date.fromisoformat),
                            (pa.timestamp("us"), r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?", _dt.datetime.fromisoformat)):
        if present and all(re.fullmatch(test, v) for v in present):
            converted = [None if v is None else conv(v) for v in values]
            if typ == pa.int32() and any(not (-2**31 <= v < 2**31) for v in converted if v is not None):
                continue
            return pa.array(converted, typ)
    return pa.array(values, pa.string())


def _convert_text(values, data_type):
    kind = data_type.simpleString()
    conv = {"bigint": int, "int": int, "smallint": int, "tinyint": int, "double": float, "float": float,
            "boolean": lambda v: v.lower() == "true", "date": _dt.date.fromisoformat, "timestamp": _dt.datetime.fromisoformat}.get(kind)
    out = []
    for v in values:
        if v is None or conv is None:
            out.append(v)
            continue
        try:
            out.append(conv(v))
        except ValueError:
            out.append(None)
    return pa.array(out, T._spark_to_arrow(data_type))


class DataFrameWriter:
    def __init__(self, df):
        self._df = df
        self._mode = "errorifexists"
        self._partition_by = []
        self._options = {}
        self._format = "parquet"

    def mode(self, saveMode: str):
        mode = (saveMode or "errorifexists").lower()
        if mode not in ("overwrite", "append", "ignore", "error", "errorifexists", "default"):
            raise PySparkValueError(f"[INVALID_SAVE_MODE] The specified save mode \"{saveMode}\" is invalid. Valid save modes include \"append\", "
                                    "\"overwrite\", \"ignore\", \"error\", \"errorifexists\", and \"default\".")
        self._mode = "errorifexists" if mode in ("error", "default") else mode
        return self

    def partitionBy(self, *cols):
        if len(cols) == 1 and isinstance(cols[0], (list, tuple)):
            cols = cols[0]
        for c in cols:
            if _Ctx._match(c, self._df.columns) is None:
                raise _unresolved(c, self._df.columns)
        self._partition_by = [_Ctx._match(c, self._df.columns) for c in cols]
        return self

    def option(self, key, value):
        self._options[key.lower()] = value
        return self

    def options(self, **options):
        for k, v in options.items():
            self.option(k, v)
        return self

    def format(self, source: str):
        self._format = source.lower()
        return self

    def save(self, path=None, format=None, mode=None, partitionBy=None, **options):
        if format:
            self.format(format)
        if mode:
            self.mode(mode)
        if partitionBy:
            self.partitionBy(partitionBy)
        self.options(**options)
        if self._format not in ("parquet", "csv", "json"):
            raise AnalysisException(not_included(f"writing the format '{self._format}' (only parquet, csv and json)"))
        return self._write(path, self._format)

    def parquet(self, path, mode=None, partitionBy=None, compression=None):
        if mode:
            self.mode(mode)
        if partitionBy:
            self.partitionBy(partitionBy)
        if compression:
            self.option("compression", compression)
        return self._write(path, "parquet")

    def csv(self, path, mode=None, header=None, sep=None, **options):
        if mode:
            self.mode(mode)
        if header is not None:
            self.option("header", header)
        if sep is not None:
            self.option("sep", sep)
        return self._write(path, "csv")

    def json(self, path, mode=None, **options):
        if mode:
            self.mode(mode)
        return self._write(path, "json")

    def saveAsTable(self, name, *args, **kwargs):
        raise AttributeError(not_included("`saveAsTable`, which needs a metastore. Write files with .parquet(path) and read them back with spark.read.parquet(path)"))

    def insertInto(self, *args, **kwargs):
        raise AttributeError(not_included("`insertInto`, which needs a metastore"))

    def _write(self, path, kind):
        df = self._df
        session = df.sparkSession
        path = _local(path)
        exists = os.path.exists(path)
        if exists and self._mode == "errorifexists":
            raise AnalysisException(f"[PATH_ALREADY_EXISTS] Path file:{os.path.abspath(path)} already exists. Set mode as \"overwrite\" to overwrite the existing path. SQLSTATE: 42K04",
                                    "PATH_ALREADY_EXISTS", "42K04")
        if exists and self._mode == "ignore":
            return None
        dynamic = str(self._options.get("partitionoverwritemode", session.conf.get("spark.sql.sources.partitionOverwriteMode", "STATIC"))).lower() == "dynamic"
        table = df._t
        cols = df.columns
        keep = [c for c in cols if c not in self._partition_by]
        rows_parts = table.column(PART).to_pylist()
        key_values = [table.column(c).to_pylist() for c in self._partition_by]
        groups = {}
        for i, p in enumerate(rows_parts):
            dirs = tuple(f"{c}={_partition_value(kv[i])}" for c, kv in zip(self._partition_by, key_values))
            groups.setdefault((p, dirs), []).append(i)
        if exists and self._mode == "overwrite":
            if dynamic and self._partition_by:
                for d in sorted({dirs for _, dirs in groups}):
                    shutil.rmtree(os.path.join(path, *d), ignore_errors=True)
            else:
                shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        os.makedirs(path, exist_ok=True)
        job = str(uuid.uuid4())
        ext = {"parquet": f".c000.{self._options.get('compression', 'snappy')}.parquet", "csv": ".c000.csv", "json": ".c000.json"}[kind]
        if not groups and not self._partition_by:
            groups[(0, ())] = []
        data = table.select(keep)
        for (p, dirs), index in sorted(groups.items()):
            folder = os.path.join(path, *dirs)
            os.makedirs(folder, exist_ok=True)
            piece = data.take(pa.array(index, pa.int64())) if index else data.slice(0, 0)
            target = os.path.join(folder, f"part-{p:05d}-{job}{ext}")
            if kind == "parquet":
                compression = str(self._options.get("compression", "snappy")).lower()
                pq.write_table(piece, target, compression=None if compression in ("none", "uncompressed") else compression)
            elif kind == "csv":
                import csv as _csv
                with open(target, "w", newline="", encoding="utf-8") as handle:
                    w = _csv.writer(handle, delimiter=str(self._options.get("sep", ",")))
                    if str(self._options.get("header", "false")).lower() == "true":
                        w.writerow(piece.column_names)
                    for r in piece.to_pylist():
                        w.writerow(["" if v is None else _cell(v) for v in r.values()])
            else:
                with open(target, "w", encoding="utf-8") as handle:
                    for r in piece.to_pylist():
                        handle.write(json.dumps({k: (v.isoformat() if isinstance(v, (_dt.date, _dt.datetime)) else v) for k, v in r.items() if v is not None}) + "\n")
        open(os.path.join(path, "_SUCCESS"), "w").close()
        return None


# ---- the session ---------------------------------------------------------------

class SparkConf:
    def __init__(self, loadDefaults=True):
        self._conf = {}

    def set(self, key, value):
        self._conf[key] = str(value)
        return self

    def setMaster(self, value):
        return self.set("spark.master", value)

    def setAppName(self, value):
        return self.set("spark.app.name", value)

    def get(self, key, defaultValue=None):
        return self._conf.get(key, defaultValue)

    def getAll(self):
        return list(self._conf.items())

    def contains(self, key):
        return key in self._conf


class SparkContext:
    _active = None

    def __init__(self, master="local[*]", appName="pyspark-shell", conf=None):
        self.master = master
        self.appName = appName
        self._conf = conf or SparkConf()
        self.applicationId = f"local-{abs(hash(appName)) % 10**13:013d}"
        self.version = "4.3.0"
        self.uiWebUrl = None
        self.startTime = 0
        found = re.fullmatch(r"local(?:\[(\*|\d+)(?:,\s*\d+)?\])?", master.strip())
        if not found:
            raise PySparkValueError(f"The practice version of PySpark runs Spark in one process on this page, so the master has to be local, "
                                    f"for example .master(\"local[4]\"). You asked for {master!r}. A cluster master is in the real Spark: see Go further in this lab.")
        cores = found.group(1)
        self.defaultParallelism = 1 if cores is None else ((os.cpu_count() or 1) if cores == "*" else int(cores))
        self.defaultMinPartitions = min(self.defaultParallelism, 2)
        SparkContext._active = self

    @classmethod
    def getOrCreate(cls, conf=None):
        return cls._active or cls(conf=conf)

    def setLogLevel(self, logLevel: str):
        if logLevel.upper() not in ("ALL", "DEBUG", "ERROR", "FATAL", "INFO", "OFF", "TRACE", "WARN"):
            raise PySparkValueError(f"Supplied level {logLevel} did not match one of: ALL, DEBUG, ERROR, FATAL, INFO, OFF, TRACE, WARN")

    def getConf(self):
        return self._conf

    def parallelize(self, c, numSlices=None):
        data = list(c)
        slices = numSlices or self.defaultParallelism
        parts = [[] for _ in range(slices)]
        for p, item in zip(_parallelize_parts(len(data), slices), data):
            parts[p].append(item)
        return RDD(parts, self)

    def range(self, start, end=None, step=1, numSlices=None):
        if end is None:
            start, end = 0, start
        return self.parallelize(range(start, end, step), numSlices)

    def stop(self):
        SparkContext._active = None

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise AttributeError(not_included(f"`SparkContext.{name}`"))


_DEFAULTS = {
    "spark.sql.shuffle.partitions": "200",
    "spark.sql.adaptive.enabled": "true",
    "spark.sql.adaptive.coalescePartitions.enabled": "true",
    "spark.sql.adaptive.skewJoin.enabled": "true",
    "spark.sql.adaptive.advisoryPartitionSizeInBytes": "64MB",
    "spark.sql.adaptive.coalescePartitions.minPartitionSize": "1MB",
    "spark.sql.sources.partitionOverwriteMode": "STATIC",
    "spark.sql.autoBroadcastJoinThreshold": "10485760b",
    "spark.sql.files.maxPartitionBytes": "128MB",
    "spark.sql.files.openCostInBytes": "4MB",
    "spark.sql.ansi.enabled": "true",
    "spark.sql.caseSensitive": "false",
    "spark.sql.session.timeZone": "UTC",
}


class SparkNoSuchElementException(PySparkException):
    pass


class RuntimeConfig:
    def __init__(self, values: dict):
        self._values = values

    def set(self, key: str, value):
        self._values[key] = str(value).lower() if isinstance(value, bool) else str(value)

    def get(self, key: str, default=...):
        if key in self._values:
            return self._values[key]
        if default is not ...:
            return default
        if key in _DEFAULTS:
            return _DEFAULTS[key]
        raise SparkNoSuchElementException(f"[SQL_CONF_NOT_FOUND] The SQL config \"{key}\" cannot be found. Please verify that the config exists. SQLSTATE: 42K0I")

    def unset(self, key: str):
        self._values.pop(key, None)

    def getAll(self):
        return {**_DEFAULTS, **self._values}

    def isModifiable(self, key: str) -> bool:
        return key.startswith("spark.sql.")


class Table:
    def __init__(self, name):
        self.name, self.catalog, self.namespace, self.description = name, None, [], None
        self.tableType, self.isTemporary = "TEMPORARY", True

    def __repr__(self):
        return f"Table(name='{self.name}', catalog=None, namespace=[], description=None, tableType='TEMPORARY', isTemporary=True)"


class Catalog:
    def __init__(self, session):
        self._session = session

    def listTables(self, dbName=None, pattern=None):
        return [Table(n) for n in sorted(self._session._views)]

    def tableExists(self, tableName, dbName=None):
        return tableName.lower() in self._session._views

    def dropTempView(self, viewName):
        return self._session._views.pop(viewName.lower(), None) is not None

    def currentDatabase(self):
        return "default"

    def currentCatalog(self):
        return "spark_catalog"

    def cacheTable(self, name, storageLevel=None):
        pass

    def clearCache(self):
        pass

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise AttributeError(not_included(f"`Catalog.{name}`"))


class _Builder:
    def __init__(self):
        self._options = {}

    def master(self, master: str):
        self._options["spark.master"] = master
        return self

    def appName(self, name: str):
        self._options["spark.app.name"] = name
        return self

    def config(self, key=None, value=None, conf=None, map=None):
        if conf is not None:
            for k, v in conf.getAll():
                self._options[k] = v
        if map is not None:
            for k, v in map.items():
                self._options[k] = str(v)
        if key is not None:
            self._options[key] = str(value).lower() if isinstance(value, bool) else str(value)
        return self

    def enableHiveSupport(self):
        raise AttributeError(not_included("Hive support (`enableHiveSupport`)"))

    def remote(self, url):
        raise AttributeError(not_included("Spark Connect (`remote`)"))

    def getOrCreate(self):
        from pyspark.sql.session import SparkSession
        active = SparkSession._active
        if active is not None:
            for k, v in self._options.items():
                if k.startswith("spark.sql."):
                    active.conf.set(k, v)
            return active
        return SparkSession._create(dict(self._options))

    create = getOrCreate


class _BuilderProperty:
    def __get__(self, instance, owner):
        return _Builder()
