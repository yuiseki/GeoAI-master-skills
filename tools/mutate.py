"""Run recorded mutation tests: put one known error into a copy of the code at a time and see whether a test fails.

    python3 tools/mutate.py docs/remote-sensing-pipeline/mutations-rs11.json --work NEW_DIR [--only NAME ...]

The definition (JSON) lists the folders to copy (relative to the repository root) and the mutations: name, file
(relative to the root), old (text that must occur exactly once in the file), new (its replacement), and tests (test
files, relative to the root; each runs the way its first line says, as tools/run_tests.py runs it). For each mutation
the folders are copied into NEW_DIR/<name>/ (nothing in the repository is changed), the file is mutated, and the tests
run in order until one fails: KILLED (a test failed) or SURVIVED (all passed). An `old` that does not occur exactly
once stops the run before anything is copied: the definition no longer fits the code and must be updated, not
guessed. GEOAI_REALDATA is unset: mutations are judged on the synthetic tests.

Writes NEW_DIR/results.jsonl (one line per mutation) and prints a line per mutation. Exit 0 when every mutation was
killed, 2 when any survived, 1 on a wrong definition. Wrap it in a memory and CPU limit on a shared machine.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_tests import ROOT, clean_env, declared  # noqa: E402


def slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def check(defn, root):
    """Errors in the definition: missing fields, files, tests, or an `old` text that does not occur exactly once."""
    errors, names = [], set()
    for m in defn.get("mutations") or []:
        n = m.get("name")
        if not n or n in names or slug(n) in {slug(x) for x in names}:
            errors.append(f"mutation name {n!r} missing or repeated")
        names.add(n)
        f = Path(root) / (m.get("file") or "")
        if not f.is_file():
            errors.append(f"{n}: the file {m.get('file')} does not exist")
            continue
        k = f.read_text(encoding="utf-8").count(m.get("old") or "\0")
        if k != 1 or not m.get("old") or m.get("new") is None or m["old"] == m["new"]:
            errors.append(f"{n}: `old` occurs {k} times in {m.get('file')} (it must occur exactly once, and differ "
                          "from `new`)")
        for t in m.get("tests") or []:
            if declared(Path(root) / t, root) is None:
                errors.append(f"{n}: the test {t} does not exist or names no command on its first line")
        if not m.get("tests"):
            errors.append(f"{n}: no tests")
        if not any((m.get("file") or "").startswith(c.rstrip("/") + "/") for c in defn.get("copy") or []):
            errors.append(f"{n}: {m.get('file')} is not inside a copied folder")
    if not defn.get("mutations"):
        errors.append("no mutations")
    return errors


def run_one(m, defn, root, work, timeout):
    d = Path(work) / slug(m["name"])
    for c in defn["copy"]:
        shutil.copytree(Path(root) / c, d / c, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    f = d / m["file"]
    f.write_text(f.read_text(encoding="utf-8").replace(m["old"], m["new"]), encoding="utf-8")
    env = clean_env()
    env.pop("GEOAI_REALDATA", None)
    for t in m["tests"]:
        argv, cwd = declared(d / t, d)
        try:
            r = subprocess.run([*argv, *(["-x", "-p", "no:cacheprovider"] if "pytest" in argv else [])], cwd=cwd,
                               capture_output=True, text=True, env=env, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"name": m["name"], "result": "KILLED", "by": t, "detail": f"timeout after {timeout} s"}
        if r.returncode:
            tail = (r.stdout.strip().splitlines() or [""])[-1]
            return {"name": m["name"], "result": "KILLED", "by": t, "detail": tail}
    return {"name": m["name"], "result": "SURVIVED", "by": None, "detail": "every test passed"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("definition")
    ap.add_argument("--work", required=True, help="a new folder for the copies and results.jsonl")
    ap.add_argument("--only", nargs="*", help="run only these mutation names")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--timeout", type=float, default=900)
    a = ap.parse_args(argv)
    defn = json.loads(Path(a.definition).read_text(encoding="utf-8"))
    errors = check(defn, a.root)
    if a.only:
        unknown = set(a.only) - {m["name"] for m in defn.get("mutations") or []}
        errors += [f"--only: unknown mutation {n!r}" for n in sorted(unknown)]
    work = Path(a.work)
    if work.exists():
        errors.append(f"{work} exists: give a new folder")
    if errors:
        print("refused:\n- " + "\n- ".join(errors), file=sys.stderr)
        return 1
    work.mkdir(parents=True)
    survived = 0
    with open(work / "results.jsonl", "w", encoding="utf-8") as out:
        for m in defn["mutations"]:
            if a.only and m["name"] not in a.only:
                continue
            r = run_one(m, defn, a.root, work, a.timeout)
            survived += r["result"] == "SURVIVED"
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
            out.flush()
            print(f"{r['result']:8s} {m['name']}  {r['by'] or ''}  {r['detail']}", flush=True)
    return 2 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
