"""Record the fixed plan before any RS-12b data is read: SHA-256 of the plan, spec, tracker, labels and the skill
scripts used, and the git revision. Writes outputs/rs12/fixation.json (refuses to overwrite it).

    python3 scripts/rs12/r12_000_fix.py
"""
import datetime as dt
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common12 as c  # noqa: E402


def main():
    out = c.OUT / "fixation.json"
    if out.exists():
        sys.exit(f"refused: {out} exists")
    files = [c.PROJECT / n for n in ("RS12_EXPERIMENT_PLAN.md", "RS12_EXPERIMENT_TRACKER.md", "rs12_analysis_spec.json")]
    files += sorted((c.PROJECT / "labels").glob("*"))
    skills = sorted(c.SKILL.glob("*.py")) + sorted(c.MAP_AREA.glob("*.py"))
    rev = subprocess.run(["git", "rev-parse", "HEAD"], cwd=c.ROOT, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--", ".agents", str(c.PROJECT)], cwd=c.ROOT,
                           capture_output=True, text=True).stdout.splitlines()
    c.write_json(out, {"recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                       "git_head": rev, "uncommitted_at_record": dirty,
                       "plan_files": {str(p.relative_to(c.ROOT)): c.sha256(p) for p in files},
                       "skill_scripts": {str(p.relative_to(c.ROOT)): c.sha256(p) for p in skills}})
    print(out)


if __name__ == "__main__":
    main()
