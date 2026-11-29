"""A practice version of the deltalake package (delta-rs) for the labs site, where the real one cannot be installed.

It writes a real Delta table: Parquet files written with pyarrow, and next to them a `_delta_log` folder of
numbered JSON commits (commitInfo, protocol, metaData, add and remove), in the same format as delta-rs 1.7.
You can open both. Reading a version replays the log, the same way every Delta reader does.

Included: write_deltalake (mode "error", "append", "overwrite" and "ignore"; schema_mode "merge" and
"overwrite"; partition_by), and DeltaTable with version(), history(), schema(), metadata(), protocol(),
file_uris(), to_pyarrow_table(), to_pandas(), count(), load_as_version(), update_incremental(), delete()
and is_deltatable(). Schema enforcement casts like delta-rs does: a value that converts safely is accepted,
a value that cannot be converted is refused, and a missing or extra column is refused unless you ask for
schema evolution. Anything else says plainly that it is in the real deltalake.
"""

import datetime as _dt
import json
import os
import time
import uuid
from urllib.parse import quote, unquote

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from deltalake import exceptions
from deltalake.exceptions import CommitFailedError, DeltaError, SchemaMismatchError, TableNotFoundError

__version__ = "1.7.0"
__all__ = ["DeltaTable", "write_deltalake", "exceptions", "Schema", "Field", "Metadata"]

REAL = "It is in the real deltalake package: on your own machine, `uv sync --group data` installs it."
LOG = "_delta_log"
ENGINE = "labkit-practice-deltalake:py-1.7.0"


def _not_here(what: str) -> AttributeError:
    return AttributeError(f"The practice version of deltalake on the labs site does not include `{what}`. {REAL}")


def __getattr__(name: str):
    if name.startswith("__"):
        raise AttributeError(name)
    raise _not_here(name)


# ---- types -----------------------------------------------------------------

_SIMPLE = {
    "long": pa.int64(), "integer": pa.int32(), "short": pa.int16(), "byte": pa.int8(),
    "double": pa.float64(), "float": pa.float32(), "string": pa.string(), "boolean": pa.bool_(),
    "date": pa.date32(), "timestamp": pa.timestamp("us", tz="UTC"), "timestamp_ntz": pa.timestamp("us"),
    "binary": pa.binary(),
}
_RUST_NAMES = {"long": "Int64", "integer": "Int32", "short": "Int16", "byte": "Int8", "double": "Float64",
               "float": "Float32", "string": "Utf8", "boolean": "Boolean", "date": "Date32",
               "timestamp": 'Timestamp(Microsecond, Some("UTC"))', "timestamp_ntz": "Timestamp(Microsecond, None)",
               "binary": "Binary"}


def _delta_type(kind: pa.DataType, column: str) -> str:
    t = pa.types
    if t.is_int64(kind) or t.is_uint32(kind) or t.is_uint64(kind):
        return "long"
    if t.is_int32(kind) or t.is_uint16(kind):
        return "integer"
    if t.is_int16(kind) or t.is_uint8(kind):
        return "short"
    if t.is_int8(kind):
        return "byte"
    if t.is_float64(kind):
        return "double"
    if t.is_float32(kind) or t.is_float16(kind):
        return "float"
    if t.is_string(kind) or t.is_large_string(kind) or (hasattr(t, "is_string_view") and t.is_string_view(kind)):
        return "string"
    if t.is_boolean(kind):
        return "boolean"
    if t.is_date(kind):
        return "date"
    if t.is_timestamp(kind):
        return "timestamp" if kind.tz else "timestamp_ntz"
    if t.is_decimal(kind):
        return f"decimal({kind.precision},{kind.scale})"
    if t.is_binary(kind) or t.is_large_binary(kind):
        return "binary"
    if t.is_dictionary(kind):
        return _delta_type(kind.value_type, column)
    if t.is_null(kind):
        raise SchemaMismatchError(f"Invalid data type for Delta Lake: Null. Column `{column}` holds only missing values, so it has no type. Give it a type before the first write.")
    raise DeltaError(f"The practice version of deltalake on the labs site does not include columns of type {kind} (column `{column}`). It includes numbers, text, true/false, dates, timestamps, decimals and binary. {REAL}")


def _arrow_type(delta: str) -> pa.DataType:
    if delta in _SIMPLE:
        return _SIMPLE[delta]
    if delta.startswith("decimal("):
        precision, scale = delta[8:-1].split(",")
        return pa.decimal128(int(precision), int(scale))
    raise DeltaError(f"The practice version of deltalake on the labs site cannot read columns of type {delta}. {REAL}")


def _rust_name(delta: str) -> str:
    return _RUST_NAMES.get(delta, delta.capitalize())


class PrimitiveType:
    def __init__(self, data_type: str):
        self.type = data_type

    def __repr__(self):
        return f'PrimitiveType("{self.type}")'

    def __eq__(self, other):
        return isinstance(other, PrimitiveType) and other.type == self.type

    def __hash__(self):
        return hash(self.type)


class Field:
    def __init__(self, name: str, type, nullable: bool = True, metadata=None):
        self.name = name
        self.type = type if isinstance(type, PrimitiveType) else PrimitiveType(str(type))
        self.nullable = nullable
        self.metadata = metadata or {}

    def __repr__(self):
        return f"Field({self.name}, {self.type!r}, nullable={self.nullable})"


class Schema:
    def __init__(self, fields: list):
        self.fields = list(fields)

    def __repr__(self):
        return "Schema([" + ", ".join(repr(f) for f in self.fields) + "])"

    def to_json(self) -> str:
        return json.dumps({"type": "struct", "fields": [
            {"name": f.name, "type": f.type.type, "nullable": f.nullable, "metadata": f.metadata} for f in self.fields]},
            separators=(",", ":"))

    @staticmethod
    def from_json(text: str) -> "Schema":
        data = json.loads(text)
        fields = []
        for field in data["fields"]:
            if not isinstance(field["type"], str):
                raise DeltaError(f"The practice version of deltalake on the labs site does not include nested columns such as `{field['name']}`. {REAL}")
            fields.append(Field(field["name"], field["type"], field.get("nullable", True), field.get("metadata") or {}))
        return Schema(fields)

    def to_pyarrow(self) -> pa.Schema:
        return pa.schema([pa.field(f.name, _arrow_type(f.type.type), nullable=f.nullable) for f in self.fields])

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        raise _not_here(f"Schema.{name}")


class Metadata:
    def __init__(self, action: dict):
        self.id = action["id"]
        self.name = action.get("name")
        self.description = action.get("description")
        self.partition_columns = list(action.get("partitionColumns") or [])
        self.created_time = action.get("createdTime")
        self.configuration = dict(action.get("configuration") or {})

    def __repr__(self):
        return (f"Metadata(id: {self.id}, name: {self.name}, description: {self.description}, "
                f"partition_columns: {self.partition_columns}, created_time: {self.created_time}, configuration: {self.configuration})")


class ProtocolVersions:
    def __init__(self, action: dict):
        self.min_reader_version = action["minReaderVersion"]
        self.min_writer_version = action["minWriterVersion"]
        self.reader_features = action.get("readerFeatures")
        self.writer_features = action.get("writerFeatures")

    def __repr__(self):
        return f"ProtocolVersions(min_reader_version={self.min_reader_version}, min_writer_version={self.min_writer_version}, reader_features={self.reader_features}, writer_features={self.writer_features})"


# ---- the log ---------------------------------------------------------------

def _path(table_uri) -> str:
    text = os.fspath(table_uri)
    if text.startswith("file://"):
        text = text[len("file://"):]
    if "://" in text:
        raise DeltaError(f"The practice version of deltalake on the labs site works with tables in local folders only, not {text}. Cloud storage such as s3:// {REAL[3:]}")
    return os.path.abspath(text)


def _uri(path: str) -> str:
    return "file://" + path.rstrip("/") + "/"


def _versions(path: str) -> list:
    folder = os.path.join(path, LOG)
    if not os.path.isdir(folder):
        return []
    found = []
    for name in os.listdir(folder):
        stem, dot, ext = name.partition(".")
        if ext == "json" and len(stem) == 20 and stem.isdigit():
            found.append(int(stem))
    return sorted(found)


def _commit_file(path: str, version: int) -> str:
    return os.path.join(path, LOG, f"{version:020d}.json")


def _read_commit(path: str, version: int) -> list:
    with open(_commit_file(path, version), encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class _Snapshot:
    """The state of a table at one version, built by replaying the log from version 0."""

    def __init__(self, path: str, version: int | None = None):
        versions = _versions(path)
        if not versions:
            raise TableNotFoundError(f'no log files found at {_uri(path)}{LOG}/. There is no Delta table at "{path}".')
        latest = versions[-1]
        if version is None:
            version = latest
        if not isinstance(version, int) or isinstance(version, bool) or version < 0 or version not in versions:
            raise DeltaError(f"Kernel error: Table version {latest + 1 if isinstance(version, int) and version > latest else version} is missing or unavailable for this log operation.")
        self.path, self.version, self.latest = path, version, latest
        self.protocol = self.metadata = None
        self.files: dict = {}
        self.commits: list = []
        for number in range(0, version + 1):
            if number not in versions:
                raise DeltaError(f"Kernel error: Table version {number} is missing or unavailable for this log operation.")
            info = {}
            for action in _read_commit(path, number):
                if "commitInfo" in action:
                    info = dict(action["commitInfo"])
                elif "protocol" in action:
                    self.protocol = action["protocol"]
                elif "metaData" in action:
                    self.metadata = action["metaData"]
                elif "add" in action:
                    self.files[action["add"]["path"]] = action["add"]
                elif "remove" in action:
                    self.files.pop(action["remove"]["path"], None)
            info["version"] = number
            self.commits.append(info)
        if self.metadata is None or self.protocol is None:
            raise DeltaError(f"Generic DeltaTable error: the log at {_uri(path)}{LOG}/ has no metaData or protocol action, so it is not a valid Delta table.")
        if self.protocol.get("minReaderVersion", 1) > 3:
            raise exceptions.DeltaProtocolError(f"This table needs reader version {self.protocol['minReaderVersion']}. {REAL}")
        self.schema = Schema.from_json(self.metadata["schemaString"])
        self.partitions = list(self.metadata.get("partitionColumns") or [])


# ---- reading ---------------------------------------------------------------

def _partition_value(text, delta: str):
    if text is None:
        return pa.nulls(1, _arrow_type(delta))[0]
    target = _arrow_type(delta)
    if delta == "boolean":
        return pa.scalar(text.lower() == "true")
    return pc.cast(pa.array([text]), target)[0]


def _read_file(snapshot: _Snapshot, add: dict) -> pa.Table:
    table = pq.read_table(os.path.join(snapshot.path, unquote(add["path"])))
    columns = []
    for field in snapshot.schema.fields:
        target = _arrow_type(field.type.type)
        if field.name in snapshot.partitions:
            value = _partition_value((add.get("partitionValues") or {}).get(field.name), field.type.type)
            columns.append(pa.array([value.as_py()] * table.num_rows, type=target))
        elif field.name in table.column_names:
            columns.append(table.column(field.name).cast(target))
        else:
            columns.append(pa.nulls(table.num_rows, target))
    return pa.table(columns, schema=snapshot.schema.to_pyarrow())


def _read(snapshot: _Snapshot, columns=None) -> pa.Table:
    parts = [_read_file(snapshot, add) for add in snapshot.files.values()]
    table = pa.concat_tables(parts) if parts else snapshot.schema.to_pyarrow().empty_table()
    if columns is not None:
        missing = [name for name in columns if name not in table.column_names]
        if missing:
            raise DeltaError(f"Generic DeltaTable error: Schema error: No field named {missing[0]}. Valid fields are {', '.join(table.column_names)}.")
        table = table.select(list(columns))
    return table


# ---- writing ---------------------------------------------------------------

def _as_table(data) -> pa.Table:
    if isinstance(data, pa.Table):
        return data
    if isinstance(data, pa.RecordBatch):
        return pa.Table.from_batches([data])
    if isinstance(data, pa.RecordBatchReader):
        return data.read_all()
    if isinstance(data, (list, tuple)) and data and all(isinstance(b, pa.RecordBatch) for b in data):
        return pa.Table.from_batches(list(data))
    if type(data).__name__ == "DataFrame" and hasattr(data, "to_dict"):
        return pa.Table.from_pandas(data, preserve_index=False)
    raise DeltaError(f"write_deltalake takes a pandas DataFrame or a pyarrow Table. It was given a {type(data).__name__}.")


def _cast_column(column, delta: str, name: str, plain: bool):
    target = _arrow_type(delta)
    if column.type == target:
        return column
    try:
        return column.cast(target, safe=True)
    except (pa.ArrowInvalid, pa.ArrowNotImplementedError, pa.ArrowTypeError):
        pass
    detail = f"Cannot cast {_rust_name(_delta_type(column.type, name)) if not pa.types.is_null(column.type) else 'Null'} to {_rust_name(delta)}"
    if pa.types.is_string(column.type) or pa.types.is_large_string(column.type):
        for value in column.to_pylist():
            if value is None:
                continue
            try:
                pa.array([value]).cast(target, safe=True)
            except (pa.ArrowInvalid, pa.ArrowNotImplementedError, pa.ArrowTypeError):
                detail = f"Cannot cast string '{value}' to value of {_rust_name(delta)} type"
                break
    if plain:
        raise Exception(f"Cast error: {detail}")
    raise DeltaError(f"Generic DeltaTable error: Arrow error: Cast error: {detail}")


def _text(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (_dt.date, _dt.datetime)):
        return value.isoformat()
    return str(value)


def _stat(value):
    if isinstance(value, _dt.datetime):
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, (int, float, str)):
        return value
    return str(value)


def _stats(table: pa.Table, fields: list) -> str:
    low, high, nulls = {}, {}, {}
    for field in fields:
        column = table.column(field.name)
        nulls[field.name] = column.null_count
        if field.type.type in ("boolean", "binary") or column.null_count == table.num_rows:
            continue
        found = pc.min_max(column).as_py()
        low[field.name], high[field.name] = _stat(found["min"]), _stat(found["max"])
    return json.dumps({"numRecords": table.num_rows, "minValues": low, "maxValues": high, "nullCount": nulls}, separators=(",", ":"))


def _write_files(path: str, table: pa.Table, schema: Schema, partitions: list) -> list:
    """Write the data as Parquet files, one per partition, and return the add actions."""
    groups = [((), table)]
    if partitions:
        keys = table.select(partitions).to_pylist()
        order, rows = [], {}
        for index, key in enumerate(keys):
            value = tuple(key[name] for name in partitions)
            if value not in rows:
                order.append(value)
                rows[value] = []
            rows[value].append(index)
        groups = [(value, table.take(pa.array(rows[value]))) for value in order]
    data_fields = [f for f in schema.fields if f.name not in partitions]
    adds = []
    for value, part in groups:
        if part.num_rows == 0 and partitions:
            continue
        values = {name: (None if v is None else _text(v)) for name, v in zip(partitions, value)}
        folder = "/".join(f"{name}={'__HIVE_DEFAULT_PARTITION__' if v is None else v}" for name, v in values.items())
        name = f"part-00000-{uuid.uuid4()}-c000.snappy.parquet"
        relative = f"{folder}/{name}" if folder else name
        os.makedirs(os.path.dirname(os.path.join(path, relative)), exist_ok=True)
        body = part.select([f.name for f in data_fields])
        pq.write_table(body, os.path.join(path, relative), compression="snappy")
        adds.append({"add": {
            "path": quote(relative, safe="/=-_.:"), "partitionValues": values, "size": os.path.getsize(os.path.join(path, relative)),
            "modificationTime": int(time.time() * 1000), "dataChange": True, "stats": _stats(body, data_fields),
            "tags": None, "baseRowId": None, "defaultRowCommitVersion": None, "clusteringProvider": None}})
    return adds


def _commit(path: str, version: int, actions: list) -> None:
    os.makedirs(os.path.join(path, LOG), exist_ok=True)
    try:
        with open(_commit_file(path, version), "x", encoding="utf-8") as handle:
            for action in actions:
                handle.write(json.dumps(action, separators=(",", ":")) + "\n")
    except FileExistsError:
        raise CommitFailedError(f"Transaction failed: version {version} already exists. Another writer committed first: read the table again and retry.") from None


def _info(operation: str, parameters: dict, metrics: dict, read_version=None, started=None) -> dict:
    info = {"timestamp": int(time.time() * 1000), "operation": operation, "operationParameters": parameters}
    if read_version is not None:
        info["readVersion"] = read_version
    info.update({"engineInfo": ENGINE, "txnId": str(uuid.uuid4()), "clientVersion": ENGINE,
                 "operationMetrics": {"execution_time_ms": int((time.time() - (started or time.time())) * 1000), **metrics}})
    return {"commitInfo": info}


def _removes(snapshot: _Snapshot, paths) -> list:
    now = int(time.time() * 1000)
    return [{"remove": {"path": p, "dataChange": True, "deletionTimestamp": now, "extendedFileMetadata": True,
                        "partitionValues": snapshot.files[p].get("partitionValues") or {}, "size": snapshot.files[p].get("size")}}
            for p in paths]


def _protocol(schema: Schema) -> dict:
    if any(f.type.type == "timestamp_ntz" for f in schema.fields):
        return {"protocol": {"minReaderVersion": 3, "minWriterVersion": 7, "readerFeatures": ["timestampNtz"], "writerFeatures": ["timestampNtz"]}}
    return {"protocol": {"minReaderVersion": 1, "minWriterVersion": 2}}


def _metadata(schema: Schema, partitions: list, old: dict | None = None, name=None, description=None, configuration=None) -> dict:
    old = old or {}
    return {"metaData": {
        "id": old.get("id") or str(uuid.uuid4()), "name": name if name is not None else old.get("name"),
        "description": description if description is not None else old.get("description"),
        "format": {"provider": "parquet", "options": {}}, "schemaString": schema.to_json(), "partitionColumns": list(partitions),
        "createdTime": old.get("createdTime") or int(time.time() * 1000),
        "configuration": dict(configuration if configuration is not None else old.get("configuration") or {})}}


_UNSUPPORTED_WRITE = ("predicate", "target_file_size", "writer_properties", "post_commithook_properties", "commit_properties", "storage_options")


def write_deltalake(table_or_uri, data, *, schema=None, partition_by=None, mode="error", name=None, description=None,
                    configuration=None, schema_mode=None, **other):
    """Write data to a Delta table, creating it if it does not exist. Every successful write is one new version."""
    started = time.time()
    for key, value in other.items():
        if value is None:
            continue
        if key in _UNSUPPORTED_WRITE:
            raise DeltaError(f"The practice version of deltalake on the labs site does not include write_deltalake(..., {key}=...). {REAL}")
        raise TypeError(f"write_deltalake() got an unexpected keyword argument '{key}'")
    if schema is not None:
        raise DeltaError(f"The practice version of deltalake on the labs site does not include write_deltalake(..., schema=...). It takes the schema from the data. {REAL}")
    if mode not in ("error", "append", "overwrite", "ignore"):
        raise ValueError(f"mode must be one of 'error', 'append', 'overwrite' or 'ignore'. It was {mode!r}.")
    if schema_mode not in (None, "merge", "overwrite"):
        raise ValueError(f"schema_mode must be 'merge', 'overwrite' or None. It was {schema_mode!r}.")
    if isinstance(partition_by, str):
        partition_by = [partition_by]
    path = _path(table_or_uri.table_uri if isinstance(table_or_uri, DeltaTable) else table_or_uri)
    data = _as_table(data)
    if len(set(data.column_names)) != len(data.column_names):
        raise SchemaMismatchError(f"The data has the same column name twice: {data.column_names}")
    incoming = Schema([Field(n, _delta_type(data.schema.field(n).type, n)) for n in data.column_names])
    mode_name = {"error": "ErrorIfExists", "append": "Append", "overwrite": "Overwrite", "ignore": "Ignore"}[mode]
    parameters = {"mode": mode_name}
    if partition_by:
        parameters["partitionBy"] = json.dumps(list(partition_by))
        missing = [p for p in partition_by if p not in data.column_names]
        if missing:
            raise DeltaError(f"Generic error: Partition column {missing[0]} not found in the data. The columns are: {', '.join(data.column_names)}.")

    versions = _versions(path)
    if not versions:
        if os.path.exists(path) and not os.path.isdir(path):
            raise DeltaError(f"Generic error: {path} is a file, not a folder.")
        partitions = list(partition_by or [])
        table = pa.table([_cast_column(data.column(f.name), f.type.type, f.name, True) for f in incoming.fields], names=data.column_names)
        os.makedirs(path, exist_ok=True)
        adds = _write_files(path, table, incoming, partitions)
        metrics = {"num_added_files": len(adds), "num_added_rows": table.num_rows, "num_partitions": 0, "num_removed_files": 0, "num_retries": 0}
        _commit(path, 0, [_info("WRITE", parameters, metrics, started=started), _protocol(incoming),
                          _metadata(incoming, partitions, name=name, description=description, configuration=configuration)] + adds)
        return

    if mode == "error":
        raise DeltaError(f"Generic error: A table already exists at: {_uri(path)}")
    if mode == "ignore":
        return
    snapshot = _Snapshot(path)
    partitions = snapshot.partitions
    if schema_mode == "overwrite":
        if mode != "overwrite":
            raise DeltaError(f"Generic DeltaTable error: Schema overwrite not supported for {mode_name}")
        partitions = list(partition_by) if partition_by is not None else [p for p in partitions if p in data.column_names]
    elif partition_by is not None and list(partition_by) != partitions:
        raise DeltaError(f"Generic error: Specified table partitioning does not match table partitioning: expected: {json.dumps(partitions)}, got: {json.dumps(list(partition_by))}. "
                         "To change partition columns, use full table overwrite with schema overwrite and no replaceWhere predicate.")

    current = snapshot.schema
    if schema_mode == "overwrite":
        target = incoming
    elif schema_mode == "merge":
        names = [f.name for f in current.fields]
        target = Schema(list(current.fields) + [f for f in incoming.fields if f.name not in names])
    else:
        names = [f.name for f in current.fields]
        if len(incoming.fields) != len(current.fields):
            raise SchemaMismatchError(f"Cannot cast schema, number of fields does not match: {len(incoming.fields)} vs {len(current.fields)}")
        extra = [f.name for f in incoming.fields if f.name not in names]
        if extra:
            raise SchemaMismatchError(f"Field {extra[0]} not found in schema")
        target = current
    columns = []
    for field in target.fields:
        if field.name in data.column_names:
            # delta-rs raises a plain Exception for a bad cast, and a DeltaError when the table is partitioned.
            columns.append(_cast_column(data.column(field.name), field.type.type, field.name, schema_mode == "merge" or not partitions))
        else:
            columns.append(pa.nulls(data.num_rows, _arrow_type(field.type.type)))
    table = pa.table(columns, names=[f.name for f in target.fields])

    adds = _write_files(path, table, target, partitions)
    removed = list(snapshot.files) if mode == "overwrite" else []
    actions = [_info("WRITE", parameters, {"num_added_files": len(adds), "num_added_rows": table.num_rows, "num_partitions": 0,
                                           "num_removed_files": len(removed), "num_retries": 0}, started=started)]
    if target.to_json() != current.to_json() or partitions != snapshot.partitions:
        if schema_mode == "overwrite":
            actions.append(_protocol(target))
        actions.append(_metadata(target, partitions, snapshot.metadata, name=name, description=description, configuration=configuration))
    _commit(path, snapshot.latest + 1, actions + _removes(snapshot, removed) + adds)


# ---- the table -------------------------------------------------------------

class DeltaTable:
    """A Delta table at one version. Every read goes through the transaction log."""

    def __init__(self, table_uri, version=None, storage_options=None, without_files=False, log_buffer_size=None):
        if storage_options:
            raise DeltaError(f"The practice version of deltalake on the labs site does not include storage_options. {REAL}")
        self._path = _path(table_uri)
        if not _versions(self._path):
            if not os.path.exists(self._path):
                raise TableNotFoundError(f'Local path "{os.fspath(table_uri)}" does not exist or you don\'t have access!')
            raise TableNotFoundError(f"no log files found at {_uri(self._path)}{LOG}/. There is no Delta table at \"{os.fspath(table_uri)}\".")
        self._snap = _Snapshot(self._path, version)

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name == "files":
            raise AttributeError("`DeltaTable.files()` is not in deltalake 1.x. Use `file_uris()`, which gives the full path of each live Parquet file.")
        raise _not_here(f"DeltaTable.{name}")

    def __repr__(self):
        return f"DeltaTable({self._path!r}, version={self._snap.version})"

    @property
    def table_uri(self) -> str:
        return _uri(self._path)

    @staticmethod
    def is_deltatable(table_uri, storage_options=None) -> bool:
        return bool(_versions(_path(table_uri)))

    def version(self) -> int:
        return self._snap.version

    def schema(self) -> Schema:
        return Schema([Field(f.name, f.type.type, f.nullable, f.metadata) for f in self._snap.schema.fields])

    def metadata(self) -> Metadata:
        return Metadata(self._snap.metadata)

    def protocol(self) -> ProtocolVersions:
        return ProtocolVersions(self._snap.protocol)

    def history(self, limit=None):
        """The commits of the table, newest first, each with its version number."""
        commits = list(reversed(_Snapshot(self._path).commits))
        if limit is not None:
            commits = commits[:limit]

        def _iter():
            for commit in commits:
                yield dict(commit)
        return _iter()

    def file_uris(self, partition_filters=None) -> list:
        if partition_filters:
            raise _not_here("file_uris(partition_filters=...)")
        return [os.path.join(self._path, unquote(p)) for p in self._snap.files]

    def to_pyarrow_table(self, partitions=None, columns=None, filesystem=None, filters=None) -> pa.Table:
        if partitions or filesystem or filters:
            raise _not_here("to_pyarrow_table(partitions=..., filesystem=..., filters=...)")
        return _read(self._snap, columns)

    def to_pandas(self, partitions=None, columns=None, filesystem=None, filters=None, types_mapper=None, engine=None):
        if partitions or filesystem or filters or types_mapper:
            raise _not_here("to_pandas(partitions=..., filesystem=..., filters=..., types_mapper=...)")
        return _read(self._snap, columns).to_pandas()

    def count(self) -> int:
        return sum(json.loads(add["stats"])["numRecords"] for add in self._snap.files.values())

    def update_incremental(self) -> None:
        self._snap = _Snapshot(self._path)

    def load_as_version(self, version) -> None:
        """Time travel: load the table as it was at a version number, or at a point in time."""
        if isinstance(version, int) and not isinstance(version, bool):
            self._snap = _Snapshot(self._path, version)
            return
        when = version
        if isinstance(when, str):
            when = _dt.datetime.fromisoformat(when.replace("Z", "+00:00"))
        if not isinstance(when, _dt.datetime):
            raise TypeError(f"load_as_version takes a version number, an ISO 8601 date and time, or a datetime. It was given {version!r}.")
        if when.tzinfo is None:
            when = when.replace(tzinfo=_dt.timezone.utc)
        millis = when.timestamp() * 1000
        chosen = None
        for commit in _Snapshot(self._path).commits:
            if commit.get("timestamp", 0) <= millis:
                chosen = commit["version"]
        if chosen is None:
            raise DeltaError(f"Generic DeltaTable error: there is no version of the table at or before {when.isoformat()}. The first commit is later than that.")
        self._snap = _Snapshot(self._path, chosen)

    def delete(self, predicate=None, writer_properties=None, post_commithook_properties=None, commit_properties=None) -> dict:
        """Delete the rows that match a SQL predicate, such as "status = 'cancelled'", in one new version."""
        started = time.time()
        latest = _Snapshot(self._path)
        if latest.version != self._snap.version:
            raise CommitFailedError(f"Transaction failed: this DeltaTable is at version {self._snap.version}, but the table is now at version {latest.version}. Call update_incremental() first.")
        import duckdb

        touched, kept, deleted, copied = [], {}, 0, 0
        for path, add in latest.files.items():
            data = _read_file(latest, add)
            if predicate is None:
                hit, rest = data.num_rows, data.slice(0, 0)
            else:
                connection = duckdb.connect()
                connection.register("t", data)
                try:
                    hit = connection.sql(f"select count(*) from t where ({predicate})").fetchall()[0][0]
                    result = connection.sql(f"select * from t where not coalesce(({predicate}), false)")
                    rest = result.to_arrow_table() if hasattr(result, "to_arrow_table") else result.fetch_arrow_table()
                except duckdb.Error as err:
                    raise DeltaError(f"Generic DeltaTable error: the predicate {predicate!r} could not be used: {str(err).splitlines()[0]} "
                                     f"Valid fields are {', '.join(data.column_names)}.") from None
                finally:
                    connection.close()
                if isinstance(rest, pa.RecordBatchReader):
                    rest = rest.read_all()
            if hit:
                touched.append(path)
                deleted += hit
                copied += rest.num_rows
                key = json.dumps(add.get("partitionValues") or {}, sort_keys=True)
                kept.setdefault(key, []).append(rest.cast(latest.schema.to_pyarrow()))
        metrics = {"num_added_files": 0, "num_removed_files": len(touched), "num_deleted_rows": deleted, "num_copied_rows": copied,
                   "execution_time_ms": 0, "scan_time_ms": 0, "rewrite_time_ms": 0}
        if not touched:
            return metrics
        adds = []
        for parts in kept.values():
            rest = pa.concat_tables(parts)
            if rest.num_rows:
                adds += _write_files(self._path, rest, latest.schema, latest.partitions)
        metrics["num_added_files"] = len(adds)
        info = _info("DELETE", {"predicate": predicate} if predicate is not None else {}, dict(metrics), read_version=latest.version, started=started)
        _commit(self._path, latest.version + 1, [info] + adds + _removes(latest, touched))
        self._snap = _Snapshot(self._path)
        return metrics
