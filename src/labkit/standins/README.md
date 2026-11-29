# Practice versions of tools

Some tools cannot be installed in a browser: PyTorch, TensorFlow, Airflow, dbt, Chroma, LangGraph. For those, the labs site loads a small practice version from this folder that behaves the same as the real tool for everything the lab uses.

A lab lists them in `lab.toml`:

```toml
standins = ["torch"]
```

Rules:
- A practice version is importable under the real name (`torch.py` or a `torch/` package here).
- The same checks and the same solution must pass with the real tool and with the practice version. Prove both.
- Anything the practice version does not support must fail with a plain message that names the feature and says it is in the real tool, never with a confusing error.
- It is never used in a terminal. There the real tool is installed. Authors can force it for testing with `LAB_STANDINS=1`.

## pyspark

Used by d5-01 and d5-02 (lab.toml: `standins = ["pyspark"]`, `packages = ["duckdb", "pyarrow"]`, `group = "spark"`). Imports as `from pyspark.sql import SparkSession, functions as F, Window, Row`, plus `pyspark.sql.types`, `pyspark.sql.window` and `pyspark.errors`. Verified against pyspark 4.3.0 on Java 21: the same comparison script prints the same output with both, in a terminal and in the browser's Python.

How it works: a DataFrame is an Arrow table plus a partition number for every row, and each transformation is one DuckDB query over it. Placement follows Spark exactly where a lab can see it:
- `createDataFrame` from a list slices the rows the way `SparkContext.parallelize` batches them (12,000 rows on `local[4]` give `[3072, 3072, 3072, 2784]`); `spark.range` splits evenly.
- `repartition(n, cols)` uses Spark's Murmur3 hash (seed 42) and `pmod`, so `F.hash` and the partition of every key match Spark. `repartition(n)` is round robin, starting where Spark's `XORShiftRandom(partition)` starts, so the sizes match. `coalesce(n)` merges neighbouring partitions as Spark does.
- `F.rand(seed)` reproduces Spark's values (XORShiftRandom seeded with the seed plus the partition index).
- groupBy, join, orderBy, distinct and windows shuffle by Murmur3 to `spark.sql.shuffle.partitions`, then, with adaptive query execution on (the default), merge small partitions the way AQE does (small data ends in one partition, as in Spark). Sizes after an AQE shuffle are approximate, so checks should not depend on them.
- `spark.read.parquet` discovers `key=value` folders, infers their types and packs files into read partitions with Spark's size rules. `df.write.mode(...).partitionBy(...).parquet(path)` writes `part-00000-<uuid>.c000.snappy.parquet` files and `_SUCCESS` (no `.crc` files), with errorifexists, overwrite (static, or dynamic with `partitionOverwriteMode`), append and ignore.

Included: the SparkSession builder and conf, `sparkContext.defaultParallelism`, `createDataFrame` (lists of tuples, dicts, Rows or a pandas DataFrame; DDL string, list or StructType schemas, with Spark's type checks), `select`, `selectExpr`, `withColumn(s)`, `withColumnRenamed`, `drop`, `filter` and `where` (Column or SQL text), `groupBy().agg/count/sum/avg/min/max`, `agg`, `join` (inner, left, right, full, semi, anti, cross; on names or conditions), `orderBy`, `limit`, `distinct`, `dropDuplicates`, `union` and `unionByName`, `repartition`, `coalesce`, `na.fill` and `na.drop`, `collect`, `count`, `first`, `take`, `show` (Spark's layout), `printSchema`, `dtypes`, `explain` (a simplified physical plan without expression ids), `toPandas`, `createOrReplaceTempView` and `spark.sql` (SELECT over temporary views, run by DuckDB), and `df.rdd` for looking at partitions (`getNumPartitions`, `glom`, `map`, `collect`). Column operators, `when` and `otherwise`, `cast` (which truncates like Spark), `isin`, `between`, `like`, sorting with nulls first or last, and the common functions: aggregates, `round` (half up, like Spark), dates, strings, `hash`, `spark_partition_id`, `rand`, `udf`, and window functions (`row_number`, `rank`, `dense_rank`, `lag`, `lead`, and aggregates over a window with Spark's default RANGE frame or `rowsBetween`). Errors use Spark's error classes, for example `[UNRESOLVED_COLUMN.WITH_SUGGESTION]`, `[CANNOT_CONVERT_COLUMN_INTO_BOOL]` and `[AGGREGATE_FUNCTION_WITH_NONDETERMINISTIC_EXPRESSION]`.

Not included (each says so in a plain sentence): cluster masters, Hive, Spark Connect, streaming, `saveAsTable`, pivot, sampling, struct and map columns, `spark.udf.register`, and Spark SQL functions that DuckDB spells differently inside `spark.sql` text.

## airflow (unchanged by Section 6)

d6-01 uses the practice Airflow as it is: DAG settings (`schedule`, `catchup`, `max_active_runs`, `tags`, `default_args` with `retries`, `retry_delay` and `execution_timeout`), PythonOperator, and `>>` with lists. It gives the same attributes as apache-airflow 3.4.0. d6-02 does not use Airflow.

## deltalake (Section 2, lab d2-03)

A practice `deltalake` (delta-rs 1.7 API) that writes a real Delta table: Parquet files written with pyarrow and a `_delta_log` of zero-padded JSON commits (commitInfo, protocol, metaData with schemaString, add and remove with partitionValues, size and stats), so members can open both. Included: `write_deltalake` (modes error, append, overwrite and ignore; `schema_mode` merge and overwrite; `partition_by`) and `DeltaTable` with `version()`, `history()`, `schema()`, `metadata()`, `protocol()`, `file_uris()`, `to_pyarrow_table()`, `to_pandas()`, `count()`, `load_as_version()`, `update_incremental()`, `delete(predicate)` and `is_deltatable()`, plus `deltalake.exceptions`. Schema enforcement casts as delta-rs does: safe casts pass, impossible casts fail with the real message, and missing or extra columns fail unless schema evolution is asked for. In a terminal the real `deltalake` is installed (`data` group in data-labs), and d2-03's checks and solution pass with both.

## practice_dbt: dbtRunner (Section 4, labs d4-01 to d4-03)

practice_dbt also has `dbtRunner`, used by d4-01 to d4-03 as `from practice_dbt import dbtRunner`. It reads a real dbt project folder (dbt_project.yml, profiles.yml with a DuckDB path, models/, tests/) and runs run, test, build and parse against a DuckDB file. It includes sources, ref(), source(), var(), {{ this }}, view, table and incremental models with is_incremental(), unique_key (delete+insert or append), --full-refresh, --vars, folder configs, the four generic tests on models and sources, singular tests, descriptions, dbt build's skip rule, and target/manifest.json with parent_map and child_map. merge, ephemeral, YAML config:, freshness and other commands fail with a message saying they are in the real dbt. The existing `build()` used by s3-09 is unchanged.

## confluent_kafka and kafka_connect (Section 3, labs d3-01 to d3-04)

Kafka is a cluster of servers, so there is nothing a check could install and start. These two practice versions are used on the labs site and in a terminal. Checks call `labkit.practice.use("confluent_kafka", ...)`, which imports the practice version even when the real package is installed, and members run a Kafka lab's file with `uv run python -m labkit.practice labs/<lab>/exercise.py` (a new module, `labkit/practice.py`).

`confluent_kafka` has the real client's names: `Producer` (produce with key, value, partition, headers and on_delivery; poll; flush), `Consumer` (subscribe with on_assign and on_revoke, assign, poll, consume, commit with message or offsets, committed, position, seek, get_watermark_offsets, assignment, close), `TopicPartition`, `Message`, `KafkaError`, `KafkaException`, the `OFFSET_*` constants, and `confluent_kafka.admin` with `AdminClient` (create_topics, delete_topics, list_topics, returning futures) and `NewTopic`. Behind it is a practice cluster of three brokers that keeps its data on disk in `kafka-logs/` (one JSON-lines log per partition, `__topics.json`, `__consumer_offsets.json`). Keys go to partitions with librdkafka's default hash (CRC32, `consistent_random`) or Java's murmur2 (`murmur2_random`), so the same keys land in the same partitions as on a real cluster. Consumer groups use the range assignor with eager rebalancing (positions go back to the committed offsets), a consumer's first poll after a join or rebalance returns None as a real join does, a consumer that is closed or garbage-collected leaves its group, deleting a topic removes its committed offsets, and a missing topic is created with 1 partition on first produce. d3-01 and d3-02's solutions were also run unchanged against Apache Kafka 4.1.0 in Docker with confluent-kafka 2.16.2 and printed the same lines. Not included: transactions, Avro and the schema registry, topic patterns, pause and resume, create_partitions, store_offsets.

`kafka_connect.ConnectClient(base_url)` is the Connect worker's REST API (GET, POST, PUT and DELETE on /connectors, /connectors/{name}, /config, /status, /restart, /pause, /resume, /connector-plugins) with the real status codes and replies, plus one practice-only call, `run_tasks()`, that does one round of work. Two connector classes: `io.debezium.connector.postgresql.PostgresConnector` reading a DuckDB file that stands in for Postgres (snapshot as op "r", then c, u and d events with before and after, tombstones, one topic per table; it compares the table with its last round, so two changes to a row between rounds arrive as one), and `io.confluent.connect.s3.S3SinkConnector` with JsonFormat, writing `s3/<bucket>/<topics.dir>/<topic>/partition=<p>/<topic>+<p>+<offset>.json` every `flush.size` records and committing its group's offsets, with `behavior.on.null.values` fail or ignore. Other connector classes are refused with the real 400 reply and a plain sentence.
