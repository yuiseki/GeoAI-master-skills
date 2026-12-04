"""uvx --python 3.12 --with pytest pytest -q test_mutate.py"""

# Tests for mutate.py: a recorded mutation is applied to a copy only, a test that catches it kills it, one that
# does not lets it survive, and a definition that no longer fits the code is refused before anything runs.

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import mutate  # noqa: E402


def repo(tmp):
    (tmp / "pkg").mkdir(parents=True)
    (tmp / "pkg" / "lib.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (tmp / "pkg" / "test_lib.py").write_text(
        '"""python3 -m pytest -q pkg/test_lib.py"""\nimport sys\nsys.path.insert(0, "pkg")\nimport lib\n\n\n'
        "def test_add():\n    assert lib.add(2, 3) == 5\n", encoding="utf-8")
    (tmp / "pkg" / "test_none.py").write_text('"""python3 -m pytest -q pkg/test_none.py"""\n\n\ndef test_x():\n'
                                              "    assert True\n", encoding="utf-8")
    return tmp


def defn(tmp, mutations):
    p = tmp / "m.json"
    p.write_text(json.dumps({"copy": ["pkg"], "mutations": mutations}), encoding="utf-8")
    return str(p)


def test_a_caught_mutation_is_killed_and_the_repository_is_unchanged(tmp_path):
    r = repo(tmp_path / "r")
    d = defn(tmp_path, [{"name": "minus", "file": "pkg/lib.py", "old": "a + b", "new": "a - b",
                         "tests": ["pkg/test_lib.py"]}])
    assert mutate.main([d, "--work", str(tmp_path / "w"), "--root", str(r)]) == 0
    res = [json.loads(x) for x in (tmp_path / "w" / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert res[0]["result"] == "KILLED" and res[0]["by"] == "pkg/test_lib.py"
    assert "a + b" in (r / "pkg" / "lib.py").read_text(encoding="utf-8")
    assert "a - b" in (tmp_path / "w" / "minus" / "pkg" / "lib.py").read_text(encoding="utf-8")


def test_an_uncaught_mutation_survives(tmp_path):
    r = repo(tmp_path / "r")
    d = defn(tmp_path, [{"name": "minus", "file": "pkg/lib.py", "old": "a + b", "new": "a - b",
                         "tests": ["pkg/test_none.py"]}])
    assert mutate.main([d, "--work", str(tmp_path / "w"), "--root", str(r)]) == 2


def test_a_definition_that_no_longer_fits_is_refused(tmp_path, capsys):
    r = repo(tmp_path / "r")
    d = defn(tmp_path, [{"name": "gone", "file": "pkg/lib.py", "old": "a * b", "new": "a - b",
                         "tests": ["pkg/test_lib.py"]}])
    assert mutate.main([d, "--work", str(tmp_path / "w"), "--root", str(r)]) == 1
    assert "occurs 0 times" in capsys.readouterr().err and not (tmp_path / "w").exists()
    (tmp_path / "w").mkdir()
    d = defn(tmp_path, [{"name": "minus", "file": "pkg/lib.py", "old": "a + b", "new": "a - b",
                         "tests": ["pkg/test_lib.py"]}])
    assert mutate.main([d, "--work", str(tmp_path / "w"), "--root", str(r)]) == 1     # an existing work folder
