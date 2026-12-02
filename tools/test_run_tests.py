"""uvx --python 3.12 --with pytest pytest -q test_run_tests.py"""

# Tests for run_tests.py: each test file is run the way its first line says, and the files that say nothing are
# run together under the pinned toolchain.

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from run_tests import ROOT, declared, plan  # noqa: E402


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_uvx_line_runs_in_the_file_s_folder(tmp_path):
    f = write(tmp_path / "s" / "scripts" / "test_a.py",
              '"""uvx --from \'duckdb>=1.5.5\' --with pytest pytest test_a.py"""\n')
    assert declared(f, tmp_path) == (["uvx", "--from", "duckdb>=1.5.5", "--with", "pytest", "pytest", "test_a.py"],
                                     f.parent)


def test_the_first_line_of_a_longer_docstring_is_the_command(tmp_path):
    f = write(tmp_path / "test_b.py", '"""uvx --python 3.12 --with pytest pytest -q test_b.py\n\nMore words.\n"""\n')
    assert declared(f, tmp_path)[0][-2:] == ["-q", "test_b.py"]


def test_run_with_python3_runs_from_the_repository_root(tmp_path):
    f = write(tmp_path / ".agents" / "skills" / "test_c.py",
              '"""Run with: python3 .agents/skills/test_c.py"""\n')
    assert declared(f, tmp_path) == (["python3", ".agents/skills/test_c.py"], tmp_path)


def test_a_comment_line_and_a_path_from_the_skill_folder(tmp_path):
    """Some skills write `# uvx ... pytest scripts/test_x.py`: run it from the folder the path is relative to."""
    f = write(tmp_path / "skill" / "scripts" / "test_g.py", "# uvx --with pytest pytest scripts/test_g.py  # noqa: E501\nimport json\n")
    assert declared(f, tmp_path) == (["uvx", "--with", "pytest", "pytest", "scripts/test_g.py"], tmp_path / "skill")


def test_a_path_from_the_repository_root(tmp_path):
    f = write(tmp_path / ".agents" / "skills" / "q" / "scripts" / "test_h.py",
              "# uvx --with pytest python -m pytest -q .agents/skills/q/scripts/test_h.py\n")
    assert declared(f, tmp_path)[1] == tmp_path


def test_a_file_that_declares_nothing_has_no_command(tmp_path):
    assert declared(write(tmp_path / "test_d.py", '"""Tests for d.py."""\n'), tmp_path) is None
    assert declared(write(tmp_path / "test_e.py", "import json\n"), tmp_path) is None


def test_only_known_runners_are_taken(tmp_path):
    f = write(tmp_path / "test_f.py", '"""rm -rf / && pytest test_f.py"""\n')
    assert declared(f, tmp_path) is None


def test_the_plan_runs_the_rest_together_under_the_lock(tmp_path):
    write(tmp_path / "evals" / "test_x.py", '"""Tests for x."""\n')
    write(tmp_path / "evals" / "test_y.py", '"""Tests for y."""\n')
    write(tmp_path / "evals" / "s" / "test_z.py", '"""uvx --with pytest pytest test_z.py"""\n')
    write(tmp_path / "evals" / "helper.py", "")
    jobs = plan(["evals"], tmp_path)
    assert len(jobs) == 2
    own, rest = sorted(jobs, key=lambda j: len(j["files"]))
    assert own["argv"] == ["uvx", "--with", "pytest", "pytest", "test_z.py"]
    assert rest["cwd"] == tmp_path and rest["files"] == ["evals/test_x.py", "evals/test_y.py"]
    assert "--with-requirements" in rest["argv"] and "evals/requirements-evals.lock" in rest["argv"]
    assert rest["argv"][-2:] == ["evals/test_x.py", "evals/test_y.py"]


def test_the_repository_s_default_roots_are_all_planned():
    jobs = plan(None, ROOT)
    files = [f for j in jobs for f in j["files"]]
    assert any(f.startswith(".agents/skills/") for f in files)
    assert "evals/test_trigger.py" in files and "tools/test_run_tests.py" in files
    assert not any(f.startswith("projects/") for f in files)
    assert len(files) == len(set(files))


def test_the_local_python_s_geo_variables_do_not_reach_the_tests():
    """Anaconda's PROJ_DATA pointed rasterio's wheel at an older proj.db (EPSG unknown, 2026-11-11)."""
    from run_tests import clean_env
    env = clean_env({"PATH": "/bin", "HOME": "/h", "PROJ_DATA": "/a", "PROJ_LIB": "/a", "GDAL_DATA": "/a",
                     "GDAL_DRIVER_PATH": "/a", "PYTHONPATH": "/a", "CONDA_PREFIX": "/a", "UV_CACHE_DIR": "/c"})
    assert env == {"PATH": "/bin", "HOME": "/h", "UV_CACHE_DIR": "/c", "UV_PYTHON": "3.12"}


def test_each_job_gets_a_fixed_number_of_threads():
    """Four jobs of scikit-learn with 78 threads each crawled under a 400 % CPU limit (2026-11-11)."""
    from run_tests import clean_env
    env = clean_env({"PATH": "/bin", "OMP_NUM_THREADS": "32"}, threads=2)
    assert {env[k] for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                             "NUMEXPR_NUM_THREADS")} == {"2"}


def test_uvx_picks_the_same_python_everywhere_unless_told():
    """Without it uvx took 3.13 here and 3.11 on GitHub, where pyproj then had to build from source."""
    from run_tests import clean_env
    assert clean_env({"PATH": "/bin"})["UV_PYTHON"] == "3.12"
    assert clean_env({"PATH": "/bin", "UV_PYTHON": "3.13"})["UV_PYTHON"] == "3.13"


# Sharding: CI splits the jobs over several runners. The split must cover every job once, balance the known
# durations, and be the same on every runner (each runner computes it alone).

def _jobs(*names):
    return [{"argv": ["uvx", "pytest", n], "cwd": ROOT, "files": [n]} for n in names]


def test_a_shard_is_k_of_n():
    from run_tests import parse_shard
    assert parse_shard("2/4") == (2, 4)
    for bad in ("0/4", "5/4", "4", "a/b", "1/0"):
        with pytest.raises(ValueError):
            parse_shard(bad)


def test_the_shards_cover_every_job_once():
    from run_tests import assign
    jobs = _jobs(*[f"t{i}.py" for i in range(11)])
    shards = assign(jobs, {}, 3)
    names = [j["files"][0] for s in shards for j in s]
    assert sorted(names) == sorted(j["files"][0] for j in jobs) and len(names) == len(set(names))


def test_known_durations_are_balanced_longest_first():
    from run_tests import assign
    d = {f"t{i}.py": float(i) for i in range(1, 9)}          # 1..8 s, 36 s in all
    shards = assign(_jobs(*d), d, 2)
    assert [sum(d[j["files"][0]] for j in s) for s in shards] == [18.0, 18.0]
    # inside a shard the longest job starts first, so it does not run alone at the end
    for s in shards:
        est = [d[j["files"][0]] for j in s]
        assert est == sorted(est, reverse=True)


def test_a_job_without_a_record_counts_as_the_median_of_the_known_ones():
    from run_tests import estimate
    d = {"a.py": 1.0, "b.py": 3.0, "c.py": 100.0}
    assert estimate(_jobs("new.py")[0], d) == 3.0
    assert estimate(_jobs("a.py")[0], d) == 1.0
    assert estimate(_jobs("new.py")[0], {}) == 1.0


def test_the_split_does_not_depend_on_the_order_of_the_plan():
    from run_tests import assign
    d = {"a.py": 5.0, "b.py": 5.0, "c.py": 5.0, "d.py": 1.0}
    one = assign(_jobs("a.py", "b.py", "c.py", "d.py"), d, 2)
    two = assign(_jobs("d.py", "c.py", "b.py", "a.py"), d, 2)
    assert [[j["files"][0] for j in s] for s in one] == [[j["files"][0] for j in s] for s in two]


def test_the_lock_group_has_one_key_whatever_its_files(tmp_path):
    from run_tests import job_key
    write(tmp_path / "evals" / "test_x.py", '"""Tests for x."""\n')
    write(tmp_path / "evals" / "test_y.py", '"""Tests for y."""\n')
    (rest,) = plan(["evals"], tmp_path)
    assert job_key(rest) == "__lock__"
    assert job_key(_jobs("s/test_a.py")[0]) == "s/test_a.py"


def test_durations_are_read_and_written_as_tsv(tmp_path):
    from run_tests import read_durations, write_durations
    p = tmp_path / "d.tsv"
    write_durations(p, {"b.py": 2.25, "a.py": 10.0})
    assert p.read_text(encoding="utf-8").splitlines() == ["path\tseconds", "a.py\t10.0", "b.py\t2.2"]
    assert read_durations(p) == {"a.py": 10.0, "b.py": 2.2}
    assert read_durations(tmp_path / "missing.tsv") == {}


def test_the_committed_durations_name_jobs_that_exist():
    # a stale table only costs balance, but a renamed test would silently fall back to the median
    from run_tests import job_key, read_durations
    from run_tests import expand
    table = read_durations(ROOT / "tools" / "test_durations.tsv")
    jobs = plan([])
    keys = {job_key(j) for j in jobs} | {job_key(j) for j in expand(jobs, {}, above=0)}
    assert table and set(table) <= keys


# What a job needs on the machine beyond uv: the Japanese font, DuckDB extensions installed beforehand. Shards are
# grouped by these needs so that a shard runs only the setup its jobs need.

def test_needs_are_read_from_the_python_files_beside_the_test(tmp_path):
    from run_tests import needs
    write(tmp_path / "a" / "test_a.py", '"""uvx --with pytest pytest test_a.py"""\n')
    write(tmp_path / "a" / "map.py", "from cjk_font import use_cjk_font\n")
    write(tmp_path / "b" / "test_b.py", '"""uvx --with pytest pytest test_b.py"""\n')
    write(tmp_path / "b" / "q.py", 'con.sql("LOAD spatial")\n')
    write(tmp_path / "c" / "test_c.py", '"""uvx --with pytest pytest test_c.py"""\n')
    jobs = {j["files"][0]: j for j in plan(["a", "b", "c"], tmp_path)}
    assert needs(jobs["a/test_a.py"], tmp_path) == frozenset({"font"})
    assert needs(jobs["b/test_b.py"], tmp_path) == frozenset({"duckdb"})
    assert needs(jobs["c/test_c.py"], tmp_path) == frozenset()


def test_shards_are_grouped_by_needs_in_proportion_to_their_time():
    from run_tests import assign_by_needs
    jobs = _jobs("f1.py", "d1.py", "d2.py", "p1.py", "p2.py", "p3.py", "p4.py")
    d = {"f1.py": 10.0, "d1.py": 10.0, "d2.py": 10.0, "p1.py": 10.0, "p2.py": 10.0, "p3.py": 10.0, "p4.py": 10.0}
    need = {"f1.py": frozenset({"font"}), "d1.py": frozenset({"duckdb"}), "d2.py": frozenset({"duckdb"})}
    shards = assign_by_needs(jobs, d, 4, lambda j: need.get(j["files"][0], frozenset()))
    assert len(shards) == 4
    got = sorted((sorted(s["needs"]), sorted(j["files"][0] for j in s["jobs"])) for s in shards)
    # 10 s of font, 20 s of duckdb, 40 s of nothing: one shard each for font and duckdb, two for the rest
    assert got == [([], ["p1.py", "p3.py"]), ([], ["p2.py", "p4.py"]), (["duckdb"], ["d1.py", "d2.py"]),
                   (["font"], ["f1.py"])]


def test_with_fewer_shards_than_need_groups_a_shard_takes_the_union_of_needs():
    from run_tests import assign_by_needs
    jobs = _jobs("f1.py", "d1.py", "p1.py")
    need = {"f1.py": frozenset({"font"}), "d1.py": frozenset({"duckdb"})}
    shards = assign_by_needs(jobs, {}, 2, lambda j: need.get(j["files"][0], frozenset()))
    assert sorted(j["files"][0] for s in shards for j in s["jobs"]) == ["d1.py", "f1.py", "p1.py"]
    for s in shards:
        assert all(need.get(j["files"][0], frozenset()) <= s["needs"] for j in s["jobs"])


# Long test files are split into one job per test function, so that one file does not set the floor of the run.

def test_a_long_file_becomes_one_job_per_test_function(tmp_path):
    from run_tests import expand, job_key
    write(tmp_path / "s" / "test_slow.py", '"""uvx --with pytest pytest test_slow.py"""\n\n'
          "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n\n\ndef helper():\n    pass\n")
    (job,) = plan(["s"], tmp_path)
    pieces = expand([job], {"s/test_slow.py": 100.0}, above=50, root=tmp_path)
    assert [job_key(p) for p in pieces] == ["s/test_slow.py::test_a", "s/test_slow.py::test_b"]
    assert pieces[0]["argv"][-1] == "test_slow.py::test_a" and pieces[0]["cwd"] == job["cwd"]
    assert expand([job], {"s/test_slow.py": 10.0}, above=50, root=tmp_path) == [job]


def test_a_file_with_classes_or_one_function_is_not_split(tmp_path):
    from run_tests import expand
    write(tmp_path / "s" / "test_cls.py", '"""uvx --with pytest pytest test_cls.py"""\n\n'
          "class TestX:\n    def test_a(self):\n        pass\n\n\ndef test_b():\n    pass\n")
    write(tmp_path / "s" / "test_one.py", '"""uvx --with pytest pytest test_one.py"""\n\ndef test_a():\n    pass\n')
    jobs = plan(["s"], tmp_path)
    d = {j["files"][0]: 100.0 for j in jobs}
    assert expand(jobs, d, above=50, root=tmp_path) == jobs


def test_a_piece_without_a_record_shares_its_file_s_time():
    from run_tests import piece_estimate
    assert piece_estimate("f.py::test_a", "f.py", 3, {"f.py": 90.0}) == 30.0
    assert piece_estimate("f.py::test_a", "f.py", 3, {"f.py": 90.0, "f.py::test_a": 70.0}) == 70.0


def test_a_file_known_only_by_its_pieces_counts_as_their_sum(tmp_path):
    # once the table holds per-function seconds, the file's own row is gone; it must still be seen as long
    from run_tests import estimate, expand, job_key
    write(tmp_path / "s" / "test_slow.py", '"""uvx --with pytest pytest test_slow.py"""\n\n'
          "def test_a():\n    pass\n\n\ndef test_b():\n    pass\n")
    (job,) = plan(["s"], tmp_path)
    d = {"s/test_slow.py::test_a": 400.0, "s/test_slow.py::test_b": 20.0, "x.py": 1.0}
    assert estimate(job, d) == 420.0
    pieces = expand([job], d, above=90, root=tmp_path)
    assert [(job_key(p), estimate(p, d)) for p in pieces] == [("s/test_slow.py::test_a", 400.0),
                                                              ("s/test_slow.py::test_b", 20.0)]


# Slow tests (tools/slow_tests.txt) leave the push CI and run in their own workflow.

def _slow_file(tmp_path):
    write(tmp_path / "s" / "test_slow.py", '"""uvx --with pytest pytest test_slow.py"""\n\n'
          "def test_fast():\n    pass\n\n\ndef test_slow():\n    pass\n")
    return plan(["s"], tmp_path)


def test_excluding_a_slow_test_deselects_it_from_its_whole_file(tmp_path):
    from run_tests import exclude_slow
    (job,) = exclude_slow(_slow_file(tmp_path), ["s/test_slow.py::test_slow"])
    assert job["argv"][-2:] == ["--deselect", "test_slow.py::test_slow"]
    assert job["files"] == ["s/test_slow.py"]


def test_excluding_a_slow_test_drops_its_piece(tmp_path):
    from run_tests import exclude_slow, expand, job_key
    pieces = expand(_slow_file(tmp_path), {"s/test_slow.py": 500.0}, above=90, root=tmp_path)
    left = exclude_slow(pieces, ["s/test_slow.py::test_slow"])
    assert [job_key(j) for j in left] == ["s/test_slow.py::test_fast"]


def test_only_slow_runs_just_the_listed_tests(tmp_path):
    from run_tests import job_key, only_slow
    jobs = only_slow(_slow_file(tmp_path), ["s/test_slow.py::test_slow"])
    assert [job_key(j) for j in jobs] == ["s/test_slow.py::test_slow"]
    assert jobs[0]["argv"][-1] == "test_slow.py::test_slow"


def test_a_slow_entry_that_names_no_planned_file_stops(tmp_path):
    from run_tests import exclude_slow, only_slow
    for f in (exclude_slow, only_slow):
        with pytest.raises(SystemExit):
            f(_slow_file(tmp_path), ["s/test_gone.py::test_x"])


def test_the_committed_slow_list_names_existing_test_functions():
    from run_tests import read_slow
    for entry in read_slow(ROOT / "tools" / "slow_tests.txt"):
        path, name = entry.split("::")
        assert f"def {name}(" in (ROOT / path).read_text(encoding="utf-8"), entry
