"""A practice runner that stands in for dbt on the labs site, where dbt cannot be installed.

It does what dbt does for lab s3-09: it loads the seed CSV into DuckDB (the real DuckDB), resolves
{{ ref('...') }} in each model, builds the models as tables in dependency order, and runs the tests
declared in schema.yml. It reports each step the way dbt prints it. On your own machine the lab's
run_dbt.py uses the real dbt instead.

Included: ref(), {{ config(materialized='table' or 'view') }}, {# comments #}, and the four built-in
tests: unique, not_null, accepted_values and relationships.

It also has `dbtRunner`, a practice version of dbt's Python API (`from dbt.cli.main import dbtRunner`),
used by the Data Platform labs d4-01 to d4-03. It reads a real dbt project folder (dbt_project.yml,
profiles.yml, models/, tests/) and runs `dbt run`, `dbt test` and `dbt build` against a DuckDB file. It
includes sources, ref(), source(), var(), {{ this }}, view, table and incremental models with
is_incremental(), unique_key (delete+insert, as dbt-duckdb does), --full-refresh, --vars, +materialized
for the project and for folders in dbt_project.yml, the four built-in tests on models and sources,
singular tests in tests/, descriptions, the build order of `dbt build` (a model waits for every test on
the models and sources above it, and is skipped when one fails), and target/manifest.json with
parent_map and child_map.
"""

import csv
import datetime
import re
from pathlib import Path

import duckdb
import yaml

PROJECT = "shop"
REAL = "It is in the real dbt: see Go further in this lab."
REF = r"ref\(\s*(['\"])([^'\"]+)\1\s*\)"


class Problem(Exception):
    """dbt could not read the project. Nothing is built."""


def __getattr__(name: str):
    if name.startswith("__"):
        raise AttributeError(name)
    raise AttributeError(f"The practice version of dbt on the labs site does not include `{name}`. {REAL}")


def _line(position: int, total: int, text: str, tag: str) -> None:
    left = f"{position} of {total} {text} "
    print(left + "." * max(3, 78 - len(left)) + f" [{tag}]")


def _summary(counts: dict, details: list) -> None:
    errors = counts["ERROR"]
    print(f"\nCompleted with {errors} error{'' if errors == 1 else 's'}:" if errors else "\nCompleted successfully")
    for detail in details:
        print(f"\n{detail}")
    print(f"\nDone. PASS={counts['PASS']} WARN=0 ERROR={errors} SKIP={counts['SKIP']} TOTAL={sum(counts.values())}")


def _first_line(err: Exception) -> str:
    return "\n  ".join(str(err).strip().splitlines())


# ---- reading the project ---------------------------------------------------

def _compile(name: str, text: str, known: dict) -> tuple:
    """Turn a model's Jinja into plain SQL. Returns the SQL, what it depends on, and how it is stored."""
    depends, kind = [], "table"
    text = re.sub(r"\{#.*?#\}", "", text, flags=re.S)

    def config(match):
        nonlocal kind
        found = re.fullmatch(r"\s*materialized\s*=\s*['\"](table|view)['\"]\s*", match.group(1))
        if not found:
            raise Problem(f"The practice version of dbt on the labs site only includes config(materialized='table') and config(materialized='view'). {name}.sql has: config({match.group(1).strip()}). {REAL}")
        kind = found.group(1)
        return ""

    def ref(match):
        target = match.group(2)
        if target not in known:
            raise Problem(f"Compilation Error\n  Model 'model.{PROJECT}.{name}' (models/{name}.sql) depends on a node named '{target}' which was not found")
        node = f"{known[target]}.{PROJECT}.{target}"
        if node not in depends:
            depends.append(node)
        return f'"main"."{target}"'

    text = re.sub(r"\{\{\s*config\((.*?)\)\s*\}\}", config, text, flags=re.S)
    text = re.sub(r"\{\{\s*" + REF + r"\s*\}\}", ref, text)
    left = re.search(r"\{\{.*?\}\}|\{%.*?%\}|\{\{|\{%", text, flags=re.S)
    if left:
        raise Problem(f"The practice version of dbt on the labs site does not include this piece of Jinja in {name}.sql: {left.group(0)}\n"
                      f"It includes {{{{ ref('...') }}}}, {{{{ config(materialized='...') }}}} and {{# comments #}}. {REAL}")
    return text, depends, kind


def _order(depends: dict) -> list:
    """Model names with every model after the ones it depends on. Ties go in alphabetical order."""
    done, left = [], sorted(depends)
    while left:
        ready = [name for name in left if all(node.split(".")[-1] in done or node.startswith("seed.") for node in depends[name])]
        if not ready:
            # Leave out the models that only wait for the loop, so the message names the loop itself.
            while any(not any(f"model.{PROJECT}.{name}" in depends[other] for other in left) for name in left):
                left = [name for name in left if any(f"model.{PROJECT}.{name}" in depends[other] for other in left)]
            raise Problem("Compilation Error\n  Found a cycle: " + " --> ".join(f"model.{PROJECT}.{name}" for name in left))
        done.append(ready[0])
        left.remove(ready[0])
    return done


def _tests(text: str, known: dict) -> list:
    """The tests in schema.yml, as dicts with kind, model, column, arguments and what they depend on."""
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        where = f"\n    Syntax error near line {mark.line + 1}" if mark else ""
        raise Problem(f"Parsing Error\n  Error reading {PROJECT}: schema.yml - Runtime Error{where}\n    Raw Error:\n    " + "\n    ".join(str(err).splitlines())) from None
    if not isinstance(data, dict):
        raise Problem("Parsing Error\n  The schema file at models/schema.yml is invalid because it is not a set of keys such as `version:` and `models:`")
    if "models" not in data:
        return []
    if not isinstance(data["models"], list):
        raise Problem("Parsing Error\n  The schema file at models/schema.yml is invalid because the value of 'models' is not a list")
    found, seen = [], set()
    for entry in data["models"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise Problem(f"Parsing Error\n  Invalid models config given in models/schema.yml: every item under `models:` needs a `name`. Found: {entry!r}")
        model = entry["name"]
        if model in seen:
            raise Problem(f"Compilation Error\n  dbt found two schema.yml entries for the same resource named {model}. Resources and their associated columns may only be described a single time. To fix this, remove one of the resource entries for {model} in this file:\n   - models/schema.yml")
        seen.add(model)
        if known.get(model) != "model":
            print(f"[WARNING]: Did not find matching node for patch with name '{model}' in the 'models' section of file 'models/schema.yml'")
            continue
        columns = entry.get("columns") or []
        if not isinstance(columns, list) or any(not isinstance(column, dict) or "name" not in column for column in columns):
            raise Problem(f"Parsing Error\n  Invalid models config given in models/schema.yml: `columns` of {model} must be a list of items that each have a `name`")
        for column in [{**entry, "name": None}] + columns:
            listed = (column.get("data_tests") or []) + (column.get("tests") or []) if isinstance(column.get("data_tests") or [], list) and isinstance(column.get("tests") or [], list) else None
            if listed is None:
                raise Problem(f"Parsing Error\n  Invalid test config given in models/schema.yml: `data_tests` of {model} must be a list, with each test on its own line starting with a dash")
            for item in listed:
                kind, arguments = (item, {}) if isinstance(item, str) else next(iter(item.items())) if isinstance(item, dict) and len(item) == 1 else (None, None)
                if kind is None:
                    raise Problem(f"Parsing Error\n  Invalid test config given in models/schema.yml: a test is a name such as `unique`, or a name with its arguments. Found: {item!r}")
                arguments = dict(arguments or {})
                arguments.update(arguments.pop("arguments", None) or {})
                depends = [f"model.{PROJECT}.{model}"]
                to = re.fullmatch(REF, str(arguments.get("to", "")).strip())
                if kind == "relationships" and to:
                    if to.group(2) not in known:
                        raise Problem(f"Compilation Error\n  Test on '{model}' (models/schema.yml) depends on a node named '{to.group(2)}' which was not found")
                    arguments["to"] = to.group(2)
                    depends.insert(0, f"{known[to.group(2)]}.{PROJECT}.{to.group(2)}")
                suffix = "__".join(str(value) for value in arguments.get("values", [])) if kind == "accepted_values" else ""
                found.append({"kind": kind, "model": model, "column": column["name"], "arguments": arguments, "depends": tuple(depends),
                              "name": "_".join(part for part in (kind, model, column["name"], suffix and "_" + suffix) if part)})
    return sorted(found, key=lambda test: test["name"])


# ---- running it ------------------------------------------------------------

def _column_type(values: list) -> tuple:
    """The DuckDB type for one CSV column, and the function that converts its text."""
    filled = [value for value in values if value != ""]
    for kind, convert in (("integer", int), ("double", float), ("date", datetime.date.fromisoformat)):
        try:
            for value in filled:
                convert(value)
            return kind, convert
        except ValueError:
            continue
    return "varchar", str


def _seed(connection, path: Path) -> int:
    with open(path, newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    header, rows = rows[0], rows[1:]
    kinds = [_column_type([row[i] for row in rows]) for i in range(len(header))]
    connection.execute(f'create or replace table "main"."{path.stem}" (' + ", ".join(f'"{name}" {kind}' for name, (kind, _) in zip(header, kinds)) + ")")
    for row in rows:
        values = [None if value == "" else convert(value) for value, (_, convert) in zip(row, kinds)]
        connection.execute(f'insert into "main"."{path.stem}" values (' + ", ".join("?" for _ in values) + ")", values)
    return len(rows)


def _failures(connection, test: dict) -> int:
    """How many rows fail a test. The SQL is the same as dbt's own."""
    kind, column, arguments, table = test["kind"], test["column"], test["arguments"], f'"main"."{test["model"]}"'
    if kind == "not_null":
        sql, values = f"select count(*) from {table} where {column} is null", []
    elif kind == "unique":
        sql, values = f"select count(*) from (select {column} from {table} where {column} is not null group by {column} having count(*) > 1)", []
    elif kind == "accepted_values":
        values = [str(value) for value in arguments["values"]]
        sql = f"select count(*) from (select distinct {column} as value_field from {table}) where value_field::varchar not in ({', '.join('?' for _ in values)})"
    elif kind == "relationships":
        sql, values = (f'select count(*) from (select {column} as from_field from {table} where {column} is not null) child '
                       f'left join (select {arguments["field"]} as to_field from "main"."{arguments["to"]}") parent on child.from_field = parent.to_field where parent.to_field is null'), []
    else:
        raise LookupError(f"'test_{kind}' is undefined. dbt has no test called `{kind}`. The built-in tests are unique, not_null, accepted_values and relationships.")
    return connection.execute(sql, values).fetchone()[0]


def build(project: dict, folder, seed_file: str, files: list) -> dict:
    """Run dbt seed, dbt run and dbt test on the lab's files, filling in `project` for the lab's checks."""
    folder = Path(folder)
    seed = Path(seed_file).stem
    sources = {Path(name).stem: (folder / name).read_text(encoding="utf-8") for name in files if name.endswith(".sql")}
    known = {seed: "seed", **{name: "model" for name in sources}}
    print("Running with the practice version of dbt")
    try:
        compiled = {name: _compile(name, text, known) for name, text in sources.items()}
        order = _order({name: depends for name, (_, depends, _) in compiled.items()})
        tests = []
        for name in files:
            if name.endswith((".yml", ".yaml")):
                tests += _tests((folder / name).read_text(encoding="utf-8"), known)
    except Problem as err:
        project["problem"] = f"dbt could not read the project:\n{err}"
        return project
    found = f"Found {len(order)} model{'' if len(order) == 1 else 's'}, 1 seed, {len(tests)} data test{'' if len(tests) == 1 else 's'}\n"
    connection = duckdb.connect(":memory:")

    print(f"\n$ dbt seed\n{found}")
    _line(1, 1, f"START seed file main.{seed}", "RUN")
    try:
        _line(1, 1, f"OK loaded seed file main.{seed}", f"INSERT {_seed(connection, folder / seed_file)}")
        _summary({"PASS": 1, "ERROR": 0, "SKIP": 0}, [])
    except Exception as err:
        _line(1, 1, f"ERROR loading seed file main.{seed}", "ERROR")
        _summary({"PASS": 0, "ERROR": 1, "SKIP": 0}, [f"[ERROR]: in seed {seed} ({seed_file})\n  {_first_line(err)}"])
        project["problem"] = f"dbt could not load the seed data. If you changed {seed_file}, put it back as it was."
        return project

    print(f"\n$ dbt run\n{found}")
    counts, details = {"PASS": 0, "ERROR": 0, "SKIP": 0}, []
    for position, name in enumerate(order, 1):
        sql, depends, kind = compiled[name]
        project["depends"][name] = depends
        if any(project["models"].get(node.split(".")[-1], ("success",))[0] != "success" for node in depends):
            project["models"][name] = ("skipped", "")
            counts["SKIP"] += 1
            _line(position, len(order), f"SKIP relation main.{name}", "SKIP")
            continue
        _line(position, len(order), f"START sql {kind} model main.{name}", "RUN")
        try:
            connection.execute(f'drop view if exists "main"."{name}"' if kind == "table" else f'drop table if exists "main"."{name}"')
            connection.execute(f'create or replace {kind} "main"."{name}" as (\n{sql}\n)')
            project["models"][name] = ("success", "OK")
            counts["PASS"] += 1
            _line(position, len(order), f"OK created sql {kind} model main.{name}", "OK")
        except duckdb.Error as err:
            message = f"Runtime Error in model {name} (models/{name}.sql)\n  {_first_line(err)}"
            project["models"][name] = ("error", message)
            counts["ERROR"] += 1
            details.append(f"[ERROR]: in model {name} (models/{name}.sql)\n  {message}")
            _line(position, len(order), f"ERROR creating sql {kind} model main.{name}", "ERROR")
    if order:
        _summary(counts, details)
    else:
        print("Nothing to do. No model has any SQL yet.")

    print(f"\n$ dbt test\n{found}")
    counts, details = {"PASS": 0, "ERROR": 0, "SKIP": 0}, []
    for position, test in enumerate(tests, 1):
        key = (test["kind"], test["column"], test["depends"])
        project["tests"].append(key)
        _line(position, len(tests), f"START test {test['name']}", "RUN")
        try:
            failures = _failures(connection, test)
        except Exception as err:
            project["test_results"][key] = ("error", None)
            counts["ERROR"] += 1
            details.append(f"[ERROR]: in test {test['name']} (models/schema.yml)\n  Runtime Error in test {test['name']} (models/schema.yml)\n  {_first_line(err)}")
            _line(position, len(tests), f"ERROR {test['name']}", "ERROR")
            continue
        project["test_results"][key] = ("fail" if failures else "pass", failures)
        counts["ERROR" if failures else "PASS"] += 1
        if failures:
            details.append(f"[ERROR]: in test {test['name']} (models/schema.yml)\n  Got {failures} result{'' if failures == 1 else 's'}, configured to fail if != 0")
        _line(position, len(tests), f"FAIL {failures} {test['name']}" if failures else f"PASS {test['name']}", f"FAIL {failures}" if failures else "PASS")
    if tests:
        _summary(counts, details)
    else:
        print("Nothing to do. schema.yml declares no tests for these models.")

    for name, (status, _) in project["models"].items():
        if status == "success":
            result = connection.execute(f'select * from "main"."{name}" order by 1')
            columns = [column[0].lower() for column in result.description]
            project["tables"][name] = [dict(zip(columns, row)) for row in result.fetchall()]
    connection.close()
    return project


# ===========================================================================
# dbtRunner: a practice version of dbt's Python API, for the Data Platform labs d4-01 to d4-03.
# It is used in place of `from dbt.cli.main import dbtRunner`, and reads a real dbt project folder.
# Nothing above this line uses it, so lab s3-09 and build() work as they always have.
# ===========================================================================

import ast as _ast
import hashlib as _hashlib
import json as _json
import os as _os
from types import SimpleNamespace as _NS

_IF = r"\{%-?\s*if\s+is_incremental\(\)\s*-?%\}(.*?)(?:\{%-?\s*else\s*-?%\}(.*?))?\{%-?\s*endif\s*-?%\}"
_CONFIG_KEYS = {"materialized": ("view", "table", "incremental"), "unique_key": None, "incremental_strategy": ("append", "delete+insert")}
_FLAGS_WITH_VALUE = {"--project-dir", "--profiles-dir", "--log-path", "--target-path", "--vars", "--threads"}
_FLAGS = {"--no-use-colors", "--use-colors", "--no-version-check", "-q", "--quiet", "--full-refresh", "--no-partial-parse",
          "--no-send-anonymous-usage-stats", "--no-print"}


class _Status(str):
    """Like dbt's RunStatus and TestStatus: a string with a .value."""

    @property
    def value(self) -> str:
        return str(self)


class dbtRunnerResult:
    def __init__(self, success: bool, exception=None, result=None):
        self.success = success
        self.exception = exception
        self.result = result


def _md5(text: str) -> str:
    return _hashlib.md5(text.encode("utf-8")).hexdigest()


def _test_names(test_type: str, model: str, args: dict) -> tuple:
    """dbt's own rule for naming a generic test: (name, unique_id suffix)."""
    flat = []
    for key in sorted(args):
        value = args[key]
        parts = list(value.values()) if isinstance(value, dict) else list(value) if isinstance(value, (list, tuple)) else [value]
        flat.extend(str(part) for part in parts)
    unique = "__".join(re.sub("[^0-9a-zA-Z_]+", "_", part) for part in flat)
    full = f"{test_type}_{model}_{unique}"
    return full, _md5(full)[:10]


def _expression(expr: str, where: str) -> tuple:
    """One {{ ... }} as (function, args, kwargs). Only the pieces of Jinja the labs use are included."""
    shown = "{{ " + expr.strip() + " }}"
    try:
        tree = _ast.parse(expr.strip(), mode="eval").body
    except SyntaxError:
        raise Problem(f"Compilation Error in {where}\n  dbt could not read this piece of Jinja: {shown}") from None
    if isinstance(tree, _ast.Name) and tree.id == "this":
        return ("this", [], {})
    if isinstance(tree, _ast.Call) and isinstance(tree.func, _ast.Name) and tree.func.id in ("ref", "source", "var", "config", "is_incremental"):
        try:
            args = [_ast.literal_eval(a) for a in tree.args]
            kwargs = {k.arg: _ast.literal_eval(k.value) for k in tree.keywords}
        except ValueError:
            raise Problem(f"Compilation Error in {where}\n  The practice version of dbt takes only plain text, numbers and lists inside {tree.func.id}(): {shown}") from None
        fn = tree.func.id
        if fn == "ref" and (len(args) != 1 or kwargs or not isinstance(args[0], str)):
            raise Problem(f"Compilation Error in {where}\n  ref() takes the name of one model, in quotes: {{{{ ref('stg_orders') }}}}. Found: {shown}")
        if fn == "source" and (len(args) != 2 or kwargs or not all(isinstance(a, str) for a in args)):
            raise Problem(f"Compilation Error in {where}\n  source() takes two names in quotes, the source and the table: {{{{ source('raw', 'orders') }}}}. Found: {shown}")
        if fn == "var" and not (1 <= len(args) <= 2 and isinstance(args[0], str)) or fn == "var" and kwargs:
            raise Problem(f"Compilation Error in {where}\n  var() takes the name of a variable in quotes, and a default if you want one: {{{{ var('batch', 0) }}}}. Found: {shown}")
        return (fn, args, kwargs)
    raise Problem(f"The practice version of dbt on the labs site does not include this piece of Jinja in {where}: {shown}\n"
                  f"It includes ref(), source(), config(), var(), this and {{% if is_incremental() %}} ... {{% endif %}}. {REAL}")


def _jinja_parts(text: str, where: str) -> tuple:
    """Every {{ ... }} in a file, read before any branch is chosen, as dbt's parser does."""
    text = re.sub(r"\{#.*?#\}", "", text, flags=re.S)
    found = [_expression(expr, where) for expr in re.findall(r"\{\{(.*?)\}\}", text, flags=re.S)]
    without_if = re.sub(_IF, "", text, flags=re.S)
    left = re.search(r"\{%.*?%\}|\{%", without_if, flags=re.S)
    if left:
        raise Problem(f"The practice version of dbt on the labs site does not include this piece of Jinja in {where}: {left.group(0)}\n"
                      f"It includes {{% if is_incremental() %}}, an optional {{% else %}} and {{% endif %}}. {REAL}")
    if re.search(r"\{\{|\}\}", re.sub(r"\{\{(.*?)\}\}", "", without_if, flags=re.S)):
        raise Problem(f"Compilation Error in {where}\n  A {{{{ has no matching }}}}, or the other way round.")
    return text, found


def _expression_list(text: str, where: str) -> list:
    """The {{ ... }} that dbt renders when is_incremental() is true."""
    text = re.sub(_IF, lambda m: m.group(1), text, flags=re.S)
    return [_expression(expr, where) for expr in re.findall(r"\{\{(.*?)\}\}", text, flags=re.S)]


def _parse_parts(text: str, where: str) -> list:
    """The {{ ... }} that dbt sees when it parses a model: is_incremental() is false then, so its branch is left out."""
    text = re.sub(_IF, lambda m: m.group(2) or "", text, flags=re.S)
    return [_expression(expr, where) for expr in re.findall(r"\{\{(.*?)\}\}", text, flags=re.S)]


def _render(text: str, where: str, incremental: bool, resolve) -> str:
    text = re.sub(_IF, lambda m: m.group(1) if incremental else (m.group(2) or ""), text, flags=re.S)
    return re.sub(r"\{\{(.*?)\}\}", lambda m: resolve(*_expression(m.group(1), where)), text, flags=re.S)


class _Project:
    """A dbt project folder, read the way dbt reads it."""

    def __init__(self, project_dir: Path, profiles_dir: Path, vars_: dict):
        self.dir = project_dir
        path = project_dir / "dbt_project.yml"
        if not path.exists():
            raise Problem(f"Runtime Error\n  No dbt_project.yml found at expected path {path}")
        config = self._yaml(path, "dbt_project.yml")
        self.name = config.get("name", PROJECT)
        self.target_path = project_dir / config.get("target-path", "target")
        self.vars = {**(config.get("vars") or {}), **vars_}
        self.folder_configs = self._folder_configs((config.get("models") or {}).get(self.name) or {}, ())
        self.db_path = self._profile(profiles_dir, config.get("profile", self.name))
        self.models, self.sources, self.tests = {}, {}, {}
        for folder in config.get("model-paths", ["models"]):
            for file in sorted((project_dir / folder).rglob("*.sql")):
                name = file.stem
                if f"model.{self.name}.{name}" in self.models:
                    raise Problem(f"Compilation Error\n  dbt found two models with the name \"{name}\". Model names must be unique.")
                rel = file.relative_to(project_dir).as_posix()
                text, parts = _jinja_parts(file.read_text(encoding="utf-8"), f"{rel}")
                node = {"unique_id": f"model.{self.name}.{name}", "name": name, "resource_type": "model", "path": rel, "text": text,
                        "parts": parts, "parse_parts": _parse_parts(text, rel), "description": "", "columns": {},
                        "config": self._config_for(file.relative_to(project_dir / folder).parent.parts)}
                for fn, args, kwargs in parts:
                    if fn == "config":
                        for key, value in kwargs.items():
                            allowed = _CONFIG_KEYS.get(key, "missing")
                            if allowed == "missing":
                                raise Problem(f"The practice version of dbt on the labs site does not include config({key}=...) in {rel}. "
                                              f"It includes materialized, unique_key and incremental_strategy. {REAL}")
                            if allowed and value not in allowed:
                                raise Problem(f"Compilation Error in {rel}\n  config({key}={value!r}) is not one the practice version includes. Use one of: {', '.join(allowed)}. {REAL}")
                        node["config"].update(kwargs)
                self.models[node["unique_id"]] = node
        self.yml_files = [file for folder in config.get("model-paths", ["models"]) for file in sorted((project_dir / folder).rglob("*.y*ml"))]
        patches = []
        for file in self.yml_files:
            data = self._yaml(file, file.relative_to(project_dir).as_posix())
            if not isinstance(data, dict):
                raise Problem(f"Parsing Error\n  The schema file at {file.relative_to(project_dir).as_posix()} is invalid because it is not a set of keys such as `version:` and `models:`")
            for entry in data.get("sources") or []:
                self._source(entry, file)
            patches += [(entry, file) for entry in data.get("models") or []]
        self._check_refs()
        seen = set()
        for entry, file in patches:
            self._patch(entry, file, seen)
        for folder in config.get("test-paths", ["tests"]):
            for file in sorted((project_dir / folder).rglob("*.sql")):
                rel = file.relative_to(project_dir).as_posix()
                text, parts = _jinja_parts(file.read_text(encoding="utf-8"), rel)
                if any(fn == "config" for fn, _, _ in parts):
                    raise Problem(f"The practice version of dbt on the labs site does not include config() in a singular test ({rel}). "
                                  f"A singular test here fails when its select returns any rows. {REAL}")
                depends = self._depends(parts, f"test.{self.name}.{file.stem}", rel, kind="Test")
                self.tests[f"test.{self.name}.{file.stem}"] = {"unique_id": f"test.{self.name}.{file.stem}", "name": file.stem, "kind": None,
                                                               "path": rel, "text": text, "depends": depends, "column": None, "attached": None}

    def _folder_configs(self, tree, path: tuple) -> list:
        """The configs under `models:` in dbt_project.yml, as (folder path, {key: value}) from the top down.

        A key that starts with + is a config, as is `materialized`. Any other key is a folder inside models/.
        """
        if not isinstance(tree, dict):
            raise Problem(f"Parsing Error\n  In dbt_project.yml, models: {self.name}: {'/'.join(path)} should hold configs such as +materialized: view, or folder names.")
        here, found = {}, []
        for key, value in tree.items():
            key = str(key)
            if key.startswith("+") or key == "materialized":
                name = key.lstrip("+")
                allowed = _CONFIG_KEYS.get(name, "missing")
                if allowed == "missing":
                    raise Problem(f"The practice version of dbt on the labs site does not include +{name} in dbt_project.yml. "
                                  f"It includes +materialized, +unique_key and +incremental_strategy. {REAL}")
                if allowed and value not in allowed:
                    raise Problem(f"Compilation Error in dbt_project.yml\n  +{name}: {value!r} is not one the practice version includes. Use one of: {', '.join(allowed)}. {REAL}")
                here[name] = value
            else:
                found += self._folder_configs(value, path + (key,))
        return [(path, here)] + found

    def _config_for(self, folders: tuple) -> dict:
        """A model's config from dbt_project.yml: the project's own, then each folder it sits in. The model's config() comes later."""
        config = {"materialized": "view"}
        for path, values in sorted(self.folder_configs, key=lambda item: len(item[0])):
            if tuple(folders[: len(path)]) == path:
                config.update(values)
        return config

    @staticmethod
    def _yaml(path: Path, label: str):
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as err:
            mark = getattr(err, "problem_mark", None)
            where = f"\n    Syntax error near line {mark.line + 1}" if mark else ""
            raise Problem(f"Parsing Error\n  Error reading {label} - Runtime Error{where}\n    Raw Error:\n    " + "\n    ".join(str(err).splitlines())) from None

    def _profile(self, profiles_dir: Path, profile: str) -> str:
        path = profiles_dir / "profiles.yml"
        if not path.exists():
            raise Problem(f"Runtime Error\n  Could not find profile named '{profile}': no profiles.yml in {profiles_dir}")
        text = re.sub(r"\{\{\s*env_var\(\s*['\"]([^'\"]+)['\"]\s*(?:,\s*['\"]([^'\"]*)['\"]\s*)?\)\s*\}\}",
                      lambda m: _os.environ.get(m.group(1), m.group(2) or ""), path.read_text(encoding="utf-8"))
        data = yaml.safe_load(text) or {}
        entry = data.get(profile) or {}
        output = (entry.get("outputs") or {}).get(entry.get("target", "dev")) or {}
        if output.get("type") != "duckdb":
            raise Problem(f"The practice version of dbt on the labs site uses DuckDB only. profiles.yml asks for type: {output.get('type')!r}. {REAL}")
        return str(output.get("path", ":memory:"))

    @staticmethod
    def _described(entry, key_path, owner, file, kind="models") -> None:
        """dbt reads a description as text. `description:` with nothing after it is null, which dbt refuses."""
        if isinstance(entry, dict) and "description" in entry and not isinstance(entry["description"], str):
            raise Problem(f"Parsing Error\n  Invalid {kind} config given in {file.relative_to(file.parents[1]).as_posix()} @ {kind}: {owner} - "
                          f"at path {key_path + ['description']}: {entry['description']!r} is not of type 'string'")

    @staticmethod
    def _not_included(entry, owner, file):
        """YAML properties that change what the real dbt does, and that the practice version leaves out."""
        for key in ("config", "constraints", "versions", "freshness", "loaded_at_field", "quoting", "database", "external", "unit_tests"):
            if isinstance(entry, dict) and key in entry:
                raise Problem(f"The practice version of dbt on the labs site does not include `{key}:` (on {owner} in {file.name}). {REAL}")

    def _source(self, entry, file):
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise Problem(f"Parsing Error\n  Invalid sources config given in {file.name}: every item under `sources:` needs a `name`. Found: {entry!r}")
        self._not_included(entry, f"source {entry['name']}", file)
        self._described(entry, [], f"source {entry['name']}", file, "sources")
        tables = entry.get("tables") or []
        if not isinstance(tables, list):
            raise Problem(f"Parsing Error\n  Invalid sources config given in {file.name}: `tables` of source {entry['name']} must be a list, with each table on its own line starting with a dash")
        for table in tables:
            if not isinstance(table, dict) or not isinstance(table.get("name"), str):
                raise Problem(f"Parsing Error\n  Invalid sources config given in {file.name}: every table of source {entry['name']} needs a `name`. Found: {table!r}")
            uid = f"source.{self.name}.{entry['name']}.{table['name']}"
            if uid in self.sources:
                raise Problem(f"Compilation Error\n  dbt found two sources with the name \"{entry['name']}_{table['name']}\". Each table of a source is declared once.")
            self._not_included(table, f"source table {entry['name']}.{table['name']}", file)
            self._described(table, ["tables", tables.index(table)], f"source {entry['name']}", file, "sources")
            columns = self._columns(table, file, f"{entry['name']}.{table['name']}")
            self.sources[uid] = {"unique_id": uid, "name": table["name"], "source_name": entry["name"], "resource_type": "source",
                                 "schema": entry.get("schema", entry["name"]), "identifier": table.get("identifier", table["name"]),
                                 "description": str(table.get("description") or ""), "source_description": str(entry.get("description") or ""),
                                 "columns": {c["name"]: {"name": c["name"], "description": str(c.get("description") or "")} for c in columns}}
            for column in [{**table, "name": None}] + columns:
                self._generic_tests(column, uid, table["name"], file, source=entry["name"])

    def _columns(self, entry, file, owner):
        columns = entry.get("columns") or []
        if not isinstance(columns, list) or any(not isinstance(c, dict) or "name" not in c for c in columns):
            raise Problem(f"Parsing Error\n  Invalid models config given in {file.name}: `columns` of {owner} must be a list of items that each have a `name`")
        for position, column in enumerate(columns):
            self._not_included(column, f"column {owner}.{column['name']}", file)
            self._described(column, ["columns", position], owner, file)
        return columns

    def _patch(self, entry, file, seen):
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise Problem(f"Parsing Error\n  Invalid models config given in {file.name}: every item under `models:` needs a `name`. Found: {entry!r}")
        name = entry["name"]
        if name in seen:
            raise Problem(f"Compilation Error\n  dbt found two schema.yml entries for the same resource named {name}. Resources and their associated columns may only be described a single time.")
        seen.add(name)
        uid = f"model.{self.name}.{name}"
        if uid not in self.models:
            print(f"[WARNING]: Did not find matching node for patch with name '{name}' in the 'models' section of file '{file.relative_to(self.dir).as_posix()}'")
            return
        self._not_included(entry, f"model {name}", file)
        self._described(entry, [], name, file)
        columns = self._columns(entry, file, name)
        self.models[uid]["description"] = str(entry.get("description") or "")
        self.models[uid]["columns"] = {c["name"]: {"name": c["name"], "description": str(c.get("description") or "")} for c in columns}
        for column in [{**entry, "name": None}] + columns:
            self._generic_tests(column, uid, name, file)

    def _generic_tests(self, column, attached, owner, file, source=None):
        lists = [column.get("data_tests"), column.get("tests")]
        if any(item is not None and not isinstance(item, list) for item in lists):
            raise Problem(f"Parsing Error\n  Invalid test config given in {file.name}: `data_tests` of {owner} must be a list, with each test on its own line starting with a dash")
        for item in (lists[0] or []) + (lists[1] or []):
            kind, arguments = (item, {}) if isinstance(item, str) else next(iter(item.items())) if isinstance(item, dict) and len(item) == 1 else (None, None)
            if kind is None or not isinstance(arguments or {}, dict):
                raise Problem(f"Parsing Error\n  Invalid test config given in {file.name}: a test is a name such as `unique`, or a name with its arguments. Found: {item!r}")
            arguments = dict(arguments or {})
            if any(key != "arguments" for key in arguments):
                print(f"[WARNING]: Deprecated functionality\nFound top-level arguments to test {kind}. Arguments to generic tests should be nested under the `arguments` property.")
            arguments.update(arguments.pop("arguments", None) or {})
            if kind not in ("unique", "not_null", "accepted_values", "relationships"):
                raise Problem(f"Compilation Error\n  'test_{kind}' is undefined. The practice version of dbt includes the four built-in tests: unique, not_null, accepted_values and relationships. {REAL}")
            extra = [key for key in arguments if key not in {"accepted_values": ("values", "quote"), "relationships": ("to", "field")}.get(kind, ())]
            if extra:
                raise Problem(f"The practice version of dbt on the labs site does not include `{extra[0]}` on the {kind} test of {owner}. {REAL}")
            if kind == "accepted_values" and not isinstance(arguments.get("values"), list):
                raise Problem(f"Compilation Error\n  The accepted_values test on {owner}.{column['name']} needs `values:`, a list of the allowed values.")
            depends = [attached]
            if kind == "relationships":
                to = str(arguments.get("to", "")).strip()
                ref = re.fullmatch(REF, to)
                src = re.fullmatch(r"source\(\s*(['\"])([^'\"]+)\1\s*,\s*(['\"])([^'\"]+)\3\s*\)", to)
                if not (ref or src) or not arguments.get("field"):
                    raise Problem(f"Compilation Error\n  The relationships test on {owner}.{column['name']} needs `to:` (for example ref('dim_customers')) and `field:` (the column in that model).")
                target = f"model.{self.name}.{ref.group(2)}" if ref else f"source.{self.name}.{src.group(2)}.{src.group(4)}"
                if target not in self.models and target not in self.sources:
                    raise Problem(f"Compilation Error\n  Test on '{owner}' ({file.relative_to(self.dir).as_posix()}) depends on a node named '{ref.group(2) if ref else src.group(2) + '.' + src.group(4)}' which was not found")
                depends.insert(0, target)
            args = {**({"column_name": column["name"]} if column["name"] else {}), **arguments}
            # dbt names a test on a source source_<test>_<source>_<table>_..., and one on a model <test>_<model>_...
            name, suffix = _test_names(f"source_{kind}" if source else kind, f"{source}_{owner}" if source else owner, args)
            uid = f"test.{self.name}.{name}.{suffix}"
            model_ref = f"source('{source}', '{owner}')" if source else f"ref('{owner}')"
            self.tests[uid] = {"unique_id": uid, "name": name, "kind": kind, "column": column["name"], "arguments": arguments,
                               "attached": attached, "depends": depends, "path": file.relative_to(self.dir).as_posix(),
                               "on_model": not source, "kwargs": {**args, "model": "{{ get_where_subquery(" + model_ref + ") }}"}}

    def _depends(self, parts, uid, path, kind="Model"):
        depends = []
        for fn, args, _ in parts:
            if fn == "ref":
                target = f"model.{self.name}.{args[0]}"
                if target not in self.models:
                    raise Problem(f"Compilation Error\n  {kind} '{uid}' ({path}) depends on a node named '{args[0]}' which was not found")
            elif fn == "source":
                target = f"source.{self.name}.{args[0]}.{args[1]}"
                if target not in self.sources:
                    raise Problem(f"Compilation Error\n  {kind} '{uid}' ({path}) depends on a source named '{args[0]}.{args[1]}' which was not found")
            else:
                continue
            if target not in depends:
                depends.append(target)
        return depends

    def _check_refs(self):
        for node in self.models.values():
            # Like dbt, the graph comes from rendering the model with is_incremental() false.
            node["depends"] = self._depends(node["parse_parts"], node["unique_id"], node["path"])
            for fn, args, _ in node["parts"]:
                if fn == "var" and len(args) == 1 and args[0] not in self.vars:
                    raise Problem(f"Compilation Error in model {node['name']} ({node['path']})\n  Required var '{args[0]}' not found in config:\n  Vars supplied to {node['name']} = {_json.dumps(self.vars)}")
        # A model may not depend on itself, directly or through others.
        state = {}

        def visit(uid, path):
            if state.get(uid) == "done":
                return
            if uid in path:
                loop = path[path.index(uid):] + [uid]
                raise Problem("Compilation Error\n  Found a cycle: " + " --> ".join(loop))
            for up in self.models[uid]["depends"]:
                if up.startswith("model."):
                    visit(up, path + [uid])
            state[uid] = "done"

        for uid in sorted(self.models):
            visit(uid, [])

    def relation(self, uid: str) -> str:
        if uid.startswith("source."):
            source = self.sources[uid]
            return f'"{source["schema"]}"."{source["identifier"]}"'
        return f'"main"."{self.models[uid]["name"]}"'

    def resolver(self, this_uid=None):
        def resolve(fn, args, kwargs):
            if fn == "ref":
                return self.relation(f"model.{self.name}.{args[0]}")
            if fn == "source":
                return self.relation(f"source.{self.name}.{args[0]}.{args[1]}")
            if fn == "this":
                return self.relation(this_uid) if this_uid else "this"
            if fn == "var":
                value = self.vars.get(args[0], args[1] if len(args) > 1 else None)
                return str(value)
            return ""   # config() and a bare is_incremental() leave nothing behind
        return resolve

    def manifest(self) -> dict:
        nodes, parents = {}, {}
        for uid, node in self.models.items():
            nodes[uid] = {"unique_id": uid, "name": node["name"], "resource_type": "model", "package_name": self.name,
                          "original_file_path": node["path"], "fqn": [self.name, node["name"]], "description": node["description"],
                          "columns": node["columns"], "config": dict(node["config"]), "depends_on": {"macros": [], "nodes": list(node["depends"])}}
            parents[uid] = sorted(node["depends"])
        for uid, test in self.tests.items():
            entry = {"unique_id": uid, "name": test["name"], "resource_type": "test", "package_name": self.name,
                     "original_file_path": test["path"], "description": "", "columns": {}, "config": {"severity": "ERROR"},
                     "depends_on": {"macros": [], "nodes": list(test["depends"])}, "column_name": test["column"],
                     "attached_node": test["attached"] if test.get("on_model") else None}
            if test["kind"]:
                entry["test_metadata"] = {"name": test["kind"], "kwargs": test["kwargs"], "namespace": None}
            nodes[uid] = entry
            parents[uid] = sorted(test["depends"])
        sources = {uid: {key: source[key] for key in ("unique_id", "name", "source_name", "resource_type", "schema", "identifier", "description", "source_description", "columns")}
                   for uid, source in self.sources.items()}
        for uid in sources:
            parents[uid] = []
        children = {uid: [] for uid in parents}
        for uid, ups in parents.items():
            for up in ups:
                children[up].append(uid)
        return {"metadata": {"dbt_version": "practice", "project_name": self.name, "adapter_type": "duckdb"}, "nodes": nodes, "sources": sources,
                "parent_map": parents, "child_map": {uid: sorted(down) for uid, down in children.items()}}


def _relation_type(connection, name: str):
    found = connection.execute("select table_type from information_schema.tables where table_schema = 'main' and table_name = ?", [name]).fetchone()
    return found[0] if found else None


def _run_model(project: _Project, connection, node: dict, full_refresh: bool) -> str:
    """Build one model the way dbt-duckdb does. Returns the text dbt prints for it."""
    kind, name, rel = node["config"]["materialized"], node["name"], project.relation(node["unique_id"])
    existing = _relation_type(connection, name)
    incremental = kind == "incremental" and existing == "BASE TABLE" and not full_refresh
    if incremental:
        for fn, args, _ in _expression_list(node["text"], node["path"]):
            target = f"model.{project.name}.{args[0]}" if fn == "ref" else f"source.{project.name}.{args[0]}.{args[1]}" if fn == "source" else None
            if target and target not in node["depends"]:
                call = f"ref('{args[0]}')" if fn == "ref" else f"source('{args[0]}', '{args[1]}')"
                raise Problem(f"Compilation Error in model {name} ({node['path']})\n  dbt was unable to infer all dependencies for the model \"{name}\".\n"
                              f"  This typically happens when ref() is placed within a conditional block.\n\n"
                              f"  To fix this, add the following hint to the top of the model \"{name}\":\n\n  -- depends_on: {{{{ {call} }}}}")
    sql = _render(node["text"], node["path"], incremental, project.resolver(node["unique_id"]))
    if kind == "view":
        if existing == "BASE TABLE":
            connection.execute(f"drop table {rel}")
        connection.execute(f"create or replace view {rel} as (\n{sql}\n)")
    elif not incremental:
        if existing == "VIEW":
            connection.execute(f"drop view {rel}")
        connection.execute(f"create or replace table {rel} as (\n{sql}\n)")
    else:
        temp = f'"{name}__dbt_tmp"'
        connection.execute(f"create or replace temp table {temp} as (\n{sql}\n)")
        try:
            columns = [row[0] for row in connection.execute("select column_name from information_schema.columns where table_schema = 'main' and table_name = ? order by ordinal_position", [name]).fetchall()]
            keys = node["config"].get("unique_key")
            keys = [keys] if isinstance(keys, str) else list(keys or [])
            if keys and node["config"].get("incremental_strategy", "delete+insert") == "delete+insert":
                on = " and ".join(f'target."{key}" = source."{key}"' for key in keys)
                connection.execute(f"delete from {rel} as target using {temp} as source where {on}")
            shown = ", ".join(f'"{column}"' for column in columns)
            connection.execute(f"insert into {rel} ({shown}) select {shown} from {temp}")
        finally:
            connection.execute(f"drop table if exists {temp}")
    return kind


def _run_test(project: _Project, connection, test: dict) -> int:
    """How many rows fail a test. The SQL is the same as dbt's own."""
    if test["kind"] is None:
        sql = _render(test["text"], test["path"], False, project.resolver())
        return connection.execute(f"select count(*) from (\n{sql}\n) dbt_internal_test").fetchone()[0]
    table, column, arguments = project.relation(test["attached"]), test["column"], test["arguments"]
    if test["kind"] == "not_null":
        return connection.execute(f"select count(*) from {table} where {column} is null").fetchone()[0]
    if test["kind"] == "unique":
        return connection.execute(f"select count(*) from (select {column} from {table} where {column} is not null group by {column} having count(*) > 1)").fetchone()[0]
    if test["kind"] == "accepted_values":
        values = [str(value) for value in arguments["values"]]
        return connection.execute(f"select count(*) from (select distinct {column} as value_field from {table}) where value_field::varchar not in ({', '.join('?' for _ in values)})", values).fetchone()[0]
    parent = project.relation(test["depends"][0])
    return connection.execute(f"select count(*) from (select {column} as from_field from {table} where {column} is not null) child "
                              f"left join (select {arguments['field']} as to_field from {parent}) parent on child.from_field = parent.to_field where parent.to_field is null").fetchone()[0]


def _plan(project: _Project, command: str) -> list:
    """The nodes a command runs, in the order dbt runs them, with what each waits for."""
    models = {uid: [d for d in node["depends"] if d.startswith("model.")] for uid, node in project.models.items()}
    if command == "run":
        waits = {uid: list(ups) for uid, ups in models.items()}
    elif command == "test":
        waits = {uid: [] for uid in project.tests}
    else:
        waits = {uid: list(ups) for uid, ups in models.items()}
        waits.update({uid: [d for d in test["depends"] if d.startswith("model.")] for uid, test in project.tests.items()})

        def above(uid):
            """Every model and source upstream of a model, not counting the model itself."""
            seen, todo = set(), list(project.models[uid]["depends"])
            while todo:
                up = todo.pop()
                if up not in seen:
                    seen.add(up)
                    todo += project.models[up]["depends"] if up in project.models else []
            return seen

        # dbt's own rule for `dbt build`: a model waits for every test whose nodes all sit upstream of it.
        # So a failing test on a model, or on a source, stops everything below it.
        for model in models:
            upstream = above(model)
            for uid, test in project.tests.items():
                if test["depends"] and set(test["depends"]) <= upstream:
                    waits[model].append(uid)
    order, done = [], set()
    while len(order) < len(waits):
        ready = sorted(uid for uid in waits if uid not in done and all(up in done or up not in waits for up in waits[uid]))
        if not ready:
            raise Problem("Compilation Error\n  Found a cycle in the project.")
        order += ready
        done |= set(ready)
    return [(uid, waits[uid]) for uid in order]


def _parse_args(args: list) -> tuple:
    if not args:
        raise Problem("Say which dbt command to run, for example dbtRunner().invoke(['build']).")
    command, flags, i = args[0], {}, 1
    if command not in ("run", "test", "build", "parse"):
        raise Problem(f"The practice version of dbt on the labs site includes the commands run, test, build and parse, not `dbt {command}`. {REAL}")
    while i < len(args):
        flag = args[i]
        if flag in _FLAGS_WITH_VALUE and i + 1 < len(args):
            flags[flag] = args[i + 1]
            i += 2
        elif flag in _FLAGS:
            flags[flag] = True
            i += 1
        else:
            raise Problem(f"The practice version of dbt on the labs site does not include `{flag}`. {REAL}")
    return command, flags


class dbtRunner:
    """The practice version of dbt.cli.main.dbtRunner. invoke() takes the same list of words you would type after `dbt`."""

    def __init__(self, *args, **kwargs):
        pass

    def invoke(self, args: list, **kwargs) -> dbtRunnerResult:
        try:
            command, flags = _parse_args(list(args))
            vars_ = yaml.safe_load(flags.get("--vars", "{}")) or {}
            if not isinstance(vars_, dict):
                raise Problem(f"--vars must be a dictionary, for example '{{\"batch\": 1}}'. It was: {flags['--vars']}")
            project_dir = Path(flags.get("--project-dir", "."))
            project = _Project(project_dir, Path(flags.get("--profiles-dir", project_dir)), vars_)
        except Problem as err:
            print(str(err))
            return dbtRunnerResult(False, err, None)
        manifest = project.manifest()
        project.target_path.mkdir(parents=True, exist_ok=True)
        (project.target_path / "manifest.json").write_text(_json.dumps(manifest, indent=2), encoding="utf-8")
        if command == "parse":
            return dbtRunnerResult(True, None, manifest)
        try:
            plan = _plan(project, command)
        except Problem as err:
            print(str(err))
            return dbtRunnerResult(False, err, None)
        n_models, n_tests = len(project.models), len(project.tests)
        print(f"Running with the practice version of dbt\nFound {n_models} model{'' if n_models == 1 else 's'}, {n_tests} data test{'' if n_tests == 1 else 's'}, "
              f"{len(project.sources)} source{'' if len(project.sources) == 1 else 's'}\n")
        connection = duckdb.connect(project.db_path)
        results, failed, counts, details = [], set(), {"PASS": 0, "ERROR": 0, "SKIP": 0}, []
        downstream = {uid: [other for other, waits in plan if uid in waits] for uid, _ in plan}

        def skip_below(uid):
            for child in downstream.get(uid, []):
                if child not in failed:
                    failed.add(child)
                    skip_below(child)

        try:
            for position, (uid, _) in enumerate(plan, 1):
                is_model = uid.startswith("model.")
                node = project.models[uid] if is_model else project.tests[uid]
                info = _NS(unique_id=uid, name=node["name"], resource_type="model" if is_model else "test",
                           depends_on=_NS(nodes=list(node["depends"])), config=_NS(materialized=node["config"]["materialized"] if is_model else "test"),
                           test_metadata=_NS(name=node["kind"], kwargs=node.get("kwargs", {})) if not is_model and node["kind"] else None,
                           column_name=None if is_model else node["column"], attached_node=node["attached"] if node.get("on_model") else None,
                           description=node.get("description", ""), original_file_path=node["path"])
                if uid in failed:
                    counts["SKIP"] += 1
                    _line(position, len(plan), f"SKIP relation main.{node['name']}" if is_model else f"SKIP test {node['name']}", "SKIP")
                    results.append(_NS(node=info, status=_Status("skipped"), message=None, failures=None, adapter_response={}))
                    continue
                if is_model:
                    kind = node["config"]["materialized"]
                    _line(position, len(plan), f"START sql {kind} model main.{node['name']}", "RUN")
                    try:
                        _run_model(project, connection, node, bool(flags.get("--full-refresh")))
                        counts["PASS"] += 1
                        _line(position, len(plan), f"OK created sql {kind} model main.{node['name']}", "OK")
                        results.append(_NS(node=info, status=_Status("success"), message="OK", failures=None, adapter_response={"_message": "OK"}))
                    except (duckdb.Error, Problem) as err:
                        message = str(err) if isinstance(err, Problem) else f"Runtime Error in model {node['name']} ({node['path']})\n  {_first_line(err)}"
                        counts["ERROR"] += 1
                        details.append(f"[ERROR]: in model {node['name']} ({node['path']})\n  {message}")
                        _line(position, len(plan), f"ERROR creating sql {kind} model main.{node['name']}", "ERROR")
                        results.append(_NS(node=info, status=_Status("error"), message=message, failures=None, adapter_response={}))
                        skip_below(uid)
                    continue
                _line(position, len(plan), f"START test {node['name']}", "RUN")
                try:
                    failures = _run_test(project, connection, node)
                except duckdb.Error as err:
                    message = f"Runtime Error in test {node['name']} ({node['path']})\n  {_first_line(err)}"
                    counts["ERROR"] += 1
                    details.append(f"[ERROR]: in test {node['name']} ({node['path']})\n  {message}")
                    _line(position, len(plan), f"ERROR {node['name']}", "ERROR")
                    results.append(_NS(node=info, status=_Status("error"), message=message, failures=None, adapter_response={}))
                    skip_below(uid)
                    continue
                if failures:
                    message = f"Got {failures} result{'' if failures == 1 else 's'}, configured to fail if != 0"
                    counts["ERROR"] += 1
                    details.append(f"[ERROR]: in test {node['name']} ({node['path']})\n  {message}")
                    _line(position, len(plan), f"FAIL {failures} {node['name']}", f"FAIL {failures}")
                    results.append(_NS(node=info, status=_Status("fail"), message=message, failures=failures, adapter_response={}))
                    skip_below(uid)
                else:
                    counts["PASS"] += 1
                    _line(position, len(plan), f"PASS {node['name']}", "PASS")
                    results.append(_NS(node=info, status=_Status("pass"), message=None, failures=0, adapter_response={}))
        finally:
            connection.close()
        if plan:
            _summary(counts, details)
        else:
            print("Nothing to do.")
        return dbtRunnerResult(counts["ERROR"] == 0, None, _NS(results=results))
