"""``Process.decision_trees``, ``codelisten`` and ``pid_mappings`` load as models, and still
round-trip the shipped YAML byte for byte.

The fixtures are trimmed copies of FV2610's ``kündigung.yaml`` and ``geräteübernahme.yaml`` from
dataset v0.0.54, cut by line range so their bytes are the dataset's own.
"""

from pathlib import Path

import pytest

from makoralle.models.codeliste import Codeliste
from makoralle.models.ebd import DecisionTree
from makoralle.models.pid import PIDMapping
from makoralle.serialization.process_yaml import process_from_yaml, process_to_yaml

_FIXTURES = Path(__file__).parent / "fixtures" / "process_typed_lists"
KUENDIGUNG_YAML = (_FIXTURES / "kuendigung_trimmed.yaml").read_text(encoding="utf-8")
WITH_CODELISTE_YAML = (_FIXTURES / "geraeteuebernahme_trimmed.yaml").read_text(encoding="utf-8")


def test_loaded_pid_mappings_are_models() -> None:
    p = process_from_yaml(KUENDIGUNG_YAML)
    assert isinstance(p.pid_mappings[0], PIDMapping)
    assert p.pid_mappings[0].prüfidentifikator == 55016
    assert isinstance(p.decision_trees[0], DecisionTree)
    assert p.decision_trees[0].id == "E_0614"


def test_codelisten_are_models() -> None:
    p = process_from_yaml(WITH_CODELISTE_YAML)
    assert isinstance(p.codelisten[0], Codeliste)
    assert p.codelisten[0].id == "S_0067"


def test_typed_lists_round_trip_byte_identical() -> None:
    assert process_to_yaml(process_from_yaml(KUENDIGUNG_YAML)) == KUENDIGUNG_YAML


def test_codelisten_round_trip_keeps_their_explicit_nulls() -> None:
    """The dataset writes a Codeliste in full, ``null`` included (``valid_to``, ``bedingung``,
    ``description``), while trees and PID rows omit their ``None`` fields."""
    assert process_to_yaml(process_from_yaml(WITH_CODELISTE_YAML)) == WITH_CODELISTE_YAML


@pytest.mark.parametrize(
    ("yaml_text", "field", "exclude_none"),
    [
        (KUENDIGUNG_YAML, "decision_trees", True),
        (WITH_CODELISTE_YAML, "codelisten", False),
        (KUENDIGUNG_YAML, "pid_mappings", True),
    ],
)
def test_a_dict_assigned_after_construction_is_emitted_unchanged(
    yaml_text: str, field: str, exclude_none: bool
) -> None:
    """Pydantic does not validate assignment here, so a caller may still put plain dicts in."""
    p = process_from_yaml(yaml_text)
    items = getattr(p, field)
    assert items
    setattr(p, field, [item.model_dump(exclude_none=exclude_none) for item in items])
    assert all(isinstance(item, dict) for item in getattr(p, field))
    assert process_to_yaml(p) == yaml_text
