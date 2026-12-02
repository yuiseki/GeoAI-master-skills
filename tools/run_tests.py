"""Run every test of the repository the way it says it runs.

    python3 tools/run_tests.py [ROOT ...] [--jobs N] [--list]

A test file names its own command on its first line, the docstring (the rule of .agents/skills/check_skills.py:
`uvx --with duckdb --with pytest pytest test_x.py`, also as a # comment, run from the folder its path to the file
is relative to; or `Run with: python3 <path>`, run
from the repository root). Running them all with one bare `pytest` instead gives every test whatever packages the
local Python has (a DuckDB 1.3 made 43 tests of evals/curriculum fail on 2026-11-10). Test files that name no
command (evals/test_*.py) run together, with pytest, under the pinned toolchain of the eval images
(evals/requirements-evals.lock).

ROOT: folders to search (default .agents/skills, evals, docs, tools). projects/ is left out: its tests mostly
name no command and some read data that is not in the repository.

Exit status 1 when any test fails. Wrap the whole run in a memory and CPU limit on a shared machine.

Sharding (CI runs several runners at once): --shard K/N runs the K-th of N groups. Each runner computes the same
split alone: jobs are taken longest first and each goes to the group with the least time so far, by the seconds in
tools/test_durations.tsv (a job not in the table counts as the median of the known ones). Jobs with the same needs
on the machine (the Japanese font, DuckDB extensions installed beforehand; read from the .py files beside each test)
share shards, so a shard runs only the setup it needs (--needs prints it). A test file expected to take longer than
--split-above seconds runs as one job per test function. Inside a shard, and without --shard too, the longest jobs
start first. --write-durations FILE writes the seconds measured in this run, the same TSV, to refresh the table.

Slow tests: tools/slow_tests.txt lists pytest node IDs too slow for every push. --exclude-slow leaves them out (a
split piece is dropped, a whole file gets --deselect); --only-slow runs just them, for their own workflow.
"""

import argparse
import os
import re
import shlex
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ROOTS = [".agents/skills", "evals", "docs", "tools"]
LOCK = "evals/requirements-evals.lock"
RUNNERS = {"uvx", "uv", "python3"}
# Thread pools of the numeric libraries. Unset, each job starts one thread per core, and several jobs under a CPU
# limit spend their time waiting on each other.
THREAD_VARS = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS")
SKIP = {"__pycache__", ".pytest_cache", "node_modules", ".venv"}


def declared(path, root=ROOT):
    """The command a test file names on its first line, and the folder to run it from; None when it names none."""
    try:
        first = Path(path).read_text(encoding="utf-8").splitlines()[0]
    except (IndexError, UnicodeDecodeError):
        return None
    line = first.strip()
    for q in ('"""', "'''"):
        line = line.removeprefix(q).removesuffix(q).strip()
    line = line.removeprefix("#").strip().removeprefix("Run with:").strip()
    try:
        argv = shlex.split(line, comments=True)
    except ValueError:
        return None
    if not argv or argv[0] not in RUNNERS or any(t in {"&&", "||", ";", "|"} for t in argv):
        return None
    if argv[0] == "python3":
        return argv, Path(root)
    # The folder the file's own path in the command is relative to: test_x.py from its folder, scripts/test_x.py
    # from the one above.
    path = Path(path).resolve()
    for arg in reversed(argv):
        rel = arg.removeprefix("./")
        if rel.endswith(".py") and path.as_posix().endswith("/" + rel):
            return argv, Path(path.as_posix()[: -len(rel) - 1])
    return argv, path.parent


def clean_env(env=None, threads=None):
    """The environment without what a local Python distribution sets for its own geo libraries: the wheels bring
    their own PROJ and GDAL data, and an older proj.db or a PYTHONPATH from outside changes what a test sees."""
    env = dict(os.environ if env is None else env)
    env = {k: v for k, v in env.items() if not k.startswith(("PROJ_", "GDAL_", "CONDA_")) and k != "PYTHONPATH"}
    env.setdefault("UV_PYTHON", "3.12")      # the Python of the eval images; a test's own --python still wins
    if threads:
        env.update(dict.fromkeys(THREAD_VARS, str(threads)))
    return env


def _files(roots, root):
    for r in roots:
        for p in sorted((Path(root) / r).rglob("test_*.py")):
            if not SKIP & set(p.relative_to(root).parts):
                yield p


def plan(roots, root=ROOT):
    """One job per file that names its command, and one job for all the rest."""
    jobs, rest = [], []
    for p in _files(roots or DEFAULT_ROOTS, root):
        rel = p.relative_to(root).as_posix()
        d = declared(p, root)
        if d:
            jobs.append({"argv": d[0], "cwd": d[1], "files": [rel]})
        else:
            rest.append(rel)
    if rest:
        jobs.append({"argv": ["uvx", "--python", "3.12", "--with-requirements", LOCK, "pytest", "-q", *rest],
                     "cwd": Path(root), "files": rest})
    return jobs


DURATIONS = ROOT / "tools" / "test_durations.tsv"


def job_key(job):
    """The name of a job in the durations table: its file, or __lock__ for the files run together."""
    return "__lock__" if "--with-requirements" in job["argv"] else job["files"][0]


def read_durations(path):
    path = Path(path)
    if not path.exists():
        return {}
    rows = [l.split("\t") for l in path.read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    return {k: float(v) for k, v in rows}


def write_durations(path, seconds):
    lines = ["path\tseconds"] + [f"{k}\t{seconds[k]:.1f}" for k in sorted(seconds)]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def estimate(job, durations):
    if "estimate" in job and job_key(job) not in durations:
        return job["estimate"]
    key = job_key(job)
    if key in durations:
        return durations[key]
    pieces = [v for k, v in durations.items() if k.startswith(key + "::")]
    if pieces:
        return sum(pieces)
    return statistics.median(durations.values()) if durations else 1.0


def parse_shard(text):
    try:
        k, n = (int(x) for x in text.split("/"))
    except ValueError:
        raise ValueError(f"--shard is K/N, not {text!r}") from None
    if not 1 <= k <= n:
        raise ValueError(f"--shard {text}: K must be between 1 and N")
    return k, n


def longest_first(jobs, durations):
    return sorted(jobs, key=lambda j: (-estimate(j, durations), job_key(j)))


def assign(jobs, durations, n):
    """N groups of jobs: longest first, each to the group with the least time so far (ties to the lower group)."""
    groups, load = [[] for _ in range(n)], [0.0] * n
    for j in longest_first(jobs, durations):
        g = min(range(n), key=lambda i: (load[i], i))
        groups[g].append(j)
        load[g] += estimate(j, durations)
    return groups


NEEDS = {
    # what the workflow installs before the tests, and how a test's folder shows it uses it
    "font": re.compile(r"cjk_font|noto sans cjk|notosanscjk|fonts-noto", re.I),
    "duckdb": re.compile(r"(install|load)[ _('\"]+(spatial|h3|httpfs)|install_extension|load_extension|from community", re.I),
}


def needs(job, root=ROOT):
    """The machine setup a job needs: what the .py files in the folders of its test files use."""
    found = set()
    for d in {(Path(root) / f.split("::")[0]).parent for f in job["files"]}:
        text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in sorted(d.glob("*.py")))
        found |= {n for n, rx in NEEDS.items() if rx.search(text)}
    return frozenset(found)


def assign_by_needs(jobs, durations, n, need=needs):
    """N shards as dicts (needs, jobs). Jobs with the same needs share shards, and each group of needs gets shards in
    proportion to its time (at least one). With fewer shards than groups, all jobs share the shards and each shard
    needs the union of its jobs' needs."""
    groups = {}
    for j in jobs:
        groups.setdefault(need(j), []).append(j)
    if n < len(groups):
        return [{"needs": frozenset().union(*map(need, g)) if g else frozenset(), "jobs": g}
                for g in assign(jobs, durations, n)]
    order = sorted(groups, key=lambda k: sorted(k))
    time = {k: sum(estimate(j, durations) for j in groups[k]) for k in order}
    count = {k: 1 for k in order}
    for _ in range(n - len(order)):
        k = max(order, key=lambda k: (time[k] / count[k], -order.index(k)))
        count[k] += 1
    out = []
    for k in order:
        out += [{"needs": k, "jobs": g} for g in assign(groups[k], durations, count[k])]
    return out


TEST_FUNC = re.compile(r"^def (test_\w+)\(", re.M)


def piece_estimate(key, file_key, pieces, durations):
    return durations[key] if key in durations else estimate({"argv": [], "files": [file_key]}, durations) / pieces


def expand(jobs, durations, above=90.0, root=ROOT):
    """Jobs of one test file longer than `above` seconds, split into one job per top-level test function (pytest
    node IDs). A file with classes, with one function, or whose command does not end with the file is kept whole."""
    out = []
    for j in jobs:
        rel = j["files"][0]
        path = Path(root) / rel
        if (len(j["files"]) != 1 or "pytest" not in j["argv"] or estimate(j, durations) <= above
                or j["argv"][-1] not in (rel, path.name)):
            out.append(j)
            continue
        text = path.read_text(encoding="utf-8")
        names = TEST_FUNC.findall(text)
        if re.search(r"^class ", text, re.M) or len(names) < 2:
            out.append(j)
            continue
        for name in names:
            key = f"{rel}::{name}"
            out.append({**j, "argv": [*j["argv"][:-1], f"{j['argv'][-1]}::{name}"], "files": [key],
                        "estimate": piece_estimate(key, rel, len(names), durations)})
    return out


SLOW = ROOT / "tools" / "slow_tests.txt"


def read_slow(path=SLOW):
    path = Path(path)
    if not path.exists():
        return []
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def _whole_file_jobs(jobs, slow):
    """For each slow node ID, the planned job that runs its whole file (or its own piece)."""
    by_file = {j["files"][0]: j for j in jobs if len(j["files"]) == 1}
    for entry in slow:
        f = entry.split("::")[0]
        if f not in by_file and entry not in by_file:
            raise SystemExit(f"{SLOW.name}: {entry} names no planned test file")
    return by_file


def exclude_slow(jobs, slow):
    """The jobs without the slow tests: their pieces dropped, or --deselect added to their file's command."""
    _whole_file_jobs(jobs, slow)
    out = []
    for j in jobs:
        key = j["files"][0] if len(j["files"]) == 1 else None
        if key in slow:
            continue
        mine = [e for e in slow if key and e.split("::")[0] == key]
        if mine:
            base = j["argv"][-1]
            extra = [a for e in mine for a in ("--deselect", f"{base}::{e.split('::')[1]}")]
            j = {**j, "argv": [*j["argv"], *extra]}
        out.append(j)
    return out


def only_slow(jobs, slow):
    """One job per slow test, run with its file's command."""
    by_file = _whole_file_jobs(jobs, slow)
    out = []
    for entry in slow:
        if entry in by_file:
            out.append(by_file[entry])
            continue
        j = by_file[entry.split("::")[0]]
        out.append({**j, "argv": [*j["argv"][:-1], f"{j['argv'][-1]}::{entry.split('::')[1]}"], "files": [entry]})
    return out


def _run(job, threads=1):
    t = time.time()
    r = subprocess.run([*job["argv"], *(["-p", "no:cacheprovider"] if "pytest" in job["argv"] else [])],
                       cwd=job["cwd"], capture_output=True, text=True, env=clean_env(threads=threads))
    return job, r.returncode, r.stdout + r.stderr, time.time() - t


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("roots", nargs="*")
    a.add_argument("--jobs", type=int, default=4)
    a.add_argument("--threads", type=int, default=1, help="threads per job for the numeric libraries")
    a.add_argument("--list", action="store_true", help="print the commands and exit")
    a.add_argument("--shard", help="K/N: run the K-th of N groups balanced by tools/test_durations.tsv")
    a.add_argument("--durations", default=str(DURATIONS), help="the table of seconds per job")
    a.add_argument("--write-durations", help="write the seconds measured in this run to this TSV")
    a.add_argument("--split-above", type=float, default=90.0,
                   help="split a test file expected to take longer (seconds) into one job per test function")
    a.add_argument("--needs", action="store_true", help="with --shard: print the setup the shard needs and exit")
    slow = a.add_mutually_exclusive_group()
    slow.add_argument("--exclude-slow", action="store_true", help="leave out the tests in tools/slow_tests.txt")
    slow.add_argument("--only-slow", action="store_true", help="run only the tests in tools/slow_tests.txt")
    a = a.parse_args()
    durations = read_durations(a.durations)
    if a.only_slow:
        jobs = only_slow(plan(a.roots), read_slow())
    else:
        jobs = expand(plan(a.roots), durations, a.split_above)
        if a.exclude_slow:
            jobs = exclude_slow(jobs, read_slow())
    if a.shard:
        k, n = parse_shard(a.shard)
        shard = assign_by_needs(jobs, durations, n)[k - 1]
        if a.needs:
            print(" ".join(sorted(shard["needs"])))
            return 0
        jobs = longest_first(shard["jobs"], durations)
        print(f"shard {k}/{n} (needs: {' '.join(sorted(shard['needs'])) or 'nothing'}): {len(jobs)} jobs, "
              f"about {sum(estimate(j, durations) for j in jobs):.0f} s", flush=True)
    else:
        jobs = longest_first(jobs, durations)
    if a.list:
        for j in jobs:
            print(f"({j['cwd'].relative_to(ROOT).as_posix() or '.'}) {shlex.join(j['argv'])}")
        return 0
    failed, measured = [], {}
    with ThreadPoolExecutor(a.jobs) as ex:
        for job, code, out, sec in ex.map(lambda j: _run(j, a.threads), jobs):
            measured[job_key(job)] = sec
            name = job["files"][0] if len(job["files"]) == 1 else f"{len(job['files'])} files under the lock"
            print(f"{'ok  ' if code == 0 else 'FAIL'} {sec:6.1f}s {name}", flush=True)
            if code:
                failed.append(name)
                print("\n".join("    " + l for l in out.rstrip().splitlines()[-30:]), flush=True)
    if a.write_durations:
        write_durations(a.write_durations, measured)
    print(f"{len(jobs) - len(failed)} of {len(jobs)} jobs passed")
    for f in failed:
        print("failed:", f)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
