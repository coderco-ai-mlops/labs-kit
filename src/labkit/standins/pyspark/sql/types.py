"""Spark SQL data types: the schema of a DataFrame is a StructType of StructFields."""

import re

from pyspark._practice import module_getattr, not_included


class DataType:
    _simple = ""
    _name = ""
    _duck = ""

    def simpleString(self) -> str:
        return self._simple

    def typeName(self) -> str:
        return self._name

    def __repr__(self):
        return f"{type(self).__name__}()"

    def __eq__(self, other):
        return isinstance(other, DataType) and self.simpleString() == other.simpleString()

    def __hash__(self):
        return hash(self.simpleString())


class StringType(DataType):
    _simple, _name, _duck = "string", "string", "VARCHAR"


class LongType(DataType):
    _simple, _name, _duck = "bigint", "long", "BIGINT"


class IntegerType(DataType):
    _simple, _name, _duck = "int", "integer", "INTEGER"


class ShortType(DataType):
    _simple, _name, _duck = "smallint", "short", "SMALLINT"


class ByteType(DataType):
    _simple, _name, _duck = "tinyint", "byte", "TINYINT"


class DoubleType(DataType):
    _simple, _name, _duck = "double", "double", "DOUBLE"


class FloatType(DataType):
    _simple, _name, _duck = "float", "float", "FLOAT"


class BooleanType(DataType):
    _simple, _name, _duck = "boolean", "boolean", "BOOLEAN"


class DateType(DataType):
    _simple, _name, _duck = "date", "date", "DATE"


class TimestampType(DataType):
    _simple, _name, _duck = "timestamp", "timestamp", "TIMESTAMP"


class TimestampNTZType(DataType):
    _simple, _name, _duck = "timestamp_ntz", "timestamp_ntz", "TIMESTAMP"


class BinaryType(DataType):
    _simple, _name, _duck = "binary", "binary", "BLOB"


class NullType(DataType):
    _simple, _name, _duck = "void", "void", "INTEGER"


class DecimalType(DataType):
    def __init__(self, precision: int = 10, scale: int = 0):
        self.precision, self.scale = precision, scale
        self._simple = f"decimal({precision},{scale})"
        self._name = "decimal"
        self._duck = f"DECIMAL({min(precision, 38)},{scale})"

    def __repr__(self):
        return f"DecimalType({self.precision}, {self.scale})"


class ArrayType(DataType):
    def __init__(self, elementType: DataType, containsNull: bool = True):
        self.elementType, self.containsNull = elementType, containsNull
        self._simple = f"array<{elementType.simpleString()}>"
        self._name = "array"
        self._duck = f"{elementType._duck}[]"

    def __repr__(self):
        return f"ArrayType({self.elementType!r}, {self.containsNull})"


class StructField:
    def __init__(self, name: str, dataType: DataType, nullable: bool = True, metadata=None):
        if not isinstance(dataType, DataType):
            raise TypeError(f"dataType {dataType!r} should be an instance of DataType, for example StringType()")
        self.name, self.dataType, self.nullable, self.metadata = name, dataType, nullable, metadata or {}

    def simpleString(self) -> str:
        return f"{self.name}:{self.dataType.simpleString()}"

    def __repr__(self):
        return f"StructField('{self.name}', {self.dataType!r}, {self.nullable})"

    def __eq__(self, other):
        return isinstance(other, StructField) and (self.name, self.dataType, self.nullable) == (other.name, other.dataType, other.nullable)


class StructType(DataType):
    _name = "struct"

    def __init__(self, fields=None):
        self.fields = list(fields or [])

    def add(self, field, data_type=None, nullable: bool = True):
        if isinstance(field, StructField):
            self.fields.append(field)
        else:
            if isinstance(data_type, str):
                data_type = parse_type(data_type)
            self.fields.append(StructField(field, data_type, nullable))
        return self

    @property
    def names(self) -> list:
        return [f.name for f in self.fields]

    def fieldNames(self) -> list:
        return self.names

    def simpleString(self) -> str:
        return "struct<" + ",".join(f.simpleString() for f in self.fields) + ">"

    def __iter__(self):
        return iter(self.fields)

    def __len__(self):
        return len(self.fields)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self.fields[key]
        for f in self.fields:
            if f.name == key:
                return f
        raise KeyError(f"No StructField named {key}")

    def __repr__(self):
        return "StructType([" + ", ".join(repr(f) for f in self.fields) + "])"

    def __eq__(self, other):
        return isinstance(other, StructType) and self.fields == other.fields

    def __hash__(self):
        return hash(self.simpleString())


_NAMES = {
    "string": StringType, "varchar": StringType, "char": StringType, "text": StringType,
    "bigint": LongType, "long": LongType, "int": IntegerType, "integer": IntegerType,
    "smallint": ShortType, "short": ShortType, "tinyint": ByteType, "byte": ByteType,
    "double": DoubleType, "float": FloatType, "real": FloatType, "boolean": BooleanType, "bool": BooleanType,
    "date": DateType, "timestamp": TimestampType, "timestamp_ntz": TimestampNTZType, "binary": BinaryType,
}


def parse_type(text: str) -> DataType:
    """'int', 'decimal(10,2)', 'array<string>' and the other names Spark accepts in cast() and in a DDL schema."""
    text = text.strip().lower()
    if text in _NAMES:
        return _NAMES[text]()
    found = re.fullmatch(r"(?:decimal|numeric|dec)\s*(?:\(\s*(\d+)\s*(?:,\s*(\d+)\s*)?\))?", text)
    if found:
        return DecimalType(int(found.group(1) or 10), int(found.group(2) or 0))
    found = re.fullmatch(r"array\s*<(.+)>", text)
    if found:
        return ArrayType(parse_type(found.group(1)))
    found = re.fullmatch(r"(?:varchar|char)\s*\(\s*\d+\s*\)", text)
    if found:
        return StringType()
    raise ValueError(f"[UNSUPPORTED_DATATYPE] Unsupported data type \"{text.upper()}\". Use a type such as string, int, bigint, double, boolean, date or timestamp.")


def parse_ddl(text: str) -> StructType:
    """'order_id bigint, amount double' or 'order_id: bigint, amount: double'."""
    fields, depth, part = [], 0, ""
    for ch in text:
        depth += ch in "<("
        depth -= ch in ">)"
        if ch == "," and depth == 0:
            fields.append(part)
            part = ""
        else:
            part += ch
    fields.append(part)
    out = StructType()
    for item in fields:
        item = item.strip()
        if not item:
            continue
        found = re.fullmatch(r"`?([A-Za-z_][\w]*)`?\s*:?\s+(.+?)(\s+not\s+null)?", item, flags=re.I) or re.fullmatch(r"`?([A-Za-z_][\w]*)`?\s*:\s*(.+?)(\s+not\s+null)?", item, flags=re.I)
        if not found:
            raise ValueError(f"[PARSE_SYNTAX_ERROR] Syntax error in the schema at {item!r}. Write each column as `name type`, for example \"order_id bigint, amount double\".")
        out.add(StructField(found.group(1), parse_type(found.group(2)), not found.group(3)))
    return out


def _arrow_to_spark(arrow_type) -> DataType:
    import pyarrow as pa
    t = arrow_type
    if pa.types.is_int64(t):
        return LongType()
    if pa.types.is_int32(t):
        return IntegerType()
    if pa.types.is_int16(t) or pa.types.is_uint8(t):
        return ShortType()
    if pa.types.is_int8(t):
        return ByteType()
    if pa.types.is_uint16(t) or pa.types.is_uint32(t):
        return LongType()
    if pa.types.is_float64(t):
        return DoubleType()
    if pa.types.is_float32(t) or pa.types.is_float16(t):
        return FloatType()
    if pa.types.is_boolean(t):
        return BooleanType()
    if pa.types.is_string(t) or pa.types.is_large_string(t) or getattr(pa.types, "is_string_view", lambda _: False)(t):
        return StringType()
    if pa.types.is_date(t):
        return DateType()
    if pa.types.is_timestamp(t):
        return TimestampType()
    if pa.types.is_decimal(t):
        return DecimalType(t.precision, t.scale)
    if pa.types.is_binary(t) or pa.types.is_large_binary(t):
        return BinaryType()
    if pa.types.is_null(t):
        return NullType()
    if pa.types.is_list(t) or pa.types.is_large_list(t):
        return ArrayType(_arrow_to_spark(t.value_type))
    raise NotImplementedError(not_included(f"columns of the Arrow type {t}"))


def _spark_to_arrow(data_type: DataType):
    import pyarrow as pa
    mapping = {"string": pa.string(), "bigint": pa.int64(), "int": pa.int32(), "smallint": pa.int16(), "tinyint": pa.int8(),
               "double": pa.float64(), "float": pa.float32(), "boolean": pa.bool_(), "date": pa.date32(),
               "timestamp": pa.timestamp("us"), "timestamp_ntz": pa.timestamp("us"), "binary": pa.binary(), "void": pa.null()}
    if isinstance(data_type, DecimalType):
        return pa.decimal128(min(data_type.precision, 38), data_type.scale)
    if isinstance(data_type, ArrayType):
        return pa.list_(_spark_to_arrow(data_type.elementType))
    if data_type.simpleString() in mapping:
        return mapping[data_type.simpleString()]
    raise NotImplementedError(not_included(f"the type {data_type.simpleString()}"))


__getattr__ = module_getattr("pyspark.sql.types")
