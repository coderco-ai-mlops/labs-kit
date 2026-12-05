"""Finding labs, running their checks, and remembering progress."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from labkit.worker import MARK

TIMEOUT_SECONDS = 10
STARTER_DIR = ".starter"


@dataclass
class LabInfo:
    folder: Path
    id: str
    title: str
    minutes: int
    section: str
    files: list = field(default_factory=lambda: ["exercise.py"])
    checks: str = "checks.py"
    where: str = "browser"      # "browser": also runs on the labs site. "terminal": needs a real environment.
    packages: list = field(default_factory=list)   # third-party packages the lab imports
    standins: list = field(default_factory=list)   # tools the labs site replaces with a practice version
    support: list = field(default_factory=list)    # files the lab ships and reads, which the member does not edit
    group: str = ""             # the dependency group that installs them: uv sync --group <group>
    timeout: int = TIMEOUT_SECONDS
    questions: list = field(default_factory=list)  # a lab with questions: how many checks each question owns

    @property
    def slug(self) -> str:
        return self.folder.name


def find_root(start: Path | None = None) -> Path:
    """The lab repo is the nearest folder, going up, that has a labs/ folder."""
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / "labs").is_dir():
            return folder
    raise SystemExit("No labs/ folder found. Run this from inside a lab repo.")


def load(folder: Path) -> LabInfo:
    data = tomllib.loads((folder / "lab.toml").read_text(encoding="utf-8"))
    return LabInfo(
        folder=folder,
        id=data["id"],
        title=data["title"],
        minutes=int(data.get("minutes", 0)),
        section=data.get("section", ""),
        files=list(data.get("files", ["exercise.py"])),
        checks=data.get("checks", "checks.py"),
        where=data.get("where", "browser"),
        packages=list(data.get("packages", [])),
        standins=list(data.get("standins", [])),
        support=list(data.get("support", [])),
        group=data.get("group", ""),
        timeout=int(data.get("timeout", TIMEOUT_SECONDS)),
        questions=[int(n) for n in data.get("questions", data.get("stages", []))],
    )


def all_labs(root: Path) -> list:
    return [load(p) for p in sorted((root / "labs").iterdir()) if (p / "lab.toml").exists()]


def find(root: Path, wanted: str) -> LabInfo:
    wanted = wanted.lower().strip()
    labs = all_labs(root)
    exact = [lab for lab in labs if wanted in (lab.id.lower(), lab.slug.lower())]
    matches = exact or [lab for lab in labs if lab.slug.lower().startswith(wanted)]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SystemExit(f"No lab called '{wanted}'. Run `lab list` to see them all.")
    raise SystemExit(f"'{wanted}' matches more than one lab: {', '.join(m.id for m in matches)}")


def run_checks(lab: LabInfo, folder: Path | None = None, only: list | None = None, answers: dict | None = None) -> list:
    """Run a lab's checks in a separate process. `folder` lets maintainers check a copy.
    `only`: the check numbers to run (0-based), for one question. `answers`: {"3": "choice"}, read by labkit.answer()."""
    folder = folder or lab.folder
    command = [sys.executable, "-m", "labkit.worker", str(folder), lab.checks, lab.files[0]]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    if only:
        env["LAB_ONLY"] = ",".join(str(i) for i in only)
    box = tempfile.TemporaryDirectory()
    for number, text in (answers or {}).items():
        (Path(box.name) / str(number)).write_text(str(text), encoding="utf-8")
    env["LAB_ANSWERS"] = box.name
    try:
        done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=lab.timeout, cwd=folder, env=env)
    except subprocess.TimeoutExpired:
        return [{"title": "Your code finishes", "ok": False, "hint": "",
                 "message": f"Your code did not finish in {lab.timeout} seconds. Look for a loop that never ends."}]
    finally:
        box.cleanup()
    marker = done.stdout.rfind(MARK)
    if marker == -1 and "ModuleNotFoundError" in done.stderr and lab.group:
        return [{"title": "The lab's packages are installed", "ok": False, "hint": "",
                 "message": f"This lab needs extra packages. Install them with: uv sync --group {lab.group}"}]
    if marker == -1:
        detail = (done.stderr or done.stdout).strip().splitlines()[-1:] or ["no output"]
        return [{"title": "Checks run", "ok": False, "hint": "",
                 "message": f"The checks could not run: {detail[0]}"}]
    return json.loads(done.stdout[marker + len(MARK):].strip())


def passed(results: list) -> bool:
    return bool(results) and all(r["ok"] for r in results)


# Progress is kept in the repo so it follows the member between machines and Codespaces.

def _progress_file(root: Path) -> Path:
    return root / ".lab" / "progress.json"


def read_progress(root: Path) -> dict:
    try:
        return json.loads(_progress_file(root).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def write_progress(root: Path, progress: dict) -> None:
    path = _progress_file(root)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(progress, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def record(root: Path, lab: LabInfo, results: list) -> None:
    progress = read_progress(root)
    entry = progress.setdefault(lab.id, {})
    entry["passed"] = sum(r["ok"] for r in results)
    entry["total"] = len(results)
    entry["done"] = entry.get("done", False) or passed(results)
    write_progress(root, progress)


def reset(lab: LabInfo) -> list:
    """Put the lab's files back to how they started. Returns the files restored."""
    starter = lab.folder / STARTER_DIR
    if not starter.is_dir():
        raise SystemExit(f"{lab.id} has no saved starting files to restore.")
    restored = []
    for source in sorted(starter.iterdir()):
        shutil.copyfile(source, lab.folder / source.name)
        restored.append(source.name)
    # A lab with questions: files that later questions added go, so question 1 starts as it did.
    for number in range(1, len(lab.questions) + 1):
        for rel in step_files(lab, number):
            if not (starter / rel).exists():
                (lab.folder / rel).unlink(missing_ok=True)
    return restored


def question_hints(lab: LabInfo, number: int) -> list:
    """hints.md for a lab with questions: "## Question 3, hint 1" and so on."""
    path = lab.folder / "hints.md"
    if not path.exists():
        return []
    found = []
    for part in path.read_text(encoding="utf-8").split("\n## ")[1:]:
        title, _, body = part.partition("\n")
        if re.match(rf"(?:Question|Stage) {number}\b", title.strip()):
            found.append(body.strip())
    return found


def hints(lab: LabInfo) -> list:
    """hints.md holds up to three hints, each under its own '## ' heading."""
    path = lab.folder / "hints.md"
    if not path.exists():
        return []
    parts = path.read_text(encoding="utf-8").split("\n## ")
    return [part.split("\n", 1)[1].strip() for part in parts[1:] if "\n" in part]


# --- Labs with questions: one short question at a time, each with its own checks. ---

@dataclass
class Question:
    number: int      # 1-based
    title: str
    text: str
    choices: list    # empty for a do or fix question
    checks: list     # the check numbers (0-based) this question owns


def questions(lab: LabInfo) -> list:
    """The questions in README.md's "## Questions", one "### " block each, with lab.toml's check counts."""
    readme = (lab.folder / "README.md").read_text(encoding="utf-8")
    part = re.split(r"^## (?:Questions|Stages)\s*$", readme, flags=re.M)
    body = re.split(r"^## ", part[1], flags=re.M)[0] if len(part) > 1 else ""
    blocks = re.split(r"^### ", body, flags=re.M)[1:]
    found, start = [], 0
    for n, (block, count) in enumerate(zip(blocks, lab.questions), 1):
        title, _, rest = block.partition("\n")
        choices, kept = [], []
        for line in rest.strip().splitlines():
            m = re.match(r">\s*choices:\s*(.+)$", line.strip())
            if m:
                choices = [c.strip() for c in m.group(1).split("|") if c.strip()]
            elif re.match(r">\s*why:", line.strip()):
                continue   # the explanation of the right answer, shown on the platform once the question passes
            else:
                kept.append(line)
        found.append(Question(n, title.strip(), "\n".join(kept).strip(), choices, list(range(start, start + count))))
        start += count
    return found


def step_files(lab: LabInfo, number: int) -> list:
    """The files steps/<number>/ adds to the lab when the member reaches that question, as relative paths."""
    folder = lab.folder / "steps" / str(number)
    if not folder.is_dir():
        return []
    return sorted(p.relative_to(folder) for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)


def apply_step(lab: LabInfo, number: int, target: Path | None = None) -> list:
    """Copy steps/<number>/ into the lab folder (or a copy of it). A file with the same name is replaced."""
    target = target or lab.folder
    copied = []
    for rel in step_files(lab, number):
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(lab.folder / "steps" / str(number) / rel, target / rel)
        copied.append(str(rel))
    return copied
