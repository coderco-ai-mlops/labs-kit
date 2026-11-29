from pyspark._practice import module_getattr
from pyspark.sql._core import Column

__getattr__ = module_getattr("pyspark.sql.column")
