# Converting a lab to questions

What the Section 3 pilot (ef3-01 to ef3-07) taught about turning a task-card lab into a lab with questions. Read it with `AUTHORING.md`, "Labs with questions". The seven pilot labs are worked examples: `foundations-labs/labs/ef3-0*` and `labs-solutions/foundations/ef3-0*/q/`.

## The recipe, per lab

1. Read the old README, checks.py, setup.sh and solution, and the lesson page. List the lesson's commands and ideas: each one becomes at least one question.
2. Write the question list first, one line each, as look, do or fix. Order: looks that need only one command, then dos, then fixes that need a look first. An old `answers.txt` key becomes a look question with choices. An old script the member wrote becomes one or two do questions near the end, each adding one requirement.
3. Decide every seeded value and its choice list together: the value is drawn from the list in `setup.sh` or the step, never computed freely. For counts, build the data so the count lands exactly on a seeded choice (see ef3-04's log generator), and put the classic mistake's answer in the list too (`>=` gives one more than `>`, so 12 | 13 | 17 | 18).
4. Put what question 1 needs in `setup.sh`. Put anything a later question is about in `steps/<n>.sh`, so the terminal never shows it early.
5. Write checks in question order, one per question unless two things really differ. Look checks compare with the live machine, not with a stored value, so a member who has changed something still gets the right answer judged.
6. Write `q/<n>.sh` the way a member would type it; a look question's script prints `ANSWER: <choice>` last.
7. Hints: one to three per question, the last nearly the command.
8. Prove with three seeds, then play it in the browser with one wrong answer or wrong fix per question.

## Patterns that worked

- **Live wrong-answer messages.** Compute what the member probably did from the wrong choice: the largest file when asked for the newest, `count + 2` for counting `.` and `..`, the shell's value when asked what the program sees, `>=` for `>`. Say where to look next, never the answer.
- **"What happens when you run X?" questions.** Choices: it works, Permission denied, command not found, No such file or directory. The check runs X as the member and maps the error to a choice, so it stays right whatever they changed. Good before a do question that fixes it.
- **Concept looks.** Some answers live in the member's own shell, which checks cannot see (`APP_ENV=staging` then running a program). Make those fixed-answer looks, and test the lasting change in a following do question with a brand-new login shell (`env -i HOME=... bash -l -c`).
- **One world file per lab.** `setup.sh` writes `/usr/local/lib/labworld/<id>.sh` with a function per piece of world a step adds outside the home folder; `steps/<n>.sh` sources it and calls the function. Values come from `/var/lib/labcheck/<id>.env`, written by setup from the seed, so a step and a rebuild give the same values.
- **Return visits.** A step's marker (`coderco/.lab/steps/<n>`) is in the saved home folder, but anything it made outside the home folder is gone. `setup.sh` reads the markers from `$LAB_SAVED_HOME` and calls the world function again: the highest marker is the question the member is on (ef3-03 rebuilds only that piece; ef3-01, 02, 05 and 07 rebuild their one late piece). Played in the browser for ef3-03: stop at question 7, reopen, and the old build is back on port 8000.
- **Labs whose world lives in the home folder** (ef3-04, ef3-06) need none of this: build on the first visit only (`[[ -n "$LAB_SAVED_HOME" ]] && exit 0` after writing the env file).
- **Scripts the member writes** are checked by running them as the member, in a throwaway folder, on inputs they have not seen (practice logs, names with spaces, a hung port, a small tmpfs disk filled to a share). Give the settings a question is not about neutral values, so question 7's check does not fail on question 8's part.

## Pitfalls

- **Background processes in `q/<n>.sh` die.** A process started with `&` in a solution script is killed when the script's `su` session ends (ef3-03's two `sleep 600 &` were gone before the check ran). Use `setsid -f program > /dev/null 2>&1 < /dev/null`.
- **Long waits in a solution script.** `q/<n>.sh` has 110 seconds. Waiting for cron, bound the loop with `SECONDS` (ef3-07 q/11.sh).
- **"The machine did not answer." from proofs run while nobody uses the Mac.** When the Mac is idle (at night, screen off), macOS stretches timers for background processes, and an emulator whose guest is waiting (a `sleep`, cron, an idle shell) never wakes up: a `sleep 40` on the control line never returns. Run proofs and players under `caffeinate -dimsu` (for example `caffeinate -dimsu node tools/linux-check.mjs ef3-07`). With it, every proof that had failed this way passed. Heavy load alone (another regression running) makes proofs slower, not fail.
- **cron and `crontab -e` on this machine.** The root filesystem is 9p, and busybox crond does not see the `cron.update` notice that `crontab` writes there, so a crontab changed after cron's first minute is not loaded for up to an hour (cron rereads the folder hourly). A lab that needs cron to run a member's crontab puts `/etc/crontabs` on a tmpfs in `setup.sh` and restarts crond (ef3-07). Checks that only read a crontab file (ef3-08) are not affected.
- **Do not use `$RANDOM` values that depend on order across files.** Setup and each step have their own seeded `$RANDOM`; anything both need goes in the env file.
- **Choices are matched without backticks**: `picked()` strips them, so a choice can be written as code in the README.
- **`which` versus what runs.** A shell that ran `python3` before keeps it hashed, so after a new `python3` appears earlier on PATH, `type python3` can still name the old one until PATH is set again or `hash -r` runs. Checks use a fresh login shell; the hint mentions `hash -r`.
- **The member is not in groups added by setup** in the terminal that is already open, so do not make the member's own group membership part of a question.
- **zsh on the Mac** rejects some `for ... do ... done` one-liners in the tool shell; wrap loops in `bash -c`.

## Proof and play tools used

- `labs-platform/tools/linux-check.mjs <id>` with `LAB_SEED=1`, `7`, `31`. A copy that prints a timestamp per question helps find a hang.
- A Playwright player (`play-<id>.mjs` on a shared `harness.mjs`, against a local copy of the Worker): it types real commands in the terminal, reads the screen, picks the answer from what it shows, tries one wrong choice or wrong fix first, and can stop and reopen the lab to test a return visit. Type multi-line text (a heredoc) as its own command, with the closing word alone on its last line, or the terminal waits for more.

## Time per lab

About 40 to 60 minutes of writing for a 12 to 14 question lab, then about 15 minutes to prove and play it: a proof takes 1 to 2 minutes a seed on a quiet machine (4 to 6 under load), and a browser play 5 to 10 minutes. Budget about an hour and a quarter per lab once the tools are set up. Labs with services, cron or a return-visit rebuild take longer than labs that live in the home folder.

# Browser labs

What the Python Section 1 pilot (s1-01 to s1-12) settled for labs that run Python in the page: Python, AI, Data, MLOps and the browser GPU labs. Worked examples: `python-labs/labs/s1-*` and `labs-solutions/python/s1-*/` (`q/`, `wrong/`, `answers.json`). s1-02 and s1-08 show most of the patterns; s1-12 is a section finale.

## The format in the browser

- **The environment is the editor's files and Run.** Question 1 has the starter files (`files` in `lab.toml`, copied in `.starter/`). `steps/<n>/` is a folder of files that appear as new tabs when the member first reaches question n, and the editor opens the first of them. A file named like one already there replaces it, so use new names (a teammate's `deploy.py`, `alerts.py`). Which steps have run is saved with the member's code, so a return visit or another computer shows the same files; Restart lab puts the starters back and removes step files.
- **A member cannot add a file in the browser.** Any file a question needs comes from a step, even if it holds only a comment and one line of data.
- **Look questions** are what Run shows, or what a small edit then Run shows: "Press Run. What does `languages[1]` print?", "What type is `cpu_limit`?", "Run `deploy.py`. Which error stops it?", "What does `add("3", "5")` give back?", "Add `print(type(seats))` and press Run. What does it print?". A concept look ("Take the `f` off and press Run. What does that line print now?", "Delete the line that raises `count`. What happens?") has a fixed answer and its detail line says to put the code back.
- **Do questions** name one variable or function and one requirement: "Create `clean_email`: `email` in lowercase. Print it."
- **Fix questions** come in a step file with one bug, usually after a look at the same file (which error, what it prints): look, then fix.
- **Order:** looks on the starter, dos that build up the starter, then step files with look and fix pairs, ending with a do in a step file. 10 to 13 questions for a lesson's lab, up to 19 for a section finale (s1-12).
- **Choices:** 3 or 4, with the classic mistake among them: 12 when spaces are not counted, `5` against `5.0`, the variable's name against its value, `None` from `x = x.append(...)`, `Team` from conditions in the wrong order.
- **Scenario:** one company per section, a team per lab. Section 1 is Fieldnote, an AI startup whose app turns meeting recordings into notes. `## Start here` is two or three sentences: the team, what the starter file holds, "Press Run to see what a file prints." Do not mention `lab check` there: the site rewrites that text into "press Check".

## Files

- Starter header: `# Questions are in README.md. Run this file with:` then the `uv run python` line. The build strips both lines, as it does the older "Steps are in README.md".
- `lab.toml`: `questions = [1, 1, ...]`, with a comment saying what each step adds.
- `checks.py`: one check per question, in question order, `from labkit import CheckFail, check, picked`. The pilot labs share three small helpers, copied into each `checks.py`: `error_kind(error)` (the error's name from a run), `printed(s)` (the output, indented, for a message) and `nope(got)` ("Not that." for a sentence choice, "Not 5." for a value).
- `hints.md`: `## Question 3, hint 1`, one to three per question, the last nearly the code.
- Solution, `labs-solutions/<module>/<lab>/`: `q/<n>/<file>` is the member's whole file after question n, for every question that changes a file (a look that asks for an edit too); `answers.json` holds every look question's choice exactly as in the README (`{"1": "`transcriber`", ...}`); `wrong/<n>/<file>` is a typical wrong attempt at a do or fix question, on top of the files as they are when question n starts. No final copies at the top of the folder.
- Write these with a short script per lab using `labs-platform/tools/qlab.py`: each `q` entry is a change to the file as the question before left it, so the files always follow on. Rerun the script after any change.
- Lesson page (`module-exercises/<module>/...md`): replace only the `## Exercise` part (and, for a finale, the parts that described the old lab), after saving a copy. Keep the lab's `**Lesson:**` line exactly as it was: the Classroom links labs to lessons by it.

## The recipe, per lab

1. Read the old README, `checks.py` and solution, and the lesson page's "Code" part. Each idea in the lesson becomes at least one question; the old "Break it on purpose" becomes a concept look or a look and fix pair.
2. Write the question list, one line each, as look, do or fix.
3. Write the generator script: starter, steps, `q`, `wrong`, `answers`. Then `README.md`, `lab.toml`, `hints.md` and `checks.py`.
4. Prove: `cd labs-platform && node tools/browser-check.mjs <id> --verbose` (`--module=ai` and so on for other modules). It walks the questions in order: each question's step files appear, its checks must fail, `q/<n>/` and its answer go in, and its checks must pass; every other choice of a look question must fail, and so must `wrong/<n>/`. `--verbose` prints every message a member would get: read them all.
5. Prove the terminal route: `cd <module>-labs && PYTHONPATH=../labs-kit/src python3 -m labkit.cli verify --solutions ../labs-solutions/<module> <id>` (plain `uv run lab verify` once the labkit release with question support is pinned).
6. `python3 build.py`, copy `site/` (without `site/linux`) to your Worker's folder, and play: `PLAYWRIGHT=... CHROME=... LAB_BASE=http://127.0.0.1:<port> node tools/play/play-browser.mjs <id> <login>`. It plays from the solution folder: one wrong choice or the `wrong/<n>/` attempt per question, then the right one, a stop and reopen from a fresh browser halfway, and at the end Stop lab and a reopen to show the account kept everything. Read the log for messages that would not help.
7. Update the lesson page's exercise part.

## Patterns that worked

- **Live looks.** Compute the answer from the member's files now: `lab.script("deploy.py").error` for "which error", `s.lines[0]` for "what does it print", `type(s.vars["x"]).__name__` for a type. When the member has already fixed the file, the thing asked about is gone: fall back to the shipped answer (`error_kind(s.error) or "NameError"`), or accept the shipped answer when the file now shows the fixed result.
- **Rerun with other values.** `lab.script(name, set={"seats": 3})` replaces the first top-level `seats = ...` and runs again; lists and dictionaries work. A typed-out `print("96")` or `name = "amira hassan"` then fails with "does not change when `seats` changes, so it is typed out by hand".
- **Boundaries.** Test both sides of every boundary, and a fraction when the values could be one: `> 59.5` passes every whole-number case of "60 or more" (the s1-08 proof caught it with 59.9).
- **Functions** are called with `lab.call(fn, ...)` on edges (0, negatives, one item, an offline server that is also low on memory). A function that prints gets "gave back None. Does the function `return` its answer, or only print it?".
- **"Printed once, after the loop"** is checked from the output: the running totals must not appear.
- **A finale as one evening on call** (s1-12): the alert and the report's files arrive by steps, each topic of the section is one or two files, and the last question looks at the result of an earlier fix.

## Pitfalls

- **Endless loops.** The proof runs in Node and cannot stop Python, so no step, `q/` or `wrong/` file may loop for ever. Teach the endless loop as a concept look with a fixed answer (s1-10 question 5). On the site a Check on an endless loop shows "Your code finishes: did not finish in 10 seconds", and Run shows "Stopped after 10 seconds".
- **`set=` replaces only a plain `x = ...` at the top level**, the first one. A chained `a = b = ...`, a `+=` or a value inside a function is not replaced.
- **A printed set** prints in the set's own order: compare the output with `str()` of the same set from the same run, never with a sorted string.
- **Wording that is true in both places.** Messages and hints are read on the site and in a terminal: "Press Run" is fine (Run is the file run either way); for a stuck program say "On the labs site it is stopped after 10 seconds; in a terminal, press Ctrl+C".
- **Your local Worker:** a `site` folder that includes `site/linux` (about 900 MB) makes `wrangler dev` fail with `spawn EBADF`: copy `site/` without it after each build. `/auth/dev?login=x` only works for logins in the local `members` table. `pkill -f "<the wrangler command>"` also matches the shell running it.
- **Saves are delayed a moment** (two seconds after the last edit). A script that closes the browser straight after the last Check loses it; Stop lab saves at once, and the player ends with it.
- **Local `lab check`** needs labkit with question support: until the release is tagged and pinned, members cloning the repo get the old labkit, which cannot run these labs (`from labkit import picked` fails).

## Time per lab

The first lab, with the platform work, took most of the pilot. After that, a 10 to 13 question lab took about 30 to 40 minutes to write (question list, generator script, checks, hints, README), under a minute to prove both routes, and 1 to 2 minutes to play. A 19 question finale took about an hour. Labs with packages (numpy, pandas, scikit-learn) add a first download of a minute or so to the proof and the play; AI labs keep using `FakeLLM` in checks exactly as before.
