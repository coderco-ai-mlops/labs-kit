"""A practice version of confluent-kafka, the Kafka client for Python, for the labs site.

It has the same names and behaviour as the real client for everything the labs use: Producer,
Consumer, TopicPartition, Message, KafkaError, KafkaException and the admin client in
confluent_kafka.admin. Behind it is a practice cluster that runs inside your Python (see _broker.py):
topics with partitions, keys hashed to partitions, offsets, consumer groups that share out partitions
and rebalance when a member joins or leaves, committed offsets, lag, and replay from any offset.

Differences you can see:
- There is no network. bootstrap.servers is read but every client reaches the same practice cluster.
- poll() never waits: when there is nothing to read it returns None at once.
- After a consumer subscribes, or its group rebalances, its next poll() returns None, as a real
  consumer's first polls return nothing while it joins the group. An empty poll does not mean the
  topic is empty.
- With enable.auto.commit (the default), a message's offset is committed as soon as poll() returns
  it. The real client commits in the background every 5 seconds. Either way a crash after poll()
  and before your code has finished can lose that message, which is why the labs commit by hand.
- A message without a key goes to the partitions in turn.
Transactions, Avro and the schema registry are not included.
"""

from ._broker import BROKERS, REAL, cluster, now_ms, partition_for

__version__ = "2.16.0-practice"

OFFSET_BEGINNING = -2
OFFSET_END = -1
OFFSET_STORED = -1000
OFFSET_INVALID = -1001
TIMESTAMP_NOT_AVAILABLE = 0
TIMESTAMP_CREATE_TIME = 1
TIMESTAMP_LOG_APPEND_TIME = 2


def version():
    return (__version__, 0x020C0000)


def libversion():
    return ("2.16.0-practice", 0x021000FF)


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    raise AttributeError(f"The practice version of confluent_kafka on the labs site does not include `{name}`. {REAL}")


class KafkaError:
    _PARTITION_EOF = -191
    _NO_OFFSET = -168
    _STATE = -172
    _UNKNOWN_PARTITION = -190
    _UNKNOWN_TOPIC = -188
    _INVALID_ARG = -186
    _TRANSPORT = -195
    _MSG_TIMED_OUT = -192
    UNKNOWN_TOPIC_OR_PART = 3
    TOPIC_ALREADY_EXISTS = 36
    INVALID_PARTITIONS = 37
    INVALID_REPLICATION_FACTOR = 38
    _NAMES = {-191: "_PARTITION_EOF", -168: "_NO_OFFSET", -172: "_STATE", -190: "_UNKNOWN_PARTITION", -188: "_UNKNOWN_TOPIC",
              -186: "_INVALID_ARG", -195: "_TRANSPORT", -192: "_MSG_TIMED_OUT", 3: "UNKNOWN_TOPIC_OR_PART",
              36: "TOPIC_ALREADY_EXISTS", 37: "INVALID_PARTITIONS", 38: "INVALID_REPLICATION_FACTOR"}

    def __init__(self, code, reason=None, fatal=False, retriable=False):
        self._code, self._reason, self._fatal, self._retriable = code, reason, fatal, retriable

    def code(self):
        return self._code

    def name(self):
        return self._NAMES.get(self._code, str(self._code))

    def str(self):
        return self._reason or self.name()

    def fatal(self):
        return self._fatal

    def retriable(self):
        return self._retriable

    def __str__(self):
        return self.str()

    def __repr__(self):
        return f'KafkaError{{code={self.name()},val={self._code},str="{self.str()}"}}'

    def __eq__(self, other):
        return self._code == (other.code() if isinstance(other, KafkaError) else other)

    def __hash__(self):
        return hash(self._code)


class KafkaException(Exception):
    def __init__(self, error, *args):
        super().__init__(error if isinstance(error, KafkaError) else KafkaError(KafkaError._INVALID_ARG, str(error)), *args)

    def __str__(self):
        return str(self.args[0])


class TopicPartition:
    def __init__(self, topic, partition=-1, offset=OFFSET_INVALID, metadata=None, leader_epoch=None):
        self.topic, self.partition, self.offset = topic, partition, offset
        self.metadata, self.leader_epoch, self.error = metadata, leader_epoch, None

    def __repr__(self):
        return (f"TopicPartition{{topic={self.topic},partition={self.partition},offset={self.offset},"
                f"leader_epoch={self.leader_epoch},error={self.error}}}")

    def __eq__(self, other):
        return isinstance(other, TopicPartition) and (self.topic, self.partition) == (other.topic, other.partition)

    def __lt__(self, other):
        return (self.topic, self.partition) < (other.topic, other.partition)

    def __hash__(self):
        return hash((self.topic, self.partition))


class Message:
    def __init__(self, topic, partition, offset, key, value, headers, timestamp, error=None):
        self._topic, self._partition, self._offset = topic, partition, offset
        self._key, self._value, self._headers, self._timestamp, self._error = key, value, headers, timestamp, error

    def topic(self):
        return self._topic

    def partition(self):
        return self._partition

    def offset(self):
        return self._offset

    def key(self):
        return self._key

    def value(self):
        return self._value

    def headers(self):
        return list(self._headers) if self._headers is not None else None

    def timestamp(self):
        return (TIMESTAMP_CREATE_TIME, self._timestamp) if self._timestamp is not None else (TIMESTAMP_NOT_AVAILABLE, -1)

    def error(self):
        return self._error

    def latency(self):
        return None

    def leader_epoch(self):
        return None

    def set_headers(self, headers):
        self._headers = headers

    def set_key(self, key):
        self._key = key

    def set_value(self, value):
        self._value = value

    def __len__(self):
        return len(self._value or b"")

    def __repr__(self):
        return f"<practice Message topic={self._topic} partition={self._partition} offset={self._offset} key={self._key!r}>"


# ---- shared helpers ----------------------------------------------------------

class PartitionMetadata:
    def __init__(self, pid, leader, replicas):
        self.id, self.leader, self.replicas, self.isrs, self.error = pid, leader, replicas, list(replicas), None

    def __repr__(self):
        return f"PartitionMetadata({self.id})"


class TopicMetadata:
    def __init__(self, topic, partitions, error=None):
        self.topic, self.partitions, self.error = topic, partitions, error

    def __repr__(self):
        return f"TopicMetadata({self.topic}, {len(self.partitions)} partitions)"


class BrokerMetadata:
    def __init__(self, bid, host, port):
        self.id, self.host, self.port = bid, host, port

    def __repr__(self):
        return f"BrokerMetadata({self.id}, {self.host}:{self.port})"


class ClusterMetadata:
    def __init__(self, topics):
        self.cluster_id = "practice-kafka-cluster"
        self.controller_id = 1
        self.brokers = {bid: BrokerMetadata(bid, host, port) for bid, (host, port) in BROKERS.items()}
        self.topics = topics
        self.orig_broker_id, self.orig_broker_name = 1, "broker-1:9092/1"

    def __repr__(self):
        return f"ClusterMetadata({self.cluster_id})"


def _metadata(topic=None):
    c = cluster()
    found = {}
    for name, info in sorted(c.topics().items()):
        if topic is not None and name != topic:
            continue
        parts = {p: PartitionMetadata(p, c.leader(p), c.replicas(p, info["replication_factor"])) for p in range(info["partitions"])}
        found[name] = TopicMetadata(name, parts)
    if topic is not None and topic not in found:
        found[topic] = TopicMetadata(topic, {}, KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART, "Broker: Unknown topic or partition"))
    return ClusterMetadata(found)


def _config(conf, kind):
    if conf is None:
        conf = {}
    if not isinstance(conf, dict):
        raise TypeError(f"expected configuration dict, not {type(conf).__name__}")
    conf = dict(conf)
    for key, value in conf.items():
        if not isinstance(key, str):
            raise TypeError("configuration property name must be a str")
    if "bootstrap.servers" not in conf and "metadata.broker.list" not in conf:
        raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f"Failed to create {kind}: No `bootstrap.servers` configured: client will not be able to connect to Kafka cluster"))
    for key in ("transactional.id", "schema.registry.url", "sasl.mechanism", "security.protocol"):
        if key in conf and not (key == "security.protocol" and str(conf[key]).upper() == "PLAINTEXT"):
            raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f"The practice version of Kafka on the labs site does not include `{key}`. {REAL}"))
    return conf


def _bytes(data, what):
    if data is None or isinstance(data, bytes):
        return data
    if isinstance(data, str):
        return data.encode("utf-8")
    raise TypeError(f"{what} must be bytes or str, not {type(data).__name__}. Encode it first, for example json.dumps(event).encode()")


def _headers(headers):
    if headers is None:
        return None
    items = headers.items() if isinstance(headers, dict) else headers
    found = []
    for item in items:
        if not (isinstance(item, (tuple, list)) and len(item) == 2 and isinstance(item[0], str)):
            raise TypeError("Headers are expected to be a list of (key, value) tuples or a dict, with str keys")
        found.append((item[0], _bytes(item[1], "A header value")))
    return found


# ---- producer ------------------------------------------------------------------

class Producer:
    """Sends records to topics. produce() puts a record in the log; poll() and flush() run the delivery callbacks."""

    def __init__(self, conf=None, **kwargs):
        self._conf = _config({**(conf or {}), **kwargs}, "producer")
        self._partitioner = self._conf.get("partitioner", "consistent_random")
        partition_for(b"x", 1, self._partitioner)
        self._queue = []
        self._turn = {}

    def produce(self, topic, value=None, key=None, partition=-1, on_delivery=None, callback=None, timestamp=0, headers=None):
        if not isinstance(topic, str) or not topic:
            raise TypeError("topic must be a non-empty str")
        value, key = _bytes(value, "value"), _bytes(key, "key")
        headers = _headers(headers)
        c = cluster()
        topics = c.topics()
        if topic not in topics:
            c.create_topic(topic, 1, 1)   # brokers create a missing topic with 1 partition (auto.create.topics.enable)
            topics = c.topics()
        count = topics[topic]["partitions"]
        if partition is None or partition < 0:
            if key is None:
                partition = self._turn.get(topic, 0) % count
                self._turn[topic] = partition + 1
            else:
                partition = partition_for(key, count, self._partitioner)
        elif partition >= count:
            raise KafkaException(KafkaError(KafkaError._UNKNOWN_PARTITION, "Local: Unknown partition"))
        stamp = timestamp or now_ms()
        offset = c.log(topic, partition).append(stamp, key, value, headers)
        report = on_delivery or callback
        message = Message(topic, partition, offset, key, value, headers, stamp)
        self._queue.append((report, message))

    def poll(self, timeout=None):
        served = 0
        while self._queue:
            report, message = self._queue.pop(0)
            served += 1
            if report is not None:
                report(None, message)
        return served

    def flush(self, timeout=None):
        self.poll(0)
        return 0

    def purge(self, in_queue=True, in_flight=True, blocking=True):
        self._queue = []

    def list_topics(self, topic=None, timeout=-1):
        return _metadata(topic)

    def __len__(self):
        return len(self._queue)

    def __bool__(self):
        return True

    def _practice_only(self, *args, **kwargs):
        raise KafkaException(KafkaError(KafkaError._STATE, f"The practice version of Kafka on the labs site does not include transactions. {REAL}"))

    init_transactions = begin_transaction = commit_transaction = abort_transaction = send_offsets_to_transaction = _practice_only


# ---- consumer ------------------------------------------------------------------

class Consumer:
    """Reads records. Subscribe to join a consumer group, or assign partitions yourself."""

    def __init__(self, conf=None, **kwargs):
        conf = _config({**(conf or {}), **kwargs}, "consumer")
        if not conf.get("group.id"):
            raise ValueError("Failed to create consumer: group.id must be set")
        self._conf = conf
        self._group = conf["group.id"]
        self._client_id = conf.get("client.id", "rdkafka")
        reset = str(conf.get("auto.offset.reset", "latest")).lower()
        if reset in ("smallest", "beginning"):
            reset = "earliest"
        if reset in ("largest", "end"):
            reset = "latest"
        if reset not in ("earliest", "latest", "error"):
            raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f'Invalid value "{conf["auto.offset.reset"]}" for configuration property "auto.offset.reset"'))
        self._reset = reset
        self._auto_commit = str(conf.get("enable.auto.commit", True)).lower() not in ("false", "0")
        self._subscription, self._on_assign, self._on_revoke = [], None, None
        self._member, self._generation = None, 0
        self._assigned = []        # list of (topic, partition)
        self._positions = {}       # (topic, partition) -> next offset to read
        self._manual = False
        self._next = 0
        self._closed = False

    # ---- membership ---------------------------------------------------------
    def _check(self):
        if self._closed:
            raise RuntimeError("Consumer closed")

    def subscribe(self, topics, on_assign=None, on_revoke=None, on_lost=None):
        self._check()
        if isinstance(topics, str) or not all(isinstance(t, str) for t in topics):
            raise TypeError("expected list of topic unicode strings")
        if any(t.startswith("^") for t in topics):
            raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f"The practice version of Kafka on the labs site does not include topic patterns. {REAL}"))
        self._subscription, self._on_assign, self._on_revoke = list(topics), on_assign, on_revoke
        self._manual = False
        c = cluster()
        if self._member is None:
            self._member = c.join(self._group, self)
        else:
            c.rebalance(c.group(self._group))

    def unsubscribe(self):
        self._check()
        if self._member is not None:
            cluster().leave(self._group, self._member)
            self._member = None
        self._subscription, self._assigned, self._positions, self._generation = [], [], {}, 0

    def assign(self, partitions):
        self._check()
        if self._member is not None:
            self.unsubscribe()
        self._manual = True
        self._assigned, self._positions = [], {}
        for tp in partitions:
            key = (tp.topic, tp.partition)
            self._assigned.append(key)
            self._positions[key] = self._start(key, tp.offset)

    def incremental_assign(self, partitions):
        self._check()
        self._manual = True
        for tp in partitions:
            key = (tp.topic, tp.partition)
            if key not in self._assigned:
                self._assigned.append(key)
            self._positions[key] = self._start(key, tp.offset)

    def unassign(self):
        self._check()
        self._assigned, self._positions = [], {}

    def assignment(self):
        self._check()
        self._settle()
        return [TopicPartition(t, p) for t, p in self._assigned]

    def memberid(self):
        return self._member

    def _start(self, key, offset=OFFSET_STORED):
        """Where reading starts for a partition: a given offset, else the committed one, else auto.offset.reset."""
        log = cluster().log(*key)
        high = log.high()
        if offset is not None and offset >= 0:
            return offset
        if offset == OFFSET_BEGINNING:
            return 0
        if offset == OFFSET_END:
            return high
        committed = cluster().committed(self._group, *key)
        if committed is not None:
            return committed
        if self._reset == "error":
            return None
        return 0 if self._reset == "earliest" else high

    def _settle(self):
        """Pick up a new assignment after a rebalance. Like the real eager protocol, every partition is revoked,
        so reading starts again from the committed offsets."""
        if self._manual or self._member is None:
            return False
        group = cluster().alive(self._group)
        if group.generation == self._generation:
            return False
        if self._generation and self._on_revoke:
            self._on_revoke(self, [TopicPartition(t, p) for t, p in self._assigned])
        if self._auto_commit and self._positions:
            self._commit_positions()
        self._generation = group.generation
        self._assigned = list(group.assignment.get(self._member, []))
        self._positions = {key: self._start(key) for key in self._assigned}
        self._next = 0
        if self._on_assign:
            self._on_assign(self, [TopicPartition(t, p) for t, p in self._assigned])
        return True

    # ---- reading ------------------------------------------------------------
    def poll(self, timeout=None):
        self._check()
        if not self._manual and self._member is None:
            return None
        if self._settle():
            # Joining a group, or a rebalance, takes a moment: like a real consumer, this poll returns nothing.
            return None
        count = len(self._assigned)
        for step in range(count):
            key = self._assigned[(self._next + step) % count]
            position = self._positions.get(key)
            log = cluster().log(*key)
            if position is None:
                self._next = (self._next + step + 1) % count
                return Message(key[0], key[1], -1, None, None, None, None,
                               KafkaError(KafkaError._NO_OFFSET, "Local: No offset stored", fatal=False))
            log.sync()
            if position < len(log.records):
                stamp, k, v, headers = log.records[position]
                self._positions[key] = position + 1
                self._next = (self._next + step + 1) % count
                if self._auto_commit:
                    cluster().commit(self._group, {key: position + 1})
                return Message(key[0], key[1], position, k, v, headers, stamp)
        return None

    def consume(self, num_messages=1, timeout=-1):
        if not isinstance(num_messages, int) or num_messages < 1 or num_messages > 1000000:
            raise ValueError("num_messages must be between 0 and 1000000 (1M)")
        found = []
        while len(found) < num_messages:
            message = self.poll(0)
            if message is None:
                break
            found.append(message)
        return found

    def seek(self, partition):
        self._check()
        self._settle()
        key = (partition.topic, partition.partition)
        if key not in self._assigned:
            raise KafkaException(KafkaError(KafkaError._STATE, "Local: Erroneous state: the partition is not assigned to this consumer"))
        self._positions[key] = self._start(key, partition.offset)

    def position(self, partitions):
        self._check()
        self._settle()
        found = []
        for tp in partitions:
            position = self._positions.get((tp.topic, tp.partition))
            found.append(TopicPartition(tp.topic, tp.partition, OFFSET_INVALID if position is None else position))
        return found

    def get_watermark_offsets(self, partition, timeout=None, cached=False):
        self._check()
        topics = cluster().topics()
        if partition.topic not in topics or not 0 <= partition.partition < topics[partition.topic]["partitions"]:
            raise KafkaException(KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART, "Broker: Unknown topic or partition"))
        return (0, cluster().log(partition.topic, partition.partition).high())

    def committed(self, partitions, timeout=None):
        self._check()
        found = []
        for tp in partitions:
            offset = cluster().committed(self._group, tp.topic, tp.partition)
            found.append(TopicPartition(tp.topic, tp.partition, OFFSET_INVALID if offset is None else offset))
        return found

    # ---- committing ---------------------------------------------------------
    def _commit_positions(self):
        offsets = {key: pos for key, pos in self._positions.items() if pos is not None}
        if offsets:
            cluster().commit(self._group, offsets)
        return offsets

    def commit(self, message=None, offsets=None, asynchronous=True):
        self._check()
        if message is not None and offsets is not None:
            raise ValueError("Commit with both message and offsets is not allowed")
        if message is not None:
            if message.error() is not None:
                raise KafkaException(KafkaError(KafkaError._INVALID_ARG, "Cannot commit offsets for message with error"))
            done = {(message.topic(), message.partition()): message.offset() + 1}
            cluster().commit(self._group, done)
        elif offsets is not None:
            done = {(tp.topic, tp.partition): tp.offset for tp in offsets}
            cluster().commit(self._group, done)
        else:
            self._settle()
            done = self._commit_positions()
            if not done:
                raise KafkaException(KafkaError(KafkaError._NO_OFFSET, "Local: No offset stored"))
        if asynchronous:
            return None
        return [TopicPartition(t, p, o) for (t, p), o in done.items()]

    def store_offsets(self, message=None, offsets=None):
        raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f"The practice version of Kafka on the labs site does not include store_offsets. Use commit(message=...). {REAL}"))

    def close(self):
        if self._closed:
            return
        if self._member is not None:
            self._settle()
            if self._auto_commit:
                self._commit_positions()
            if self._on_revoke and self._assigned:
                self._on_revoke(self, [TopicPartition(t, p) for t, p in self._assigned])
            member, self._member = self._member, None
            self._closed = True
            cluster().leave(self._group, member)
        self._closed = True

    def list_topics(self, topic=None, timeout=-1):
        self._check()
        return _metadata(topic)

    def pause(self, partitions):
        raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f"The practice version of Kafka on the labs site does not include pause and resume. {REAL}"))

    resume = pause

    def consumer_group_metadata(self):
        raise KafkaException(KafkaError(KafkaError._STATE, f"The practice version of Kafka on the labs site does not include transactions. {REAL}"))
