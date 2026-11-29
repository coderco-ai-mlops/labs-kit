"""The errors PySpark raises. Messages start with Spark's error class, for example [UNRESOLVED_COLUMN.WITH_SUGGESTION]."""

from pyspark._practice import module_getattr


class PySparkException(Exception):
    def __init__(self, message: str = "", errorClass: str | None = None, sqlState: str | None = None):
        super().__init__(message)
        self._message = message
        self._error_class = errorClass
        self._sql_state = sqlState

    def getCondition(self):
        return self._error_class

    getErrorClass = getCondition

    def getSqlState(self):
        return self._sql_state

    def getMessage(self) -> str:
        return self._message

    def __str__(self):
        return self._message


class AnalysisException(PySparkException):
    """The query refers to something that does not exist, or cannot be worked out, before any data is read."""


class ParseException(AnalysisException):
    pass


class IllegalArgumentException(PySparkException):
    pass


class ArithmeticException(PySparkException):
    pass


class NumberFormatException(IllegalArgumentException):
    pass


class PySparkValueError(PySparkException, ValueError):
    pass


class PySparkTypeError(PySparkException, TypeError):
    pass


class PySparkRuntimeError(PySparkException, RuntimeError):
    pass


class PySparkAttributeError(PySparkException, AttributeError):
    pass


class PySparkNotImplementedError(PySparkException, NotImplementedError):
    pass


__getattr__ = module_getattr("pyspark.errors")
