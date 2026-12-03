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
