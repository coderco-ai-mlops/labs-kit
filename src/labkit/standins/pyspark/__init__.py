"""A practice version of PySpark for the labs site, where the real Spark (which needs Java) cannot run.

It gives the same results as Spark for what the Section 5 labs use: SparkSession, DataFrames (read, filter,
select, withColumn, groupBy and agg, join, orderBy, window functions, write with partitionBy), spark.sql
over temporary views, and partitions you can inspect with df.rdd.glom(). Rows are placed in partitions the
way Spark places them: repartition(n, "col") uses Spark's own Murmur3 hash, so a skewed key lands in one
task exactly as it would on a cluster. Underneath, the work is done by DuckDB on Arrow tables, in one process.
On your own machine the lab uses the real PySpark.
"""

import importlib.abc
import sys

from pyspark._practice import GO_FURTHER, module_getattr

__version__ = "4.3.0"


class _PlainMessage(importlib.abc.MetaPathFinder):
    """Runs after Python has failed to find a pyspark module, to say so in a plain sentence."""

    def find_spec(self, name, path=None, target=None):
        if name.startswith("pyspark."):
            raise ImportError(f"The practice version of PySpark on the labs site has no module called `{name}`. {GO_FURTHER}")
        return None


if not any(type(finder).__name__ == "_PlainMessage" and getattr(finder, "_pyspark", False) for finder in sys.meta_path):
    finder = _PlainMessage()
    finder._pyspark = True
    sys.meta_path.append(finder)

from pyspark import errors, sql  # noqa: E402
from pyspark.sql._core import RDD, SparkConf, SparkContext, StorageLevel  # noqa: E402

__getattr__ = module_getattr("pyspark")
