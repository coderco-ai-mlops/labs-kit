from pyspark._practice import module_getattr
from pyspark.sql._core import GroupedData

__getattr__ = module_getattr("pyspark.sql.group")
