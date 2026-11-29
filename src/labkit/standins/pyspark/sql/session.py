"""SparkSession: the entry point. One session runs on the driver; here the driver and the executors are one process."""

import re

import pyarrow as pa

from pyspark._practice import module_getattr, not_included
from pyspark.errors import AnalysisException, PySparkTypeError
from pyspark.sql import _core
from pyspark.sql._core import (PART, Catalog, DataFrame, DataFrameReader, RuntimeConfig, SparkContext, _BuilderProperty,
                               _normalise, _parallelize_parts, _rows_to_table, _Work, _translate)


class SparkSession:
    builder = _BuilderProperty()
    Builder = _core._Builder
    _active = None

    @classmethod
    def _create(cls, options: dict):
        session = cls.__new__(cls)
        master = options.get("spark.master", "local[*]")
        app = options.get("spark.app.name", "pyspark-shell")
        session.sparkContext = SparkContext(master, app)
        session.conf = RuntimeConfig({k: v for k, v in options.items()})
        session.conf.set("spark.master", master)
        session.conf.set("spark.app.name", app)
        session._views = {}
        session.version = "4.3.0"
        session.catalog = Catalog(session)
        cls._active = session
        return session

    def __init__(self, sparkContext=None, *args, **kwargs):
        raise PySparkTypeError("Create the session with SparkSession.builder.master(\"local[4]\").appName(\"...\").getOrCreate().")

    @classmethod
    def getActiveSession(cls):
        return cls._active

    @classmethod
    def active(cls):
        if cls._active is None:
            raise AnalysisException("[NO_ACTIVE_OR_DEFAULT_SESSION] No active or default Spark session found. Create one with SparkSession.builder.getOrCreate().")
        return cls._active

    def _flag(self, key: str) -> bool:
        return str(self.conf.get(key)).lower() == "true"

    def _shuffle_partitions(self) -> int:
        return int(self.conf.get("spark.sql.shuffle.partitions"))

    @property
    def read(self):
        return DataFrameReader(self)

    @property
    def udf(self):
        raise AttributeError(not_included("`spark.udf.register`. Use pyspark.sql.functions.udf on a DataFrame column instead"))

    def newSession(self):
        raise AttributeError(not_included("`newSession`"))

    def createDataFrame(self, data, schema=None, samplingRatio=None, verifySchema=True):
        if isinstance(data, DataFrame):
            raise PySparkTypeError("[INVALID_TYPE] data is already a DataFrame.")
        if isinstance(data, _core.RDD):
            data = data.collect()
        try:
            import pandas as pd
        except ImportError:
            pd = None
        if pd is not None and isinstance(data, pd.DataFrame):
            table = _normalise(pa.Table.from_pandas(data, preserve_index=False))
            if isinstance(schema, (list, tuple)):
                table = table.rename_columns(list(schema))
            elif schema is not None:
                table = _rows_to_table([tuple(d.values()) for d in table.to_pylist()], schema)
        else:
            table = _rows_to_table(list(data), schema)
        slices = self.sparkContext.defaultParallelism
        parts = _parallelize_parts(table.num_rows, slices)
        table = table.append_column(PART, pa.array(parts, pa.int32()))
        return DataFrame(self, table, slices, (f"Scan ExistingRDD[{','.join(c for c in table.column_names if c != PART)}]", []))

    def range(self, start, end=None, step=1, numPartitions=None):
        if end is None:
            start, end = 0, start
        values = list(range(start, end, step))
        slices = numPartitions or self.sparkContext.defaultParallelism
        parts = []
        for p, (a, b) in enumerate(_core._positions(len(values), slices)):
            parts += [p] * (b - a)
        table = pa.table({"id": pa.array(values, pa.int64()), PART: pa.array(parts, pa.int32())})
        return DataFrame(self, table, slices, (f"Range ({start}, {end}, step={step}, splits={slices})", []))

    def table(self, tableName: str):
        found = self._views.get(tableName.lower())
        if found is None:
            raise AnalysisException(f"[TABLE_OR_VIEW_NOT_FOUND] The table or view `{tableName}` cannot be found. Verify the spelling, and that you "
                                    "called createOrReplaceTempView with that name. SQLSTATE: 42P01", "TABLE_OR_VIEW_NOT_FOUND", "42P01")
        return found

    def sql(self, sqlQuery: str, args=None, **kwargs):
        if args:
            raise AnalysisException(not_included("parameters in spark.sql (args=...). Put the values in the query text"))
        query = sqlQuery.strip().rstrip(";")
        view = re.fullmatch(r"(?is)create\s+(?:or\s+replace\s+)?(?:temp|temporary)\s+view\s+`?(\w+)`?\s+as\s+(.+)", query)
        if view:
            df = self.sql(view.group(2))
            df.createOrReplaceTempView(view.group(1))
            return DataFrame(self, pa.table({PART: pa.array([], pa.int32())}), 1, ("LocalTableScan <empty>", []))
        if not re.match(r"(?is)\s*(select|with|values|from)\b", query):
            raise AnalysisException(not_included(f"this kind of SQL statement in spark.sql: {query.split()[0].upper()}. Use SELECT over temporary views"))
        text = query.replace("`", '"')
        work = _Work(pa.table({"x": [0]}))
        with work as w:
            con = _core._con()
            names = []
            for name, df in self._views.items():
                table = df._t.select(df.columns)
                con.register(name, table)
                names.append(name)
            w.others += names
            try:
                got = _normalise(_core._sql(text))
            except Exception as err:
                cols = sorted({c for df in self._views.values() for c in df.columns})
                raise _translate(err, cols) from None
        renamed = [("count(1)" if n in ("count_star()", "count(*)") else n) for n in got.column_names]
        got = got.rename_columns(renamed)
        got = got.append_column(PART, pa.array([0] * got.num_rows, pa.int32()))
        return DataFrame(self, got, 1, (f"SQL [{query[:60]}]", []))

    def stop(self):
        SparkSession._active = None
        self.sparkContext.stop()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stop()

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise AttributeError(not_included(f"`SparkSession.{name}`"))


__getattr__ = module_getattr("pyspark.sql.session")
