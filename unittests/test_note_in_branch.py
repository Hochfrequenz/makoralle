"""``SDNote.branch_path``: a note that stands in a fragment branch, through every serializer.

The diagram is invented. Its outer ``alt`` has an empty ``[else]`` and a first branch that nests a
second ``alt``, again with an empty ``[else]``; a note in either cannot be anchored to a step.
"""

import pathlib
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from makoralle.models.process import SDBranchRef, SDFragment, SDNote, SequenceDiagram, branch_at
from makoralle.serialization.makrake import canonical_json, makrake_diagram
from makoralle.serialization.process_yaml import load_yaml, process_from_yaml, process_to_yaml
from makoralle.serialization.wsd import emit_wsd
from makoralle.webapp_export import export_makrake_inputs, sd_content_hash

_HEAD = """process:
  id: beispiel
  name: Beispiel
  source: Beispielquelle
  category: ''
"""

#: One diagram as `process_to_yaml` writes it, up to the notes.
_DIAGRAM = """participants:
- A
- B
steps:
- nr: 1
  sender: A
  receiver: B
  message: Anfrage
  description: ''
  pid_refs: []
  line: solid
  arrowhead: open
- nr: 2
  sender: B
  receiver: A
  message: Antwort
  description: ''
  pid_refs: []
  line: solid
  arrowhead: open
fragments:
- type: alt
  branches:
  - condition: Anfrage zulässig
    step_nrs: []
    fragments:
    - type: alt
      branches:
      - condition: Antwort nötig
        step_nrs:
        - 2
        fragments: []
      - condition: else
        step_nrs: []
        fragments: []
  - condition: else
    step_nrs: []
    fragments: []
notes:
- position: over
  participants:
  - A
  text: zum ganzen Diagramm
- position: over
  participants:
  - B
  text: nach Schritt 1
  after_step: 1
"""

_OUTER_ELSE = [{"fragment": 0, "branch": 1}]
_NESTED_ELSE = [{"fragment": 0, "branch": 0}, {"fragment": 0, "branch": 1}]

_NOTES_IN_BRANCHES = """- position: over
  participants:
  - B
  text: nichts weiter zu tun
  branch_path:
  - fragment: 0
    branch: 1
- position: over
  participants:
  - A
  text: keine Antwort
  branch_path:
  - fragment: 0
    branch: 0
  - fragment: 0
    branch: 1
"""


def _process_yaml(diagram: str) -> str:
    return _HEAD + "sequence_diagram:\n" + "".join(f"  {line}\n" for line in diagram.splitlines())


def _diagram(branch_path: Any = None, **note: Any) -> dict[str, Any]:
    """The diagram as a mapping; with ``branch_path``, one more note that has it."""
    diagram: dict[str, Any] = yaml.safe_load(_DIAGRAM)
    if branch_path is not None:
        diagram["notes"].append(
            {"position": "over", "participants": ["B"], "text": "Hinweis", "branch_path": branch_path, **note}
        )
    return diagram


def _payload(diagram: dict[str, Any]) -> dict[str, Any]:
    return makrake_diagram(diagram, diagram_id="beispiel", name="Beispiel")


def test_yaml_without_the_key_re_emits_byte_identically() -> None:
    text = _process_yaml(_DIAGRAM)
    process = process_from_yaml(text)
    assert process.sequence_diagram is not None
    assert [n.branch_path for n in process.sequence_diagram.notes] == [None, None]
    assert process_to_yaml(process) == text


def test_yaml_with_notes_in_branches_round_trips() -> None:
    text = _process_yaml(_DIAGRAM + _NOTES_IN_BRANCHES)
    process = process_from_yaml(text)
    assert process.sequence_diagram is not None
    outer, nested = process.sequence_diagram.notes[2:]
    assert outer.branch_path == [SDBranchRef(fragment=0, branch=1)]
    assert nested.branch_path == [SDBranchRef(fragment=0, branch=0), SDBranchRef(fragment=0, branch=1)]
    assert process_to_yaml(process) == text


@pytest.mark.parametrize(
    ("path", "condition"),
    [
        pytest.param([(0, 0)], "a", id="first-branch"),
        pytest.param([(0, 1)], "b", id="second-branch"),
        pytest.param([(1, 0)], "c", id="second-fragment"),
        pytest.param([(0, 1), (0, 0)], "b0", id="nested"),
        pytest.param([(0, 1), (1, 1)], "b2", id="nested-second-fragment"),
        pytest.param([(0, 1), (1, 1), (0, 0)], "b2x", id="three-levels"),
    ],
)
def test_branch_at_follows_the_path(path: list[tuple[int, int]], condition: str) -> None:
    def alt(*branches: dict[str, Any]) -> dict[str, Any]:
        return {"type": "alt", "branches": list(branches)}

    deepest = alt({"condition": "b2x"})
    nested = [alt({"condition": "b0"}), alt({"condition": "b1"}, {"condition": "b2", "fragments": [deepest]})]
    fragments = [
        SDFragment.model_validate(alt({"condition": "a"}, {"condition": "b", "fragments": nested})),
        SDFragment.model_validate(alt({"condition": "c"})),
    ]
    assert branch_at(fragments, [SDBranchRef(fragment=f, branch=b) for f, b in path]).condition == condition


def test_branch_at_rejects_an_empty_path() -> None:
    with pytest.raises(ValueError, match="branch_path is empty"):
        branch_at([], [])


_INVALID = [
    pytest.param([], {}, "branch_path is empty", id="empty-path"),
    pytest.param([{"fragment": 1, "branch": 0}], {}, r"branch_path\[0\]: no fragment 1", id="no-such-fragment"),
    pytest.param([{"fragment": 0, "branch": 2}], {}, r"branch_path\[0\]: no branch 2", id="no-such-branch"),
    pytest.param(
        [{"fragment": 0, "branch": 1}, {"fragment": 0, "branch": 0}],
        {},
        r"branch_path\[1\]: no fragment 0",
        id="nothing-nested-in-that-branch",
    ),
    pytest.param(
        [{"fragment": 0, "branch": 0}, {"fragment": 0, "branch": 2}],
        {},
        r"branch_path\[1\]: no branch 2",
        id="no-such-nested-branch",
    ),
    # Python would count these from the end of the list and find a branch.
    pytest.param([{"fragment": -1, "branch": 0}], {}, "no fragment -1", id="negative-fragment"),
    pytest.param([{"fragment": 0, "branch": -1}], {}, "no branch -1", id="negative-branch"),
    pytest.param([{"fragment": 0}], {}, "Field required", id="half-a-pair"),
    pytest.param(_OUTER_ELSE, {"after_step": 1}, "has both an after_step and a branch_path", id="two-anchors"),
]


@pytest.mark.parametrize(("path", "note", "message"), _INVALID)
def test_the_model_rejects_an_anchor_that_leads_nowhere(path: Any, note: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        SequenceDiagram.model_validate(_diagram(path, **note))


@pytest.mark.parametrize(("path", "note", "message"), _INVALID)
def test_the_makrake_export_rejects_the_same_anchors(path: Any, note: dict[str, Any], message: str) -> None:
    """The exporter reads plain mappings, so the model's own check never ran on them."""
    with pytest.raises(ValueError, match=message) as error:
        _payload(_diagram(path, **note))
    assert str(error.value).startswith("beispiel: note 'Hinweis': ")


@pytest.mark.parametrize("path", [[], [{"fragment": -1, "branch": 0}], [{"fragment": 0, "branch": -1}]])
def test_the_model_names_the_note_of_an_empty_or_negative_path(path: list[dict[str, int]]) -> None:
    with pytest.raises(ValidationError, match="note 'Hinweis': branch_path"):
        SequenceDiagram.model_validate(_diagram(path))


@pytest.mark.parametrize("field", ["fragment", "branch"])
def test_a_reference_made_negative_after_construction_is_rejected(field: str) -> None:
    """Pydantic neither validates assignment nor validates a model instance again, so the lookup has to."""
    ref = SDBranchRef(fragment=0, branch=0)
    note = SDNote(position="over", participants=["B"], text="Hinweis", branch_path=[ref])
    setattr(ref, field, -1)
    fragments = SequenceDiagram.model_validate(_diagram()).fragments
    with pytest.raises(ValueError, match=f"no {field} -1"):
        branch_at(fragments, [ref])
    with pytest.raises(ValidationError, match=f"note 'Hinweis': .*no {field} -1"):
        SequenceDiagram.model_validate({**_diagram(), "notes": [note]})
    diagram = _diagram()
    diagram["notes"] = [{"position": "over", "participants": ["B"], "text": "Hinweis", "branch_path": [ref]}]
    with pytest.raises(ValueError, match=f"beispiel: note 'Hinweis': .*no {field} -1"):
        _payload(diagram)


def test_a_bad_path_names_the_file_and_the_note(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "beispiel.yaml"
    path.write_text(_process_yaml(_DIAGRAM + _NOTES_IN_BRANCHES.replace("branch: 1", "branch: 7")), encoding="utf-8")
    with pytest.raises(ValueError, match=r"beispiel\.yaml.*\n(.*\n)*.*nichts weiter zu tun.*no branch 7"):
        load_yaml(path)


@pytest.mark.parametrize("path", [_OUTER_ELSE, _NESTED_ELSE])
def test_the_makrake_input_carries_the_path(path: list[dict[str, int]]) -> None:
    payload = _payload(_diagram(path))
    assert payload["notes"][-1] == {
        "position": "over",
        "participants": ["B"],
        "text": "Hinweis",
        "after_step": None,
        "branch_path": path,
    }
    # The path is one into the payload's own fragments: both notes stand in an empty `[else]`.
    fragments = payload["fragments"]
    for ref in path:
        branch = fragments[ref["fragment"]]["branches"][ref["branch"]]
        fragments = branch["fragments"]
    assert (branch["guard"], branch["step_numbers"], branch["fragments"]) == ("else", [], [])


def test_the_makrake_export_resolves_the_path_on_the_shape_it_writes() -> None:
    """``fragments: null`` and ``branches: null`` are empty lists to the exporter, with a note in a branch too."""
    diagram = _diagram(_OUTER_ELSE)
    diagram["fragments"][0]["branches"][1]["fragments"] = None
    diagram["fragments"].append({"type": "alt", "branches": [{"condition": "c", "fragments": None}]})
    diagram["fragments"].append({"type": "opt", "branches": None})
    assert _payload(diagram)["notes"][-1]["branch_path"] == _OUTER_ELSE


@pytest.mark.parametrize("path", [_OUTER_ELSE, _NESTED_ELSE])
def test_the_makrake_export_resolves_the_path_on_the_normalised_fragments(path: list[dict[str, int]]) -> None:
    """The branch of the note has no ``fragments`` key, which only the payload's shape fills in (makoralle#148).

    With the diagram's raw fragments the lookup stops at that branch, although the note is valid.
    """
    diagram = _diagram(path)
    fragments = diagram["fragments"]
    for ref in path:
        branch = fragments[ref["fragment"]]["branches"][ref["branch"]]
        fragments = branch.get("fragments")
    branch.pop("fragments", None)
    assert _payload(diagram)["notes"][-1]["branch_path"] == path


@pytest.mark.parametrize("explicit_null", [False, True])
def test_the_makrake_input_of_other_notes_has_no_such_key(explicit_null: bool) -> None:
    """``null`` is what a ``model_dump()`` without ``exclude_none`` leaves in a mapping."""
    diagram = _diagram()
    if explicit_null:
        for note in diagram["notes"]:
            note["branch_path"] = None
    assert canonical_json(_payload(diagram)["notes"]) == (
        '[{"after_step":null,"participants":["A"],"position":"over","text":"zum ganzen Diagramm"},'
        '{"after_step":1,"participants":["B"],"position":"over","text":"nach Schritt 1"}]'
    )


def test_the_path_reaches_the_exported_makrake_file(tmp_path: pathlib.Path) -> None:
    (tmp_path / "yaml").mkdir()
    (tmp_path / "yaml" / "beispiel.yaml").write_text(_process_yaml(_DIAGRAM + _NOTES_IN_BRANCHES), encoding="utf-8")
    export_makrake_inputs(output_dir=tmp_path, dest=tmp_path / "makrake")
    (exported,) = (tmp_path / "makrake").glob("*.json")
    notes = yaml.safe_load(exported.read_text(encoding="utf-8"))["notes"]
    assert [n.get("branch_path") for n in notes] == [None, None, _OUTER_ELSE, _NESTED_ELSE]


def test_moving_a_note_into_a_branch_changes_the_approved_content() -> None:
    """Hashed is what the YAML holds, so a field the model lost would leave the hash unchanged."""
    diagrams = [_diagram(_OUTER_ELSE), _diagram(_OUTER_ELSE), _diagram(_NESTED_ELSE)]
    del diagrams[0]["notes"][-1]["branch_path"]
    dumped = [SequenceDiagram.model_validate(d).model_dump(exclude_none=True) for d in diagrams]
    assert len({sd_content_hash(d) for d in dumped}) == 3


def test_the_wsd_does_not_know_the_path() -> None:
    """The DSL output is frozen: a note in a branch is drawn there like one on the whole diagram."""
    anchored = SequenceDiagram.model_validate(_diagram(_NESTED_ELSE))
    assert anchored.notes[-1].branch_path is not None
    plain = anchored.model_copy(
        update={"notes": [SDNote.model_validate(n.model_dump(exclude={"branch_path"})) for n in anchored.notes]}
    )
    assert emit_wsd(anchored) == emit_wsd(plain)
