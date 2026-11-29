"""The practice admin client: create, delete and list topics, as confluent_kafka.admin does."""

import concurrent.futures

from .. import KafkaError, KafkaException, _config, _metadata
from .._broker import REAL, cluster


def __getattr__(name):
    if name.startswith("__"):
        raise AttributeError(name)
    raise AttributeError(f"The practice version of confluent_kafka.admin on the labs site does not include `{name}`. {REAL}")


class NewTopic:
    def __init__(self, topic, num_partitions=-1, replication_factor=-1, replica_assignment=None, config=None):
        self.topic, self.num_partitions, self.replication_factor = topic, num_partitions, replication_factor
        self.replica_assignment, self.config = replica_assignment, dict(config or {})

    def __repr__(self):
        return f"NewTopic(topic={self.topic},num_partitions={self.num_partitions})"


def _future(result=None, error=None):
    future = concurrent.futures.Future()
    if error is not None:
        future.set_exception(KafkaException(error))
    else:
        future.set_result(result)
    return future


class AdminClient:
    def __init__(self, conf=None, **kwargs):
        self._conf = _config({**(conf or {}), **kwargs}, "admin client")

    def create_topics(self, new_topics, operation_timeout=0, request_timeout=None, validate_only=False):
        if not isinstance(new_topics, list) or not new_topics:
            raise ValueError("Expected non-empty list of NewTopic objects")
        found = {}
        c = cluster()
        for topic in new_topics:
            if not isinstance(topic, NewTopic):
                raise TypeError("Expected list of NewTopic objects")
            partitions = 1 if topic.num_partitions == -1 else topic.num_partitions
            replication = 1 if topic.replication_factor == -1 else topic.replication_factor
            if topic.topic in c.topics():
                found[topic.topic] = _future(error=KafkaError(KafkaError.TOPIC_ALREADY_EXISTS, f"Topic '{topic.topic}' already exists."))
            elif partitions < 1:
                found[topic.topic] = _future(error=KafkaError(KafkaError.INVALID_PARTITIONS, "Number of partitions must be larger than 0."))
            elif replication > 3:
                found[topic.topic] = _future(error=KafkaError(KafkaError.INVALID_REPLICATION_FACTOR,
                    f"Unable to replicate the partition {replication} time(s): The target replication factor of {replication} cannot be reached because only 3 broker(s) are registered."))
            else:
                if not validate_only:
                    c.create_topic(topic.topic, partitions, replication)
                found[topic.topic] = _future(None)
        return found

    def delete_topics(self, topics, operation_timeout=0, request_timeout=None):
        if not isinstance(topics, list) or not topics:
            raise ValueError("Expected non-empty list of topic strings")
        found = {}
        c = cluster()
        for name in topics:
            if name in c.topics():
                c.delete_topic(name)
                found[name] = _future(None)
            else:
                found[name] = _future(error=KafkaError(KafkaError.UNKNOWN_TOPIC_OR_PART, "Broker: Unknown topic or partition"))
        return found

    def list_topics(self, topic=None, timeout=-1):
        return _metadata(topic)

    def create_partitions(self, new_partitions, **kwargs):
        raise KafkaException(KafkaError(KafkaError._INVALID_ARG, f"The practice version of Kafka on the labs site does not include create_partitions. {REAL}"))
