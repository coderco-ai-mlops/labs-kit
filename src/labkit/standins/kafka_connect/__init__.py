"""A practice Kafka Connect worker for the labs site, with two connectors.

A real Connect worker is a server with a REST API on port 8083. You send it a connector's config as
JSON and it runs the connector all the time. This practice worker has the same REST API, called
from Python like an HTTP client:

    from kafka_connect import ConnectClient
    connect = ConnectClient("http://localhost:8083")
    connect.post("/connectors", json={"name": "shop-db", "config": {...}})   # POST /connectors
    connect.get("/connectors/shop-db/status").json()                         # GET /connectors/{name}/status

The paths, request bodies, status codes and replies are the real ones, so the same calls work with
httpx against a real worker. One thing is practice only: a real worker never stops, and this one does
one round of work for every connector each time you call connect.run_tasks().

Connectors included:
- io.debezium.connector.postgresql.PostgresConnector, reading a DuckDB file that stands in for
  Postgres (database.dbname is the file's path). It snapshots each table (op "r"), then emits create,
  update and delete events (op "c", "u", "d", with before and after) and a tombstone after a delete,
  to one topic per table named <topic.prefix>.public.<table>. Real Debezium reads the database's
  write-ahead log, so it sees every change. The practice one compares the table with what it saw last
  round, so two changes to one row between rounds arrive as one.
- io.confluent.connect.s3.S3SinkConnector with JsonFormat, writing to a folder that stands in for the
  bucket: s3/<s3.bucket.name>/<topics.dir>/<topic>/partition=<p>/<topic>+<p>+<start offset>.json, one
  file each time flush.size records have arrived. File names come from offsets, so writing the same
  records again replaces a file and never duplicates one.
State is kept in kafka-logs as a real worker keeps it in topics: __connect_configs.json (connect-configs)
and __connect_offsets.json (connect-offsets).
"""

import datetime
import decimal
import json
from pathlib import Path

from confluent_kafka import Consumer, Producer, TopicPartition
from confluent_kafka._broker import cluster, data_dir, now_ms

REAL = "It is in a real Kafka Connect worker: see Go further in this lab."
DEBEZIUM = "io.debezium.connector.postgresql.PostgresConnector"
S3 = "io.confluent.connect.s3.S3SinkConnector"
JSON_FORMAT = "io.confluent.connect.s3.format.json.JsonFormat"
PLUGINS = [{"class": DEBEZIUM, "type": "source", "version": "3.3.0.Final"},
           {"class": S3, "type": "sink", "version": "11.0.6"}]
WORKER = "connect-1:8083"


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    raise AttributeError(f"The practice Kafka Connect on the labs site does not include `{name}`. {REAL}")


class HTTPStatusError(Exception):
    def __init__(self, message, response):
        super().__init__(message)
        self.response = response


class Response:
    REASONS = {200: "OK", 201: "Created", 202: "Accepted", 204: "No Content", 400: "Bad Request", 404: "Not Found", 405: "Method Not Allowed", 409: "Conflict"}

    def __init__(self, status_code, body, url):
        self.status_code, self._body, self.url = status_code, body, url
        self.reason_phrase = self.REASONS.get(status_code, "")
        self.text = "" if body is None else json.dumps(body)

    @property
    def is_success(self):
        return 200 <= self.status_code < 300

    def json(self):
        if self._body is None:
            raise ValueError("The response has no body. A 204 No Content reply never has one.")
        return json.loads(json.dumps(self._body))

    def raise_for_status(self):
        if not self.is_success:
            kind = "Client" if self.status_code < 500 else "Server"
            raise HTTPStatusError(f"{kind} error '{self.status_code} {self.reason_phrase}' for url '{self.url}'\n{self.text}", self)
        return self

    def __repr__(self):
        return f"<Response [{self.status_code} {self.reason_phrase}]>"


def _load(name, default):
    path = data_dir() / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _save(name, data):
    folder = data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _error(code, message):
    return code, {"error_code": code, "message": message}


def _validate(name, config):
    """The checks a real worker makes when a connector is created. Returns an error reply, or None."""
    if not isinstance(config, dict) or not all(isinstance(k, str) for k in config):
        return _error(400, "Connector configuration must be a JSON object with string keys")
    cls = config.get("connector.class")
    if not cls:
        return _error(400, "Connector config {} contains no connector type".format(json.dumps(config)))
    if cls not in (DEBEZIUM, S3):
        return _error(400, f"Failed to find any class that implements Connector and which name matches {cls}, available connectors are: "
                           + ", ".join(f"PluginDesc{{klass=class {p['class']}, type={p['type']}}}" for p in PLUGINS)
                           + f". The practice worker has only these two. {REAL}")
    problems = []
    if cls == DEBEZIUM:
        for key in ("database.dbname", "topic.prefix"):
            if not str(config.get(key, "")).strip():
                problems.append(f'The \'{key}\' value is invalid: A value is required')
        mode = config.get("snapshot.mode", "initial")
        if mode not in ("initial", "never", "no_data", "always"):
            problems.append(f"The 'snapshot.mode' value '{mode}' is invalid: the practice connector includes initial, always, never and no_data")
    else:
        for key in ("topics", "s3.bucket.name", "flush.size", "storage.class", "format.class"):
            if not str(config.get(key, "")).strip():
                problems.append(f'Missing required configuration "{key}" which has no default value.')
        if "flush.size" in config:
            try:
                if int(config["flush.size"]) < 1:
                    problems.append('Invalid value 0 for configuration flush.size: Value must be at least 1')
            except (TypeError, ValueError):
                problems.append(f'Invalid value {config["flush.size"]} for configuration flush.size: Not a number of type INT')
        if config.get("format.class") and config["format.class"] != JSON_FORMAT:
            problems.append(f"The practice S3 sink includes only format.class={JSON_FORMAT}. {REAL}")
    if problems:
        return _error(400, f"Connector configuration is invalid and contains the following {len(problems)} error(s):\n" + "\n".join(problems)
                      + "\nYou can also find the above list of errors at the endpoint `/connector-plugins/{connectorType}/config/validate`")
    return None


class ConnectClient:
    """Calls the practice Connect worker's REST API. Use it as you would an httpx.Client with base_url set."""

    def __init__(self, base_url="http://localhost:8083", **kwargs):
        self.base_url = str(base_url).rstrip("/")

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, json=None, **kwargs):
        return self.request("POST", path, json=json, **kwargs)

    def put(self, path, json=None, **kwargs):
        return self.request("PUT", path, json=json, **kwargs)

    def delete(self, path, **kwargs):
        return self.request("DELETE", path, **kwargs)

    def request(self, method, path, json=None, **kwargs):
        url = path if str(path).startswith("http") else self.base_url + "/" + str(path).lstrip("/")
        route = url.split("://", 1)[-1].split("/", 1)[-1].split("?")[0].strip("/").split("/")
        code, body = self._route(method.upper(), [p for p in route if p], json)
        return Response(code, body, url)

    # ---- the REST API ---------------------------------------------------------
    def _route(self, method, parts, body):
        configs = _load("__connect_configs.json", {})
        if parts == ["connector-plugins"] and method == "GET":
            return 200, PLUGINS
        if parts == ["connectors"]:
            if method == "GET":
                return 200, sorted(configs)
            if method == "POST":
                if not isinstance(body, dict) or "name" not in body or "config" not in body:
                    return _error(400, "Request body must be a JSON object with \"name\" and \"config\"")
                name = body["name"]
                if name in configs:
                    return _error(409, f"Connector {name} already exists")
                config = {k: str(v) for k, v in (body["config"] or {}).items()} if isinstance(body["config"], dict) else body["config"]
                problem = _validate(name, config)
                if problem:
                    return problem
                config["name"] = name
                configs[name] = {"config": config, "state": "RUNNING", "trace": None}
                _save("__connect_configs.json", configs)
                return 201, self._info(name, configs[name])
            return _error(405, "HTTP 405 Method Not Allowed")
        if len(parts) >= 2 and parts[0] == "connectors":
            name, rest = parts[1], parts[2:]
            if name not in configs and not (rest == ["config"] and method == "PUT"):
                return _error(404, f"Connector {name} not found")
            if rest == [] and method == "GET":
                return 200, self._info(name, configs[name])
            if rest == [] and method == "DELETE":
                del configs[name]
                _save("__connect_configs.json", configs)
                offsets = _load("__connect_offsets.json", {})
                offsets.pop(name, None)
                _save("__connect_offsets.json", offsets)
                return 204, None
            if rest == ["config"] and method == "GET":
                return 200, configs[name]["config"]
            if rest == ["config"] and method == "PUT":
                config = {k: str(v) for k, v in (body or {}).items()} if isinstance(body, dict) else body
                problem = _validate(name, config)
                if problem:
                    return problem
                config["name"] = name
                created = name not in configs
                configs[name] = {"config": config, "state": "RUNNING", "trace": None}
                _save("__connect_configs.json", configs)
                return (201 if created else 200), self._info(name, configs[name])
            if rest == ["status"] and method == "GET":
                entry = configs[name]
                task = {"id": 0, "state": entry["state"], "worker_id": WORKER}
                if entry["trace"]:
                    task["trace"] = entry["trace"]
                return 200, {"name": name, "connector": {"state": "RUNNING" if entry["state"] != "PAUSED" else "PAUSED", "worker_id": WORKER},
                             "tasks": [task], "type": self._type(entry)}
            if rest in (["restart"], ["tasks", "0", "restart"]) and method == "POST":
                configs[name].update(state="RUNNING", trace=None)
                _save("__connect_configs.json", configs)
                return 204, None
            if rest in (["pause"], ["resume"]) and method == "PUT":
                configs[name].update(state="PAUSED" if rest == ["pause"] else "RUNNING")
                _save("__connect_configs.json", configs)
                return 202, None
            if rest == ["offsets"]:
                return _error(400, f"The practice Connect worker does not include the offsets endpoint. {REAL}")
        return _error(404, "HTTP 404 Not Found")

    def _type(self, entry):
        return "source" if entry["config"]["connector.class"] == DEBEZIUM else "sink"

    def _info(self, name, entry):
        return {"name": name, "config": entry["config"], "tasks": [{"connector": name, "task": 0}], "type": self._type(entry)}

    # ---- practice only: the worker's work ---------------------------------------
    def run_tasks(self):
        """Practice only: do one round of work for every running connector. Returns how many records each moved."""
        configs = _load("__connect_configs.json", {})
        moved = {}
        for name in sorted(configs):
            entry = configs[name]
            if entry["state"] != "RUNNING":
                continue
            try:
                if entry["config"]["connector.class"] == DEBEZIUM:
                    moved[name] = _debezium(name, entry["config"])
                else:
                    moved[name] = _s3_sink(name, entry["config"])
            except _TaskFailed as err:
                entry.update(state="FAILED", trace=str(err))
                moved[name] = 0
        _save("__connect_configs.json", configs)
        return moved


class _TaskFailed(Exception):
    pass


# ---- Debezium, reading DuckDB ---------------------------------------------------

def _plain(value):
    """Values as Debezium's JSON converter sends them by default."""
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, datetime.datetime):
        epoch = datetime.datetime(1970, 1, 1, tzinfo=value.tzinfo)
        return int((value - epoch).total_seconds() * 1_000_000)          # io.debezium.time.MicroTimestamp
    if isinstance(value, datetime.date):
        return (value - datetime.date(1970, 1, 1)).days                   # io.debezium.time.Date
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return value


def _debezium(name, config):
    import duckdb

    path = Path(config["database.dbname"])
    if not path.is_absolute():
        path = Path.cwd() / path
    tables = [t.strip() for t in config.get("table.include.list", "").split(",") if t.strip()]
    try:
        db = duckdb.connect(str(path))   # an open database in this Python is shared, even if its file was replaced
    except duckdb.Error as err:
        raise _TaskFailed(f"org.apache.kafka.connect.errors.ConnectException: Couldn't obtain a database connection: database \"{config['database.dbname']}\": {str(err).splitlines()[0]}") from None
    try:
        if not tables:
            tables = ["public." + row[0] for row in db.execute("select table_name from duckdb_tables() where schema_name = 'main' order by 1").fetchall()]
        offsets = _load("__connect_offsets.json", {})
        state = offsets.get(name, {"lsn": 0, "tables": {}})
        producer = Producer({"bootstrap.servers": "practice", "partitioner": "murmur2_random"})
        prefix, tombstones = config["topic.prefix"], config.get("tombstones.on.delete", "true").lower() != "false"
        mode = config.get("snapshot.mode", "initial")
        sent = 0
        for full in tables:
            schema, _, table = full.rpartition(".")
            found = db.execute("select constraint_column_names from duckdb_constraints() where table_name = ? and constraint_type = 'PRIMARY KEY'", [table]).fetchall()
            exists = db.execute("select count(*) from duckdb_tables() where table_name = ?", [table]).fetchone()[0]
            if not exists:
                raise _TaskFailed(f"io.debezium.DebeziumException: table.include.list names {full}, which is not in the database")
            if not found:
                raise _TaskFailed(f"io.debezium.DebeziumException: Table {full} has no primary key, so its change events would have no key. Add a primary key or set message.key.columns")
            keys = list(found[0][0])
            result = db.execute(f'select * from "{table}" order by ' + ", ".join(f'"{k}"' for k in keys))
            columns = [c[0] for c in result.description]
            rows = {}
            for row in result.fetchall():
                record = {c: _plain(v) for c, v in zip(columns, row)}
                rows[json.dumps([record[k] for k in keys])] = record
            topic = f"{prefix}.{schema or 'public'}.{table}"
            seen = state["tables"].get(full)
            events = []
            if seen is None:
                if mode in ("initial", "always"):
                    events = [("r", None, row) for row in rows.values()]
            else:
                if mode == "always":
                    events = [("r", None, row) for row in rows.values()]
                else:
                    for pk, row in rows.items():
                        if pk not in seen:
                            events.append(("c", None, row))
                        elif seen[pk] != row:
                            events.append(("u", seen[pk], row))
                    events += [("d", old, None) for pk, old in seen.items() if pk not in rows]
            for number, (op, before, after) in enumerate(events):
                state["lsn"] += 1
                row = after or before
                key = json.dumps({k: row[k] for k in keys})
                snapshot = "false" if op != "r" else ("last" if number == len(events) - 1 else ("first" if number == 0 else "true"))
                value = {"before": before, "after": after,
                         "source": {"version": "3.3.0.Final", "connector": "postgresql", "name": prefix, "ts_ms": now_ms(),
                                    "snapshot": snapshot, "db": path.stem, "schema": schema or "public", "table": table, "lsn": state["lsn"]},
                         "op": op, "ts_ms": now_ms()}
                producer.produce(topic, key=key, value=json.dumps(value))
                sent += 1
                if op == "d" and tombstones:
                    producer.produce(topic, key=key, value=None)
                    sent += 1
            state["tables"][full] = rows
        producer.flush()
        offsets = _load("__connect_offsets.json", {})
        offsets[name] = state
        _save("__connect_offsets.json", offsets)
        return sent
    finally:
        db.close()


# ---- the S3 sink, writing to a folder -------------------------------------------

def _s3_sink(name, config):
    topics = [t.strip() for t in config["topics"].split(",") if t.strip()]
    size = int(config["flush.size"])
    root = Path.cwd() / "s3" / config["s3.bucket.name"] / config.get("topics.dir", "topics")
    nulls = config.get("behavior.on.null.values", "fail").lower()
    consumer = Consumer({"bootstrap.servers": "practice", "group.id": f"connect-{name}", "auto.offset.reset": "earliest", "enable.auto.commit": False})
    written = 0
    try:
        known = cluster().topics()
        parts = [TopicPartition(t, p) for t in topics if t in known for p in range(known[t]["partitions"])]
        if not parts:
            return 0
        consumer.assign(parts)
        pending = {}
        while True:
            message = consumer.poll(0)
            if message is None:
                break
            if message.value() is None:
                if nulls == "ignore":
                    pending.setdefault((message.topic(), message.partition()), []).append((message.offset(), None))
                    continue
                raise _TaskFailed(f"org.apache.kafka.connect.errors.ConnectException: Null valued records are not writeable with current "
                                  f"behavior.on.null.values 'fail' setting. The record at {message.topic()}-{message.partition()} offset {message.offset()} is a tombstone. "
                                  "Set behavior.on.null.values to ignore.")
            try:
                value = json.loads(message.value())
            except ValueError:
                raise _TaskFailed(f"org.apache.kafka.connect.errors.DataException: Converting byte[] to Kafka Connect data failed due to serialization error "
                                  f"at {message.topic()}-{message.partition()} offset {message.offset()}") from None
            pending.setdefault((message.topic(), message.partition()), []).append((message.offset(), value))
        for (topic, partition), records in sorted(pending.items()):
            while len(records) >= size:
                batch, records = records[:size], records[size:]
                folder = root / topic / f"partition={partition}"
                folder.mkdir(parents=True, exist_ok=True)
                lines = [json.dumps(value) for _, value in batch if value is not None]
                (folder / f"{topic}+{partition}+{batch[0][0]:010d}.json").write_text("".join(line + "\n" for line in lines), encoding="utf-8")
                consumer.commit(offsets=[TopicPartition(topic, partition, batch[-1][0] + 1)], asynchronous=False)
                written += len(lines)
        return written
    finally:
        consumer.close()
