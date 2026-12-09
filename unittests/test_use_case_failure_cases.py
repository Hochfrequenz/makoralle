"""``UseCase.failure_cases`` (makoralle#132) through the real YAML serializer.

The dataset's deserialization gate re-emits every shipped YAML with the installed makoralle and
requires the bytes to be unchanged, so a use case without the key must stay without it.
"""

from makoralle.serialization.process_yaml import process_from_yaml, process_to_yaml

_HEAD = """process:
  id: mmm
  name: MMM
  source: MMMA
  category: GPKE
use_case:
  goal: g
  description: d
  roles:
  - NB
  - MGV
  preconditions: []
  triggers: []
  postconditions_success: []
  postconditions_failure: []
"""
_TAIL = """  additional_requirements: []
"""

#: A use case as every shipped YAML has it today: no failure_cases key.
WITHOUT = _HEAD + _TAIL
WITH = _HEAD + "  failure_cases:\n  - Menge falsch berechnet.\n  - Menge mit falschem Preis bewertet.\n" + _TAIL


def test_a_use_case_without_the_key_re_emits_without_it() -> None:
    process = process_from_yaml(WITHOUT)
    assert process.use_case is not None
    assert process.use_case.failure_cases is None
    assert process_to_yaml(process) == WITHOUT


def test_failure_cases_round_trip_in_place() -> None:
    process = process_from_yaml(WITH)
    assert process.use_case is not None
    assert process.use_case.failure_cases == ["Menge falsch berechnet.", "Menge mit falschem Preis bewertet."]
    assert process_to_yaml(process) == WITH
