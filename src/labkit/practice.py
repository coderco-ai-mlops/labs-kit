"""Run a lab with the practice version of a tool that is a server, such as Kafka, on your own machine.

Most practice versions are only for the labs site: in a terminal the real tool is installed. Kafka is
different. It is a cluster of servers, so there is nothing to pip install that a check could run
against. Labs that use the practice Kafka use it in a terminal too:

    uv run python -m labkit.practice labs/d3-01-topic-is-a-log/exercise.py

runs the file from its own folder with the practice versions importable, and checks call use().
"""

import runpy
import sys
from pathlib import Path

STANDINS = Path(__file__).resolve().parent / "standins"


def use(*names: str) -> None:
    """Import these practice versions, even when a real package of the same name is installed.

    On the labs site they are already on the import path, and this does nothing.
    """
    if not STANDINS.is_dir():
        return
    for name in names:
        if name in sys.modules and str(getattr(sys.modules[name], "__file__", "")).startswith(str(STANDINS)):
            continue
        for loaded in [m for m in sys.modules if m == name or m.startswith(name + ".")]:
            del sys.modules[loaded]
        sys.path.insert(0, str(STANDINS))
        try:
            __import__(name)
        finally:
            sys.path.remove(str(STANDINS))


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Say which file to run, for example: uv run python -m labkit.practice labs/d3-01-topic-is-a-log/exercise.py")
    path = Path(sys.argv[1]).resolve()
    if not path.exists():
        raise SystemExit(f"{sys.argv[1]} does not exist.")
    import os
    os.chdir(path.parent)
    sys.path.insert(0, str(path.parent))
    sys.path.append(str(STANDINS))
    use("confluent_kafka", "kafka_connect")
    sys.argv = [str(path)] + sys.argv[2:]
    runpy.run_path(str(path), run_name="__main__")


if __name__ == "__main__":
    main()
