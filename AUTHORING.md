# Writing a lab

The standard every CoderCo AI & MLOps lab follows. The 12 labs in `python-labs/labs/s1-*` are the reference: read two of them before writing one (`s1-08-if-statements` and `s1-11-functions` show most of the techniques).

## The bar every lab is held to (December 2026)

Hamid's standard: every lab is something the member **does** or **watches happen** in a world that is running, the way
KodeKloud's CKA labs are built, with our feedback and visuals on top. "A file on screen plus questions" is not a lab
(Python coding labs excepted, where writing the code is the point). The evidence and the full checklist are in
`../research/kodekloud-cka-labs-2026-12-21.md`, section 3. Never copy a KodeKloud lab's questions or their order: the
rules below are about design, and our labs are set at our own invented companies.

**The world**
1. **Open on a world that is already running and has just had something happen.** Built by `setup.sh`, sized to the topic
   and no bigger: a service on a port, a repository with history, a cluster with workloads, a pipeline mid-run.
2. **The subject is inside the world, to discover or broken, and the question does not announce it.** Steps (`steps/`)
   change the world as the questions advance, so nothing from later is visible early.
3. **Leave working aids on the machine, not in the question:** a template, a helper script, a reference card.

**Order**

4. **Start with one to three looks that cannot go wrong** ("how many ..."). A drill or troubleshooting lab may start on a task.
5. **About five looks to three tasks, with the first task by question 4.** Never seven looks in a row.
6. **Looks climb a ladder on one object:** count, then a field, then its state, then the cause, then what it means.
7. **After a task, ask what it caused. Before one risky action, ask for a prediction.** Looks collect what the next task
   needs, and the question says so ("note it: you will need it").
8. **The member builds one mistake, then finds and fixes it** (by following an instruction that is subtly wrong for
   this world, or by a reasonable first attempt the world then rejects).
9. **Finish on the hardest question:** a fix that reuses the lab's central idea in a changed place, with the least help
   in the question and a single nudge as its first hint.

**Writing a question**

10. **One question, one fact or one object.** At most two sentences, plus at most two lines of note. 9 to 19 questions.
11. **A task names what must be true, never the command or the method.** Exact names and values in code style. State
    constraints and freedoms ("do not delete it", "any route is fine"), not steps. The command lives in hint 2 or 3.
    Give a command in full (as a `> run:` box) only where the command is not the lesson, or the first time a tool appears.
12. **A look must be answerable only from the screen.** If the lesson alone answers it, it belongs in the lesson's quiz.
    Options do work: three to five, near-identical where precise reading is the point, drawn from the world (the other
    image, the port that is also open). Never "all of the above".

**Checks**

13. **Check the outcome, one property per check, in words a member understands.** A task's checks are its definition of
    done and are listed before Check: two to five per task. **At least one check is the one the commonest wrong answer
    fails** (write down that wrong answer and make sure it fails exactly that item).
14. **Accept every valid route; never check how.** `kubectl apply` or `set image` or `edit`; `chmod 600` or `chmod u=rw,go=`;
    a file or a heredoc. If two routes give the same world, both pass.

**Story and pacing**

15. **Four sentences of story in which something happens** (a ticket, a deadline, a call in the night, a teammate's
    change), and a person who cares. Something passes every 30 to 60 seconds; any wait is named in the question.
16. **Give the member something to witness** that is not only the tool's own output: the live Git or Cluster view, a page
    that changes, a script that prints a line per request so a failure is a line you see arrive.

What we already do better than KodeKloud, keep it: a why line after every pass, hints in three strengths, values seeded
per member, check messages that say what was found, notices that react to the terminal, the live views.

## What a lab is

One lesson page becomes one lab. A member reads the task, writes code, and one command says pass or fail with a message that tells them what to fix. A lab is finished only when the proof passes: the untouched starter fails its checks and the solution passes every one.

## The folder

```
labs/s2-03-error-handling/
  README.md      the task card (format below)
  lab.toml       settings (below)
  exercise.py    the starter the member edits. More than one file is allowed.
  checks.py      the checks
  hints.md       exactly three hints
  .starter/      a byte-for-byte copy of every starter file, used by `lab reset`
```

The solution goes in `labs-solutions/python/<same folder name>/`, one file per starter file, same names. Nothing else goes in the solution folder.

## lab.toml

```toml
id = "s2-03"
title = "Error handling"
section = "Section 2: Python for Production"
minutes = 20
files = ["exercise.py"]
checks = "checks.py"
where = "browser"        # or "terminal"
packages = []            # third-party imports, e.g. ["numpy", "pandas"]
group = ""               # dependency group that installs them, e.g. "data"
timeout = 10             # seconds; raise it only when a lab truly needs longer
```

Section names, exactly:
- `Section 2: Python for Production`
- `Section 3: Python for Data Engineering`
- `Section 4: Python for ML Engineering`
- `Section 5: Python for GenAI Engineering`

`minutes` is an honest estimate for a learner at that point in the course. Lesson exercises are usually 15 to 30. Mini-projects are 90 to 150.

## Every lab runs on the labs site

Members do labs on the labs site, where Python runs inside the browser. Every lab must run there. The same lab also runs in a terminal with the real tools, and the same checks and the same solution must pass in both.

A lab gets its tools in one of two ways.

**A real package.** List it in `packages`. The site installs it when the lab opens. Known to work: `numpy`, `pandas`, `scipy`, `scikit-learn`, `joblib`, `fastapi`, `pydantic`, `httpx`, `openai`, `langfuse`, `great-expectations`, `duckdb`, `pyyaml`, `pyarrow`, `pytest`, `prometheus-client`, `mlflow-skinny` (with `sqlalchemy` and `alembic`, on a SQLite store). Prefer this whenever it works.

**A practice version.** Some tools cannot be installed in a browser: PyTorch, TensorFlow, Airflow, dbt, Chroma, LangChain, LangGraph, Feast, Evidently, BentoML. For those there is a small stand-in under `labs-kit/src/labkit/standins/`, listed in the lab's `standins`. It behaves the same as the real tool for everything the lab uses, and says so plainly when a member reaches for something it does not include. See `standins/README.md`.

What the browser cannot do: open network connections, start a server, use threads or subprocesses. So an API lab calls its app through `labkit.web.call(app, "GET", "/health")` in place of a running server, and a model lab passes in a `FakeLLM`.

Things with no Python tool to run, such as a `docker-compose.yml`, a GitHub Actions workflow or a Grafana dashboard, are configuration files the member edits and the checks parse strictly. List them in `files`.

A lab can also ship files the member does not edit. Small data and config files (`.csv`, `.json`, `.txt`, `.yml`, `.yaml`, `.toml`, `.sql`) in the lab folder travel to the site automatically. Name anything else, such as a helper module, in `support = ["helper.py"]`. Binary files do not travel: create them in code.

On the site, a lab that needs a library the current Python does not have gets a fresh Python, so a lab never depends on what was opened before it.

Each module is its own repo (`python-labs`, `mlops-labs`) with its solutions under `labs-solutions/<module>/`. For a module other than Python, pass `--module=mlops` to the browser check.

`where = "terminal"` still exists for a lab that truly cannot run on the site. No Python lab needs it today. Do not use it without proving the two routes above cannot work.

Prove a lab three ways before calling it done:

```
cd labs-platform && node tools/browser-check.mjs <lab id>                 # in the browser's Python
cd python-labs && uv run lab verify --solutions ../labs-solutions/python <lab id>     # with the real tool
cd python-labs && LAB_STANDINS=1 uv run lab verify --solutions ../labs-solutions/python <lab id>   # with the practice version, if it has one
```

On the task card, never tell a member that something cannot run in a web page. If a lab uses a practice version, say so in one short paragraph at the end of "Build it", and put the real-tool route in "Go further".

## Linux labs (Engineering Foundations)

A lab with `where = "linux"` runs on a real Linux machine in the member's browser: Alpine Linux 3.21 (32-bit), run by the v86 emulator, with a terminal on the right of the page. The member is `coderco` (home `/home/coderco`, passwordless `sudo`) and starts in `~/lab`. There is no network to the internet inside the machine; everything a lab needs is already installed. See `labs-platform/linux/Dockerfile` for the full package list. It includes bash, coreutils, findutils, grep, sed, gawk, procps, psmisc, shadow, sudo, nano, vim, tree, less, tar, gzip, zip, git, curl, wget, jq, yq, sqlite, redis, Postgres 16, python3 with PyYAML, openssh-client, openssl, iproute2, iputils, bind-tools, netcat, nginx, dnsmasq and iptables.

A Linux lab folder:

```
labs/ef3-02-permissions/
  README.md     the task card. Commands are typed in the terminal, so write them as the member types them.
  lab.toml      where = "linux"; files = the files the member edits (may be empty)
  setup.sh      optional, runs as root before the member starts. $LAB_DIR is /home/coderco/lab.
  checks.py     runs as root on the same machine, after the member presses Check
  hints.md      three hints
  ...           any other text files: copied into ~/lab as they are
  .starter/     a copy of the files listed in `files`
```

The solution goes in `labs-solutions/foundations/<folder>/`: edited files under their names, plus `solution.sh`, which is run as `coderco` from `~/lab` and does what a member would type. Both are optional, but at least one must exist.

Checks use `labkit.shell` (read `labs-kit/src/labkit/shell.py`): `sh(cmd)` runs a command as the member and returns `.code`, `.out`, `.err`, `.lines`; `need_file`, `need_dir`, `read`, `mode` (for example `"750"`), `owner`, `group`, `user_exists`, `groups_of`, `processes`, `running`, `git(args, cwd)`. Check outcomes on the machine, not what the member typed. `~/.bash_history` is written after every command, but use it only when the lesson is the command itself.

The member's whole home folder is saved to their account and comes back next visit. Anything outside it (users added, services started, files in `/etc`) starts fresh each visit. So:

- `setup.sh` runs on every visit, before the saved home folder is restored. It must make everything the lab needs outside the home folder, and must be safe to run again.
- `$RANDOM` in `setup.sh` is seeded per member and lab, and `$LAB_SEED` holds the seed, so random values are the same on every visit. Seed any other random source from `$LAB_SEED` (in Python: `random.Random(int(os.environ["LAB_SEED"]))`). Do not use `shuf` or `/dev/urandom` for anything a check depends on.
- On a return visit, `$LAB_SAVED_HOME` is the path of the member's saved home folder as a `.tar.gz` (paths start `coderco/`), unpacked over the fresh home folder after `setup.sh` finishes. It is empty on a first visit. Use it to skip building something the member already has, for example `tar tzf "$LAB_SAVED_HOME" | grep -q '^coderco/project/'`.
- `setup.sh` runs with `set -e`. If it fails, the lab does not open and the member sees the error, so test it on a second run as well.
- Services a member starts (nginx, redis, postgres) are gone on the next visit. If a check needs one running, the check's message should say to start it again.

**Tools on the machine (and what to know about them):**

- **Databases:** Postgres 16 is initialised (trust auth, user `postgres`). `sudo rc-service postgresql start` takes about 2 seconds. Redis starts with `redis-server --daemonize yes` or `sudo rc-service redis start`. SQLite is there too.
- **Web and network:** nginx (`sudo rc-service nginx start`), dnsmasq, iptables, `ss`, `lsof`, `fuser`, `dig`, `curl`, `nc`, openssl. Generate EC keys (`openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 ...`): a 2048-bit RSA key takes about 25 seconds on this machine.
- **Terraform:** `terraform` runs OpenTofu 1.8 (the open-source fork, same commands and language; say so once on the card). There is no internet, so only these providers work, from a local mirror: `hashicorp/local` 2.5.2, `hashicorp/random` 3.6.3, `hashicorp/null` 3.2.3, `hashicorp/tls` 4.0.6, plus the built-in `terraform_data`. The S3 backend works against the practice cloud. There is no AWS provider; real-AWS Terraform goes in "Go further". The machine's `terraform` keeps one running copy of each provider a folder uses and reattaches to it, so `plan` and `apply` take a few seconds, not 20 to 45 (`init` runs as normal and writes the lock file). Set `LAB_TF_SHARED=0` to switch this off.
- **The practice cloud:** set `machine = "cloud"` in `lab.toml`. The lab then starts with moto (an AWS emulator) on `localhost:4566` and a warm AWS CLI, so `aws` commands take about 3 seconds. `~/.aws/config` points the AWS CLI at it (`endpoint_url = http://localhost:4566`, region `eu-west-2`, keys `test`), so members type plain `aws s3 ls`. Services known to work: S3, IAM, STS, EC2 (instances, VPCs, subnets, security groups), SQS, SNS, Secrets Manager, SSM, DynamoDB, Lambda, CloudWatch, Logs, KMS, Budgets. moto starts with AWS's managed policies loaded and Lambda answering without containers. Everything starts empty each visit; build what the lab needs in `setup.sh`, or keep it with `foundations-labs/tools/cloud-keeper.py` (S3, DynamoDB and Secrets Manager contents saved in the home folder and put back on the next visit). Python code can use boto3 with `endpoint_url="http://localhost:4566"`. Do not use the cloud machine for labs that do not need it: it is a larger download.
- **Monitoring:** Prometheus (`promtool check config`, `promtool test rules` for alert unit tests) and Alertmanager (`amtool`), and the Python `prometheus_client`. Dashboards: the practice Grafana below.
- **Code quality:** pytest, ruff, flake8, yamllint, make. No shellcheck, gitleaks, hadolint or `act`; `ghrun` (below) runs GitHub Actions workflows.
- **Docker:** set `machine = "docker"` in `lab.toml`. The lab starts with real Docker Engine 27 running (`docker`, `docker compose`, `docker build` with BuildKit) and a practice registry on `localhost:5000` (no sign-in; push with `docker tag app localhost:5000/app:1.0 && docker push localhost:5000/app:1.0`). There is no internet, so only these images exist (all also in the registry as `library/<name>`): `alpine:3.21`, `busybox:1.36`, `hello-world`, `nginx:1.27-alpine`, `redis:7.4-alpine`, `python:3.12-alpine` (Python 3.12), `postgres:16-alpine`. A Dockerfile can build on them, but `pip install` and `apk add` have nothing to fetch from. Timings: `docker ps` 0.5 s, `docker run -d` 3 to 5 s, `docker exec` 1 s, a small `docker build` 7 to 13 s, `docker push` 5 s. Postgres works but its first start takes the machine's whole CPU for over a minute: prefer redis. Docker's state (containers, images built) starts fresh each visit; only the home folder is kept, so `setup.sh` and `steps/` make the containers a question needs, and messages say to build again. On a return visit every step up to the member's question runs again, in order, so a step must work on an empty Docker; when a later question needs a container the member made earlier, give that question a step that makes it again only if it is missing (`docker inspect web >/dev/null 2>&1 || docker run ...`, as co1-01's `steps/14.sh`). A step also gets `$LAB_AT`, the question the member is going to (the first question in an exam; `$LAB_STEP` itself when they first reach it), so a slow step can skip what only earlier questions need: `[ "$LAB_AT" -gt 8 ] && exit 0` before a rebuild that only questions 4 to 8 use. Check every later question first, including ones that compare a new image with this one or rely on its build cache. The member's saved home folder is back before the steps run again, so a step that writes a file the member may have changed since (a Dockerfile to fix, a page to edit) writes it only if it is missing (`[ -e "$LAB_DIR/app/Dockerfile" ] || cat > ...`), and a step that reads the saved folder for what happened on an earlier visit reads `$LAB_SAVED_HOME` in `setup.sh`: the step markers are cleared and made again as the steps run. A container whose main process is `sleep` ignores `docker stop` for 10 seconds; use `sh -c 'trap "exit 0" TERM; while true; do sleep 3600 & wait $!; done'`. Checks read Docker with `from labkit.docker import engine` (`containers()`, `container(name)`, `image(ref)`, `history(ref)`, `logs(name)`, `read_file(name, path)`, `networks()`, `volumes()`, and `fetch(port)` for `curl localhost:port`), straight from the Engine API: a fraction of a second each. kubesim finds images pushed to `localhost:5000`. The model lab is `containers-labs/labs/co1-01-docker-basics`.
- **Also there:** tmux (several terminals in one), tcpdump, the Postgres contrib extensions (`pg_stat_statements`), the Python Redis client, rsync, and man pages for the core commands.
- **Kubernetes tools:** kubectl 1.31, Helm (`helm template`, `helm lint`), kustomize (`kustomize build`), and a practice cluster, kubesim, that the real kubectl talks to. Start it from `setup.sh` with `kubesim start --cluster "$LAB_DIR/cluster.yaml" --restore-from "$LAB_SAVED_HOME"` (or `--cluster gpu` / `mig` / `default` for the shipped examples). Pods are scheduled and go Pending, ContainerCreating, Running, ImagePullBackOff or CrashLoopBackOff as on a real cluster; containers are simulated. Checks read objects with `from kubesim.check import cluster`. What it covers and what it does not: `labs-platform/linux/kubesim/README.md`.
- **GPU tools:** practice GPU servers, gpusim: `nvidia-smi` (driver 595 output, MIG, `topo -m`, `--query-gpu`), `dcgmi`, `nv-hostengine`, `gpu-run` for workloads, and a DCGM exporter on `127.0.0.1:9400` that the machine's Prometheus can scrape. Start it from `setup.sh` with `gpusim start --node "$LAB_DIR/node.yaml" --fresh` (or a shipped node: `h200-hgx`, `h100-hgx`, `h100-nvl`, `a100-hgx`, `l40s`, `t4`), and break things with `gpusim fault xid 79 --gpu $((RANDOM % 8))`, `gpusim fault thermal --gpu 5` and the rest of `gpusim fault help`. With kubesim running, GPU nodes, MIG resources and pods follow it. Checks read state with `from gpusim.check import node, metrics`. Details: `labs-platform/linux/gpusim/README.md`.
- **Python services and packages:** FastAPI 0.114 and uvicorn, pydantic 2, Starlette, httpx, NumPy, pandas, scikit-learn, SciPy, pyarrow and joblib are installed for the machine's Python. `uv` is there too. There is no internet, so `pip install` and `uv add` fetch from the team's package mirror, an offline index of pure-Python wheels on `127.0.0.1:3141` (`/etc/pip.conf` and `/etc/uv/uv.toml` point at it). A lab that installs packages starts it in `setup.sh` with `rc-service pypi start`. What it holds is in `labs-platform/linux/pypi/requirements.txt`; PyPI has no 32-bit musl wheels for compiled packages, so add only pure-Python ones, each with all of its dependencies. `.venv` folders are not saved with the home folder: on a return visit, `setup.sh` runs `uv sync` once the home folder is back (see `python-labs/labs/s2-04-virtual-environments/setup.sh`).
- **The workspace tabs.** Next to the terminal, a member can open two more terminals (the + button, ttyS2 and ttyS3), the **Browser** tab and, if the lab turns it on, the **Editor** tab. The Browser tab opens pages the machine serves (`http://localhost:<port>/...`): HTML, JSON, text and images, with links, forms and the page's own requests working, so FastAPI's `/docs`, Prometheus's API and a member's own app all open. `browser = ["http://localhost:8000/docs"]` in `lab.toml` gives it buttons for a lab's pages; the first opens when the member first picks the tab. The Editor tab shows `~/lab` as a file tree with an editor that saves to the machine as the member; a Check saves first. Turn it on with `editor = true` for labs with longer files (Python services, YAML); leave it off where the lesson is `vim` or `nano`. Model labs: `mlops-labs/labs/m08-inference-serving` and `data-labs/labs/d8-02-slas-alerts-runbooks`.
- **Terminal first.** For Linux, Kubernetes and infrastructure labs, the member works in the terminal: the lab gives ready-made files to edit with vim or nano, the member applies them and looks at what happened, then presses Check.
- **Speed:** Python takes about 1 second to start, so a check that runs a member's Python file 10 times takes 10 seconds. Keep a whole Check under 30 seconds.
- **Opening time.** `setup.sh` runs before the lab opens, on every visit, so each second in it is a second the member waits. Measured on the machine (24 December 2026): `kubectl get` about 1 s a run, a client-side `kubectl apply` 2 to 3 s, `helm template` or `helm history` 1 s, `helm install` or `upgrade` 4 to 5 s, starting kubesim 4 to 7 s. So in `setup.sh`:
  - Put what the cluster should start with in the cluster file's `objects:`, not in `kubectl apply` after the start. kubesim creates them with the `last-applied-configuration` annotation, so the member's later `kubectl apply` behaves exactly as if someone had applied them (fde6-03 spent 13.7 s of a 36 s open on one apply).
  - When something must be applied after the start, apply it once: one file or `-f` on a folder, not one command per object. Namespaces go in `objects:` too, not `kubectl create ns`.
  - Run `helm` only for what the lesson is about. A release the member finds already installed (with its history) costs 4 to 5 s per revision; three revisions is a 14 s open.
  - Call `kubesim settle` only when a later command in `setup.sh` reads what the controllers make (pods of a Deployment, endpoints). Checks call it themselves.
  - Time a setup with `node tools/linux-check.mjs <lab id>`, which prints "opened in" and "setup". Aim for under 15 s.
- **Practice data and ML tools.** Real commands, in the style of kubesim and gpusim, for the MLOps, Data, AI and Python labs. Their output, files and exit codes copy the real tool's, so what a member learns transfers. Nothing runs at boot: `setup.sh` (or a step) starts what a question needs. The code and a README for each is in `labs-platform/linux/<tool>/`. Timings are measured on the machine (12 December 2026, the plain machine, each time a whole command as the member types it, Python start included).
  - **CI runner (`ghrun`):** runs `.github/workflows/*.yml` in a Git repository the way GitHub would: triggers, `needs`, `if:`, `env:` at every level, `strategy.matrix`, step and job outputs (`GITHUB_OUTPUT`, `GITHUB_ENV`), `continue-on-error`, `timeout-minutes`, `working-directory`, secrets, variables and environments, and real exit codes, with a GitHub-like log and a summary. `actions/checkout`, `setup-python`, `astral-sh/setup-uv`, `setup-node` and `actions/cache` do nothing and say so; `actions/upload-artifact` and `download-artifact` keep files for the run, so one job can hand a model or a report to the next. `ghrun` (a push of this branch), `ghrun --event pull_request`, `ghrun -j test`, `ghrun --dry-run`, `ghrun --report run.json` (for checks). Each job runs in a fresh clone of the committed code (`--uncommitted` to include edits). Timing: `ghrun --version` 4 s, a two-job workflow with outputs about 5 seconds. The Foundations labs still install their own copy, which this one replaces unchanged.
  - **Airflow (`airflow`, Airflow 2.10):** real DAG files in `~/airflow/dags` (`AIRFLOW_HOME` defaults to `~/airflow`; give the files to coderco): `from airflow import DAG`, `PythonOperator`, `BashOperator`, `EmptyOperator`, branch and short circuit operators, `FileSensor`, TaskFlow `@dag` and `@task`, `TaskGroup`, `>>`, `default_args`, `retries`, trigger rules, `schedule` (cron, presets, timedelta), `catchup`, templates (`{{ ds }}`, `macros.ds_add`), XCom, Variables and `PostgresHook`. Airflow 3 imports (`airflow.sdk`, `airflow.providers.standard...`) work too. Commands: `airflow dags list`, `dags list-import-errors`, `tasks list <dag> --tree`, `dags test <dag> 2026-11-21` (runs every task in the terminal and records the run), `tasks test <dag> <task> <date>` (records nothing), `dags backfill <dag> -s <date> -e <date>` (`--rerun-failed-tasks`, `--reset-dagruns -y`), `dags list-runs -d <dag>`, `dags trigger`, `dags pause` and `unpause`, `tasks clear`, `tasks render`, `variables`. `rc-service airflow-scheduler start` creates and runs the runs that are due (DAGs start paused, as in real Airflow; catchup and `max_active_runs` are honoured). `rc-service airflow-webserver start` serves a read-only page on `http://localhost:8080/home` for the Browser tab: the DAGs, a grid of runs by tasks, the graph and task logs, plus `/health` and an `/api/v1` subset. State is `~/airflow/airflow.db`, SQLite with Airflow's own tables (`dag`, `dag_run`, `task_instance`, `xcom`, `variable`, `import_error`), and logs are in `~/airflow/logs/dag_id=<dag>/run_id=<run>/task_id=<task>/attempt=<n>.log`; both are in the home folder, so they are kept between visits. Checks read those (`sqlite3 ~/airflow/airflow.db "select run_id, state from dag_run"`), not the console. Tasks run one at a time, retry delays over 2 seconds are cut to 2 seconds, and dynamic task mapping, datasets and deferrable operators are not simulated. Timings: `airflow version` 3 s, `dags list` and `tasks list` 5 s, `dags test` of a four-task DAG 7 s, `tasks test` 6 s, a three-day backfill 8 s, `dags list-runs` 3 s; each service starts in 6 to 7 s, and the web pages then answer in under 2 s.
  - **dbt (`dbt`, dbt-core 1.8 with dbt-postgres):** builds in the machine's real PostgreSQL. In `setup.sh`, start Postgres (`rc-service postgresql start`), create the database and load the raw tables with `psql`. The project goes in `~/lab` with `profiles.yml` beside `dbt_project.yml` (or in `~/.dbt`): type `postgres`, host `localhost`, user `postgres`, no password. Models are SQL with real Jinja: `ref`, `source`, `config(materialized='view'|'table'|'incremental'|'ephemeral', unique_key=..., schema=...)`, `is_incremental()`, `{{ this }}`, `var`, `env_var` and the project's macros. Tests: unique, not_null, accepted_values, relationships (`tests:` or `data_tests:`, severity warn) and singular tests in `tests/`. Commands: `dbt run`, `test`, `build`, `seed`, `ls`, `compile`, `show`, `debug`, `clean`, `source freshness`, `docs generate` (`target/manifest.json` with `parent_map` and `child_map`, `catalog.json`) and `docs serve --port 8081` (a lineage page for the Browser tab). Selectors: `-s` and `--exclude` with names, `+model`, `model+`, `2+model`, `@model`, `path:`, `tag:`, `source:`, `config.materialized:`, commas for intersection and `state:modified+ --state <dir>`, plus `--full-refresh`, `--target` and `--vars`. Checks read `target/run_results.json` (each node's `status` and `failures`), the manifest, or the built tables with `psql`. Packages, snapshots, Python models and unit tests are not simulated. Example project: `labs-platform/linux/dbt/example` (on the machine in `/usr/local/lib/dbt/example`). Timings: `dbt --version` 3 s, `dbt ls` 5 to 7 s (it does not connect), `dbt seed` 8 s, `dbt run` of five models 9 s, `dbt test` of 14 tests 7 s, `dbt build` of 20 nodes 9 s, `dbt docs generate` 8 s; starting Postgres 4 s.
  - **Kafka (Kafka 3.9):** a practice broker on `localhost:9092`, started with `rc-service kafka start`. The real commands, each also with `.sh`: `kafka-topics --bootstrap-server localhost:9092 --create --topic orders --partitions 3` (`--list`, `--describe`, `--alter --partitions`, `--delete`), `kafka-console-producer` (`--property parse.key=true --property key.separator=:`), `kafka-console-consumer` (`--from-beginning`, `--group`, `--max-messages`, `--timeout-ms`, `print.key`, `print.partition`, `print.offset`, `print.timestamp`), `kafka-consumer-groups` (`--list`, `--describe` with lag, `--members`, `--state`, `--reset-offsets --to-earliest|--to-latest|--to-offset|--shift-by|--to-datetime --dry-run|--execute`, refused while the group is active, `--delete`) and `kafka-get-offsets`. Keys go to partitions with the Java client's murmur2 hash, so the same key lands on the same partition as on a real cluster; consumer groups use the range assignor and rebalance when a consumer joins, leaves or times out. Members' Python uses `from kafka import KafkaProducer, KafkaConsumer, TopicPartition` (the kafka-python 2.0 API, with `KafkaAdminClient` and `NewTopic`); `confluent_kafka` has the matching subset. Only these clients reach it (it does not speak Kafka's binary protocol), with no SSL, SASL, transactions or compression. Data is in `/var/lib/kafka/data`, one readable JSON line per record (`orders-0/00000000000000000000.log`), kept across a broker restart but not a new visit; the log is `/var/log/kafka/server.log`. Checks use `from kafkasim.check import topics, records, end_offsets, committed, lag, members`. Timings: `rc-service kafka start` 3 s, each `kafka-topics` or `kafka-consumer-groups` command 2 to 3.5 s, producing 20 lines 2 s, consuming them 3 s, a Python script producing and consuming 100 records 6 s.
  - **MLflow (the 3.1 API; 2.x code works unchanged):** a practice tracking server and registry, because the real package takes about a minute to import here. `rc-service mlflow start` serves `http://127.0.0.1:5000`; its database (`~/mlflow/mlflow.db`) and artifacts (`~/mlflow/mlartifacts`) are in the home folder, so they are kept. Members set `MLFLOW_TRACKING_URI=http://127.0.0.1:5000` or call `mlflow.set_tracking_uri`; with nothing set, a script writes to `sqlite:///mlflow.db` in the current folder, as recent MLflow does. The module: `set_experiment`, `start_run` (nested, run names), `log_param(s)`, `log_metric(s)` with steps, `set_tag(s)`, `log_artifact(s)`, `log_text`, `log_dict`, `search_runs` (filters, ordering, pandas), `mlflow.sklearn.log_model` and `load_model`, `mlflow.pyfunc.load_model` with `runs:/`, `models:/name/1` and `models:/name@alias`, `register_model`, and `MlflowClient` for runs, metric history, artifacts, registered models, versions, tags and aliases; `mlflow models serve -m models:/name@champion -p 5001 --env-manager local` serves `/invocations`. A logged model is a 3.x logged model (`models:/m-...`), not a `model` folder in the run's artifacts. Browser tab pages: `http://localhost:5000/` (experiments), `/experiments/<id>` (runs with metrics and parameters; tick runs to compare), `/experiments/<id>/runs/<run id>`, `/compare-runs?runs=<id>&runs=<id>`, `/models` and `/models/<name>`. Checks use `MlflowClient("http://127.0.0.1:5000")` (for example `get_model_version_by_alias("house-price", "champion")`) or read `mlflow.db` with sqlite3. Not available: autolog, `mlflow.evaluate`, flavours other than sklearn and pyfunc. Loading a pickled scikit-learn model imports scikit-learn (about 14 seconds), so keep that out of checks. Timings: `rc-service mlflow start` 10 s, a script logging three runs 6 s (`import mlflow` is light), `mlflow experiments search` 4 s, a UI page under half a second. The `mlflow` command reads `MLFLOW_TRACKING_URI` like the real one, so a lab that wants it to talk to the server exports that in `~/.bashrc`.
  - **Dashboards (Grafana 11):** a small Grafana on `localhost:3000` that draws panels from the machine's real Prometheus. Start Prometheus first, put the provisioning files in `~/grafana/provisioning` (`datasources/prometheus.yaml` with `url: http://localhost:9090` and `isDefault: true`, and `dashboards/default.yaml`, a provider whose `options.path` is the folder of dashboard JSON the member edits; copy them from `/usr/local/lib/grafana/example`), then `rc-service grafana start`. Dashboards are real Grafana JSON, read again on every page load, so an edit shows when the member reloads; a broken file is listed on the home page with Grafana's error and its line. Pages: `http://localhost:3000/`, `/d/<uid>/<slug>` (`?from=now-1h&to=now`, `var-<name>=`) and `/d-solo/<uid>/<slug>?panelId=2`. Panels: `timeseries`, `stat`, `gauge`, `bargauge`, `table`, `text`, `row`, with `expr`, `legendFormat`, `unit`, `decimals`, `min`, `max`, `thresholds`, value mappings, `reduceOptions.calcs`, `$__rate_interval` and template variables. A bad query shows Prometheus's error on the panel; an empty result shows "No data". Checks read the JSON files, `curl localhost:3000/api/dashboards/uid/<uid>`, or `from grafanasim.check import dashboard, errors, panels` (`panels(uid)` gives each panel's `error`, `queries`, `series` and `value`, queried as the page does). Not simulated: saving from the UI, sign-in, alerting, annotations, other data sources. Timings: `rc-service grafana start` about 15 s, the first dashboard page 4 s, later loads and `/api/search` about 1 s.
  - **More Python packages:** `pydantic-settings`, `python-dotenv`, `httpx`, `pytest-cov`, `psycopg2`, `jsonschema` and the MCP Python SDK (`mcp` 1.12, with `mcp.server.fastmcp`) are installed for the machine's Python. The mirror also holds `mcp`, `pydantic-settings`, `pytest-cov`, `httpx-sse`, `sse-starlette` and `python-multipart` (`labs-platform/linux/pypi/requirements-tools.txt`), but they need pydantic or coverage, which are compiled, so in a uv project create the environment with `uv venv --system-site-packages`. Redis works for a caching lab: `redis-server --daemonize yes` and the Python `redis` client (`setex`, `get`, `ttl`). Importing the MCP SDK (`mcp.server.fastmcp`) takes about 24 seconds (pydantic and Starlette are heavy here), so start an MCP server once and leave it running; a Redis set and get from Python takes about 3 seconds.
- **Shared helpers:** a tool several labs use (for example a practice CI runner) lives once in `foundations-labs/tools/`. Each lab that needs it has a symbolic link to it in its folder, and its `setup.sh` installs it.

The machine has loopback up and `localhost` in `/etc/hosts`, and `crond` runs. A command on the control line, including the whole of Check, is stopped after 120 seconds. `sh()` gives commands empty input; pass `stdin=` when a command needs some. `mode()` includes special bits as a fourth digit (the home folder is `2700`, because it is setgid).

Prove a Linux lab with `cd labs-platform && python3 build.py && node tools/linux-check.mjs <lab id>`. It boots the same machine members get, checks the untouched starter (some checks must fail), applies the solution and checks again (all must pass). Then try two wrong answers a member would give, by hand, with a small script of your own that uses `site/linuxlab.mjs`, and read the messages.

On a Linux lab card, "Before you start" says the terminal on the right is a real Linux machine. "Check" says "Press Check." Do not mention `uv` or `lab check`.

## The task card (README.md)

Copy the shape of `s1-08-if-statements/README.md` exactly: same headings, same order.

1. `# <id>  <Title>`
2. `**Outcome:**` one sentence: what they will have built.
3. `**Time:**` about N minutes
4. `**Lesson:**` the page's title
5. `## Before you start` (the `uv run lab doctor` block; for a terminal lab add the install command, e.g. `uv sync --group data`)
6. `## Build it` numbered steps. Name every variable, function, class, file and exact output format the checks rely on. Then how to run the file, then example output.
7. `## Break it on purpose` one deliberate failure, what they will see, and how to put it right.
8. `## Check` the `uv run lab check <id>` block.
9. `## Pitfalls` a two-column table: `You see` and `What to do`. Real error strings.
10. `## Go further` optional, unchecked.

Base the steps on the page's own exercise. Where the page leaves something open ("print a message"), pin it down, because a check needs something exact. Where the page asks for something that cannot be checked ("explain to yourself"), keep it as a step and do not check it.

## Voice

- Plain, conversational English in full sentences. Written for someone who is new to this.
- No em dashes and no en dashes. Use "to" for ranges.
- No idioms, no hype, no jokes.
- British spelling in prose (colour, organise). Code uses whatever the library uses.
- Never mention a paid service as required. If a page uses a paid API or a card-gated cloud account, the lab uses the free route (below) and names the paid one as optional.

## Starter files

Comments that mirror the steps, with gaps. No working answer in the starter. Start with:

```python
# Lab s2-03: Error handling
# Steps are in README.md. Run this file with:
#   uv run python labs/s2-03-error-handling/exercise.py
```

Keep those three comment lines in exactly that form: the labs site removes them automatically.

## Checks (checks.py)

```python
"""Checks for lab s2-03. Run them with: uv run lab check s2-03"""

from labkit import CheckFail, check


@check("safe_divide returns None when dividing by zero")
def _(lab):
    fn = lab.script().need_function("safe_divide")
    got = lab.call(fn, 10, 0)
    if got is not None:
        raise CheckFail(f"`safe_divide(10, 0)` should return None. It returned {got!r}.")
```

What `lab` gives you (read `labs-kit/src/labkit/checks.py`, it is short):

| Call | Use |
|---|---|
| `lab.script(name=None)` | Runs a member file once and caches it. Returns a result with `.vars`, `.out`, `.lines`, `.error`. |
| `lab.script(set={"age": 17})` | Reruns the file with a top-level variable replaced. Catches hard-coded answers. |
| `s.need("x", type)` / `s.need_number("x")` / `s.need_function("f")` | Fetch a name or fail with a clear message. |
| `s.need_line(text)` / `s.need_printed(text)` | The output has this exact line / contains this text. |
| `lab.call(fn, *args)` | Calls a member function, hides its prints, and turns an exception into a clear message. |
| `lab.source(name=None)` | The file's text, for the rare check on how something was written. |
| `lab.path(name)` | Path to a file in the lab folder. |

For classes: fetch the class with `s.need("BankAccount", type)`, build instances yourself and test behaviour.

For labs that call a model, use `labkit.llm` (`FakeLLM`, `fake_embed`). See "Model labs" below.

Rules for checks:
- **Test behaviour, not text.** Call the function with several inputs, including edges. Only inspect source when the lesson is about how it is written (for example "use a loop").
- **3 to 8 checks per lab.** Each has a title a learner understands, describing what should be true.
- **Every failure message says what was expected and what happened**, with the real values, in words a beginner can act on. Never show a raw traceback.
- **Deterministic.** Fix every random seed. No clock, no network, no dependence on dictionary or set order. For model metrics, check a generous floor, never an exact number.
- **The member's values are theirs.** Where they choose their own data, check relationships (the total equals the sum of their list), not fixed answers.
- **The starter must fail every check** where possible, and must not pass them all.
- Checks import only the standard library, `labkit`, and the lab's declared `packages`.

## Hints (hints.md)

```
# Hints for s2-03

## Hint 1

A nudge: which idea from the page applies.

## Hint 2

The shape of the answer, without the answer.

## Hint 3

Nearly the answer, for the hardest step.
```

## Labs with questions (the default for new labs)

A lab is 10 to 20 short questions on one topic, shown one at a time, in one live environment (the Linux machine with kubesim, gpusim or Docker, or the browser's Python with the lab's files). The member reads one question, does it in the terminal or editor, presses Check, sees a tick, and moves on. Questions start easy and get harder, and together they cover the topic. Reading and explanation belong in the lesson, not the lab.

**Shape.**
- 10 to 20 questions (8 is fine for a small topic), each 1 to 4 minutes.
- A question is one or two sentences: the title is the question itself, and at most two short lines of detail under it. No section headings, no essays, no "Build it" pages.
- Three kinds, mixed: **look** (find a fact in the environment and pick the answer: how many pods, which image, which node), **do** (create or change one thing), **fix** (something is broken; make it work). Start with looks, move to dos, end with fixes that need a look first.
- **Members never type an answer.** Every look question is multiple choice: `> choices: a | b | c | d`, 3 to 5 options with plausible wrong ones. The build refuses `> answer:`. Seeded values must be drawn from the choice list. Under the choices, `> why: ...` gives one or two sentences on why the right answer is right (the concept, not a restatement of the answer); the platform shows it once the question passes. Every look question has one, and a do or fix question may have one when there is a lesson in it.
- **A look question about the live view.** The Git and Cluster views are blurred on an unanswered look question, so the
  member answers from a command. When the question is about what the view itself shows, add `> views: open` under it.
- **Exam labs: the end of a section, done alone** (rule 29 in the CKA notes). `lab.toml` gets `exam = { minutes = 30,
  pass = 75 }`. The page shows a clock and every task as a numbered pill the member moves between freely; there is no
  Check per task, no hints, no why lines and no notices. Submit (or the clock reaching 0:00) runs every check once and
  scores the tasks by weight against the pass mark. Under each task: `> weight: 8` (default 1) and one or more
  `> solution: ...` lines (required), the worked answer shown only for a task that failed, with what its checks missed.
  Six to eight weighted tasks drawn from every lab in the section, including the easy drills; values seeded as usual;
  everything set up by `setup.sh` (no steps). Prove it like any lab: each task's checks fail before and pass after.
- **Values seeded per member in a browser lab.** A Linux lab seeds in `setup.sh` (`$RANDOM` is seeded per member). A
  browser lab lists the values a member may get in `lab.toml`, and the page fills this member's pick into the starter,
  step and data files wherever `@@key@@` appears; checks read the same picks with `labkit.checks.seeded()` (a dict, or
  `seeded("city")` for one). `together = true` picks the same position in every list, for values that belong together.
  Look questions keep their fixed `> choices:` list, so every seeded value must be one of the choices, as in Linux labs.
  Prove with `LAB_SEED=1`, `2`, `3` and one large seed: `LAB_SEED=32750 node tools/browser-check.mjs <id>`.

  ```toml
  [seed]
  together = true
  city = ["Leeds", "York", "Bath"]
  port = ["8101", "8102", "8103"]
  ```
- **A command to type goes in its own box, never inside a sentence.** When a question gives the member the exact command, put it on its own line as `> run: the command` (several lines for several commands, in order). The platform draws each as a dark box labelled "Type this in the terminal" with a "Type it for me" button that puts it at the shell prompt (the member still presses Enter). The question's title then says in plain words what to do or find out ("Ask the agent to write the release notes. Which file does it write them to?"), not "Run `...`". Where the member is meant to work the command out, give no `> run:` line and leave it to the hints.
- **The environment grows with the questions.** `setup.sh` builds only what question 1 needs. `steps/<n>.sh` (root, `set -e`, `$RANDOM` seeded per member and question) runs when the member first reaches question n and adds what that question is about: new pods, a broken container, a log. So an early question never shows things a later question is about, and every look question has exactly one right answer on screen. Word counts precisely ("Count every pod, whatever its status").
- **Forward only.** A member cannot go back to an earlier question (Restart lab starts again from a fresh environment); they can skip forward. So a question may change what an earlier one looked at.
- Each question has its own checks (usually one), and only those run. Checks read the live environment (`answer(n)` against what is there now), not a value fixed at the start.
- Values differ per member (seeded), so answers cannot be copied.

**Files.**
- `README.md`: the top (`**Outcome:**`, `**Lesson:**`), an optional `## Start here` (two or three sentences of setting: where the member is and what the environment is; shown under About), then `## Questions` with one `### Question` block per question, an optional line or two under it, and `> choices: ...` for a look question. Then `## Go further` if useful.
- `lab.toml`: `questions = [1, 1, 2, ...]`, how many checks each question owns, in the order `checks.py` registers them. The build skips the lab if the counts do not add up.
- `steps/<n>.sh`: optional, per question, as above. For kubesim, `export KUBECONFIG=/root/.kube/config` and `kubectl apply -f -`.
- `checks.py`: checks in question order. A look question reads the choice with `from labkit import answer`: `answer(3)` is the choice picked for question 3 ("" if none; strip backticks before comparing). Messages say where to look next, never the answer.
- `hints.md`: one to three hints per question, titled `## Question 3, hint 1`, `## Question 3, hint 2`. The last one is nearly the command.
- Solution: `labs-solutions/<module>/<lab>/q/<n>.sh`, one per question, run as the member after step n, using the same commands a member would. A look question's script prints `ANSWER: <the choice>` on its last line.

**Browser labs (Python in the page).** The same format, with the editor and Run in place of the terminal. `steps/<n>/` is a folder of files that appear as new tabs in the editor when the member first reaches question n (a file with an existing file's name replaces it). A member cannot add a file in the browser, so any file a question needs comes from a step. Look checks read the choice with `picked(n)` (from `labkit`: the choice without backticks, or "Pick an answer" when none was picked) and compare it with what the member's files do now (`lab.script(name)`). The solution is `labs-solutions/<module>/<lab>/q/<n>/<file>` (the member's whole file after question n, for each question that changes a file), `answers.json` (`{"1": "the choice", ...}` for every look question) and, optionally, `wrong/<n>/<file>` (a typical wrong attempt, which the proof checks fails). Prove with `node tools/browser-check.mjs <id>`, which walks the questions in order, and play with `node tools/play/play-browser.mjs <id> <login>`. In a terminal, `uv run lab check <id>` shows and checks the question the member is on. The full recipe is in `CONVERTING-LABS.md`, "Browser labs".

**Proof.** `node tools/linux-check.mjs <id>` walks the lab as a member does: for each question in order, its step runs, its checks must fail, `q/<n>.sh` runs, and its checks must pass. Run it with two or three seeds (`LAB_SEED=7 node tools/linux-check.mjs <id>`; `SHOW_ANSWERS=1` prints the answers). Then play the lab in the browser yourself, question by question, and ask: is the question clear, is there exactly one right answer on screen, does the terminal show what the question is about and nothing confusing from later questions, and does the wrong-answer message help?

**The platform.** The left side shows progress dashes, "4 / 15", the question, its choices, a Check button and the result rows, then Next. Skip moves forward; there is no Back. Restart lab gives a fresh environment from question 1. Stop lab saves the work and leaves; the member carries on from the same question later. Which questions passed is kept in their account.

## Production scenarios

A scenario is a lab with questions whose questions are stages of one incident, at the end of a section or module. Same files and format as above (`## Questions`, `questions = [...]`, choices only, steps, `q/<n>.sh` solutions; the older `## Stages` and `stages = [...]` still build), plus:
- **Setting:** a tech company: a SaaS product, an AI startup, an ML platform team. Not a shop or a generic business. Name the company, services, tickets and colleagues accordingly.
- `## Start here` holds the scenario: the alert or ticket, who is affected, what "done" means, in 3 to 6 sentences.
- A story with a cause: an alert fires, the member investigates, finds the cause, fixes it, then something else breaks because of the fix or a second fault surfaces. Mix investigate (look questions), fix, verify and prevent (an alert, a test, a quota, a runbook line). Realistic artefacts: logs, metrics, events, tickets, a message from a colleague.
- 8 to 15 stages (up to 20 for a module finale).
- **Proof:** as above, plus run the solution stage by stage, confirming each stage passes only after its own fix, and try a wrong fix for at least half the stages.

## Model labs (section 5)

Checks never call a real model. Code under test takes the client as an argument:

```python
def ask(client, question: str, model: str = "llama3.2") -> str:
    response = client.chat.completions.create(model=model, messages=[{"role": "user", "content": question}])
    return response.choices[0].message.content
```

The check passes `FakeLLM([...])` and inspects `fake.calls`. This is the OpenAI-compatible shape, which Ollama and the free hosted tiers all accept, so the same function runs against a real model unchanged.

Keep `exercise.py` free of imports that do not exist in the browser (no `import openai` at the top). Put the real run in a second file, `live.py`, which is not listed in `files` and is never checked: it builds a real client and calls the member's functions. Its default is Ollama on the laptop (`base_url="http://localhost:11434/v1"`), with a free hosted tier as the alternative and a paid key as optional.

For embeddings and retrieval, check with `fake_embed`. Teach the real embedding model and the real vector database in `live.py` or in a terminal lab.

## Proof

From `python-labs/`, using the Python environment you were given:

```
<python> -m labkit.cli verify --solutions ../labs-solutions/python <lab id>
```

A lab is done when it prints PASS with "starter fails N of N, solution passes N". Then try three wrong answers a real coderco would write and read the messages they get. Fix any message that would not help them.
