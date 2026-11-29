from pyspark._practice import module_getattr
from pyspark.sql._core import DataFrame, DataFrameNaFunctions

__getattr__ = module_getattr("pyspark.sql.dataframe")
