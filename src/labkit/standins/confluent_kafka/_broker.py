"""The practice Kafka cluster behind the practice confluent_kafka client.

It runs inside your Python, with three pretend brokers, and keeps its data on disk the way a broker
does, in a folder called kafka-logs next to your lab:

    kafka-logs/
      __topics.json                 every topic, its partition count and replication factor
      __consumer_offsets.json       the offset each consumer group has committed, per partition
      orders-0/00000000000000000000.log   partition 0 of topic orders: one JSON record per line
      orders-1/00000000000000000000.log

Open the .log files: each line is one record, with its offset, timestamp, key, value and headers.
Group membership lives in memory, as it does on a real broker. A consumer that is closed, or that is
gone because its program stopped, leaves its group, and the group rebalances.
"""

import base64
import gc
import json
import os
import time
import weakref
import zlib
from pathlib import Path

BROKERS = {1: ("broker-1", 9092), 2: ("broker-2", 9093), 3: ("broker-3", 9094)}
REAL = "It is in the real Kafka client, confluent-kafka: see Go further in this lab."


def data_dir() -> Path:
    return Path(os.environ.get("PRACTICE_KAFKA_DIR") or (Path.cwd() / "kafka-logs")).resolve()


def murmur2(data: bytes) -> int:
    """Kafka's murmur2 hash, the same as the Java client's, so keys land where Java producers put them."""
    length, seed, m, r = len(data), 0x9747B28C, 0x5BD1E995, 24
    h = (seed ^ length) & 0xFFFFFFFF
    for i in range(0, length - length % 4, 4):
        k = int.from_bytes(data[i:i + 4], "little")
        k = (k * m) & 0xFFFFFFFF
        k ^= k >> r
        k = (k * m) & 0xFFFFFFFF
        h = (h * m) & 0xFFFFFFFF
        h ^= k
    rest = length % 4
    tail = data[length - rest:]
    if rest == 3:
        h ^= tail[2] << 16
    if rest >= 2:
        h ^= tail[1] << 8
    if rest >= 1:
        h ^= tail[0]
        h = (h * m) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * m) & 0xFFFFFFFF
    h ^= h >> 15
    return h


def partition_for(key: bytes, count: int, partitioner: str) -> int:
    """Which partition a key goes to. librdkafka's default is consistent_random (CRC32); Java's is murmur2."""
    if partitioner in ("murmur2", "murmur2_random"):
        return (murmur2(key) & 0x7FFFFFFF) % count
    if partitioner in ("consistent", "consistent_random"):
        return (zlib.crc32(key) & 0xFFFFFFFF) % count
    if partitioner == "fnv1a" or partitioner == "fnv1a_random":
        h = 0x811C9DC5
        for byte in key:
            h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
        return (h & 0x7FFFFFFF) % count
    raise ValueError(f"No such configuration property value: partitioner={partitioner}. Use consistent_random, murmur2_random, consistent, murmur2 or fnv1a_random.")


def _encode(data):
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return {"base64": base64.b64encode(data).decode("ascii")}


def _decode(data):
    if data is None:
        return None
    if isinstance(data, dict):
        return base64.b64decode(data["base64"])
    return data.encode("utf-8")


class Log:
    """One partition: an append-only list of records, kept in a file. Offsets start at 0 and never change."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.file = folder / "00000000000000000000.log"
        self.records, self.size = [], -1

    def sync(self):
        """Read the file again if something other than this log changed it (or deleted it)."""
        size = self.file.stat().st_size if self.file.exists() else -1
        if size != self.size:
            self.records = []
            if size >= 0:
                with open(self.file, encoding="utf-8") as handle:
                    for line in handle:
                        if line.strip():
                            row = json.loads(line)
                            self.records.append((row["timestamp"], _decode(row["key"]), _decode(row["value"]),
                                                 [(k, _decode(v)) for k, v in row["headers"]] if row["headers"] is not None else None))
            self.size = size

    def append(self, timestamp, key, value, headers) -> int:
        self.sync()
        offset = len(self.records)
        self.folder.mkdir(parents=True, exist_ok=True)
        row = {"offset": offset, "timestamp": timestamp, "key": _encode(key), "value": _encode(value),
               "headers": [[k, _encode(v)] for k, v in headers] if headers is not None else None}
        with open(self.file, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        self.records.append((timestamp, key, value, headers))
        self.size = self.file.stat().st_size
        return offset

    def high(self) -> int:
        self.sync()
        return len(self.records)


class Group:
    def __init__(self, name):
        self.name = name
        self.members = []      # (member id, weak reference to the consumer), in the order they joined
        self.generation = 0
        self.assignment = {}   # member id -> list of (topic, partition)
        self.joined = 0


class Cluster:
    def __init__(self, folder: Path):
        self.folder = folder
        self.logs = {}
        self.groups = {}
        self._topics, self._topics_stat = {}, None

    # ---- topics --------------------------------------------------------------
    def _json(self, name, default):
        path = self.folder / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default

    def _save(self, name, data):
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    def topics(self) -> dict:
        return self._json("__topics.json", {})

    def create_topic(self, name, partitions, replication):
        topics = self.topics()
        topics[name] = {"partitions": partitions, "replication_factor": replication}
        self._save("__topics.json", topics)
        for p in range(partitions):
            log = self.log(name, p)
            log.folder.mkdir(parents=True, exist_ok=True)
            log.file.touch()
            log.sync()
        self.rebalance_all()

    def delete_topic(self, name):
        topics = self.topics()
        count = topics.pop(name)["partitions"]
        self._save("__topics.json", topics)
        for p in range(count):
            log = self.log(name, p)
            if log.file.exists():
                log.file.unlink()
            if log.folder.exists():
                os.rmdir(log.folder) if not any(log.folder.iterdir()) else None
            self.logs.pop((name, p), None)
        offsets = self._json("__consumer_offsets.json", {})
        for group in offsets.values():
            for tp in [tp for tp in group if tp.rsplit(":", 1)[0] == name]:
                del group[tp]
        self._save("__consumer_offsets.json", {g: v for g, v in offsets.items() if v})
        self.rebalance_all()

    def log(self, topic, partition) -> Log:
        key = (topic, partition)
        if key not in self.logs:
            self.logs[key] = Log(self.folder / f"{topic}-{partition}")
        return self.logs[key]

    def leader(self, partition):
        return partition % 3 + 1

    def replicas(self, partition, replication):
        return [(partition + i) % 3 + 1 for i in range(replication)]

    # ---- committed offsets ---------------------------------------------------
    def committed(self, group, topic, partition):
        return self._json("__consumer_offsets.json", {}).get(group, {}).get(f"{topic}:{partition}")

    def commit(self, group, offsets):
        data = self._json("__consumer_offsets.json", {})
        mine = data.setdefault(group, {})
        for (topic, partition), offset in offsets.items():
            mine[f"{topic}:{partition}"] = offset
        self._save("__consumer_offsets.json", data)

    # ---- consumer groups -----------------------------------------------------
    def group(self, name) -> Group:
        if name not in self.groups:
            self.groups[name] = Group(name)
        return self.groups[name]

    def join(self, name, consumer) -> str:
        gc.collect()   # a consumer from a program that has stopped is gone, as if its session timed out
        group = self.group(name)
        group.joined += 1
        member = f"{consumer._client_id}-{group.joined:04d}"
        group.members.append((member, weakref.ref(consumer)))
        self.rebalance(group)
        return member

    def leave(self, name, member):
        group = self.group(name)
        group.members = [(m, ref) for m, ref in group.members if m != member]
        self.rebalance(group)

    def rebalance_all(self):
        for group in self.groups.values():
            self.rebalance(group)

    def rebalance(self, group: Group):
        """The range assignor: for each topic, each member in turn gets a block of neighbouring partitions."""
        group.members = [(m, ref) for m, ref in group.members if ref() is not None and not ref()._closed]
        topics = self.topics()
        new = {member: [] for member, _ in group.members}
        wanted = sorted({t for _, ref in group.members for t in ref()._subscription if t in topics})
        for topic in wanted:
            members = sorted(m for m, ref in group.members if topic in ref()._subscription)
            count = topics[topic]["partitions"]
            each, extra = divmod(count, len(members))
            start = 0
            for i, member in enumerate(members):
                size = each + (1 if i < extra else 0)
                new[member] += [(topic, p) for p in range(start, start + size)]
                start += size
        if new != group.assignment or not group.generation:
            group.generation += 1
            group.assignment = new

    def alive(self, name):
        group = self.group(name)
        before = len(group.members)
        group.members = [(m, ref) for m, ref in group.members if ref() is not None and not ref()._closed]
        if len(group.members) != before:
            self.rebalance(group)
        return group


_CLUSTERS = {}


def cluster() -> Cluster:
    folder = data_dir()
    if folder not in _CLUSTERS:
        _CLUSTERS[folder] = Cluster(folder)
    return _CLUSTERS[folder]


def now_ms() -> int:
    return int(time.time() * 1000)
