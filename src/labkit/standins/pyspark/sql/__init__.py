"""pyspark.sql: SparkSession, DataFrame, Column, Row, Window and the functions module."""

from pyspark._practice import module_getattr
from pyspark.sql import types
from pyspark.sql._core import Column, DataFrame, DataFrameNaFunctions, DataFrameReader, DataFrameWriter, GroupedData, Row
from pyspark.sql.session import SparkSession
from pyspark.sql.window import Window, WindowSpec
from pyspark.sql import functions  # noqa: E402

__getattr__ = module_getattr("pyspark.sql")
