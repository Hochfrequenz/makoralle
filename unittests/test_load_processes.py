"""``load_processes`` reads a Formatversion's directory of process YAML, failing loudly."""

from pathlib import Path

import pytest

from makoralle.models.process import Process
from makoralle.serialization.process_yaml import emit_yaml, load_processes


def _emit(directory: Path, file_stem: str, process_id: str) -> None:
    emit_yaml(Process(id=process_id, name=process_id, source="GPKE", category="test"), directory)
    (directory / f"{process_id}.yaml").rename(directory / f"{file_stem}.yaml")


def test_loads_all_sorted(tmp_path: Path) -> None:
    _emit(tmp_path, "b", "proc_b")
    _emit(tmp_path, "a", "proc_a")
    assert [p.id for p in load_processes(tmp_path)] == ["proc_a", "proc_b"]


def test_empty_dir_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"no \*\.yaml"):
        load_processes(tmp_path)


def test_bad_file_error_names_it(tmp_path: Path) -> None:
    _emit(tmp_path, "a", "proc_a")
    (tmp_path / "broken.yaml").write_text("process:\n  id: x\n  bogus_field: 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"broken\.yaml"):
        load_processes(tmp_path)


def test_empty_file_raises(tmp_path: Path) -> None:
    (tmp_path / "empty.yaml").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match=r"empty\.yaml"):
        load_processes(tmp_path)
