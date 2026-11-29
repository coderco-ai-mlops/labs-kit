from pyspark._practice import module_getattr
from pyspark.errors import AnalysisException, ParseException

__getattr__ = module_getattr("pyspark.sql.utils")
