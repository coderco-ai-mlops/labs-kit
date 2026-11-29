"""Window and WindowSpec: Window.partitionBy("account_id").orderBy("ts")"""

from pyspark._practice import module_getattr

_JAVA_MIN_LONG = -(1 << 63)
_JAVA_MAX_LONG = (1 << 63) - 1


class WindowSpec:
    def __init__(self, partition=(), order=(), frame=None):
        self._partition, self._order, self._frame = list(partition), list(order), frame

    @staticmethod
    def _flat(cols):
        if len(cols) == 1 and isinstance(cols[0], (list, tuple)):
            return list(cols[0])
        return list(cols)

    def partitionBy(self, *cols):
        return WindowSpec(self._flat(cols), self._order, self._frame)

    def orderBy(self, *cols):
        return WindowSpec(self._partition, self._flat(cols), self._frame)

    def rowsBetween(self, start: int, end: int):
        return WindowSpec(self._partition, self._order, ("ROWS", start, end))

    def rangeBetween(self, start: int, end: int):
        return WindowSpec(self._partition, self._order, ("RANGE", start, end))

    def __repr__(self):
        return "<WindowSpec>"


class Window:
    unboundedPreceding = _JAVA_MIN_LONG
    unboundedFollowing = _JAVA_MAX_LONG
    currentRow = 0

    @staticmethod
    def partitionBy(*cols):
        return WindowSpec().partitionBy(*cols)

    @staticmethod
    def orderBy(*cols):
        return WindowSpec().orderBy(*cols)

    @staticmethod
    def rowsBetween(start: int, end: int):
        return WindowSpec().rowsBetween(start, end)

    @staticmethod
    def rangeBetween(start: int, end: int):
        return WindowSpec().rangeBetween(start, end)


__getattr__ = module_getattr("pyspark.sql.window")
