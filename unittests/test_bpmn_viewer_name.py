"""The bpmn-js viewer has its own file name, ``<stem>.bpmn.html``.

``<stem>.html`` in the same directory belongs to the viewer of the activity diagram.
"""

import pathlib
import re

from makoralle.serialization.bpmn import emit_bpmn
from makoralle.serialization.markdown import emit_markdown

_PUML = "@startuml\nstart\n:Anfrage stellen;\nstop\n@enduml\n"


def _write_inputs(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    puml = tmp_path / "lieferbeginn.puml"
    puml.write_text(_PUML, encoding="utf-8")
    yaml_path = tmp_path / "lieferbeginn.yaml"
    yaml_path.write_text("process: {id: lieferbeginn, name: Lieferbeginn}\n", encoding="utf-8")
    return puml, yaml_path


def test_emit_bpmn_leaves_the_activity_diagram_viewer_untouched(tmp_path: pathlib.Path) -> None:
    puml, _ = _write_inputs(tmp_path)
    bpmn_dir = tmp_path / "bpmn"
    bpmn_dir.mkdir()
    (bpmn_dir / "lieferbeginn.html").write_text("activity diagram viewer", encoding="utf-8")

    emit_bpmn(puml, bpmn_dir)

    assert (bpmn_dir / "lieferbeginn.html").read_text(encoding="utf-8") == "activity diagram viewer"
    assert "new BpmnJS(" in (bpmn_dir / "lieferbeginn.bpmn.html").read_text(encoding="utf-8")


def test_the_bpmn_viewer_link_points_to_the_file_emit_bpmn_writes(tmp_path: pathlib.Path) -> None:
    puml, yaml_path = _write_inputs(tmp_path)
    bpmn_dir = tmp_path / "bpmn"
    emit_bpmn(puml, bpmn_dir)

    md = emit_markdown(yaml_path, tmp_path / "markdown", bpmn_dir=bpmn_dir).read_text(encoding="utf-8")

    (target,) = re.findall(r"\]\(\.\./\.\./bpmn/([^)]+)\)", md)
    assert "new BpmnJS(" in (bpmn_dir / target).read_text(encoding="utf-8")


def test_no_bpmn_viewer_link_for_the_activity_diagram_viewer(tmp_path: pathlib.Path) -> None:
    _, yaml_path = _write_inputs(tmp_path)
    bpmn_dir = tmp_path / "bpmn"
    bpmn_dir.mkdir()
    (bpmn_dir / "lieferbeginn.html").write_text("activity diagram viewer", encoding="utf-8")

    md = emit_markdown(yaml_path, tmp_path / "markdown", bpmn_dir=bpmn_dir).read_text(encoding="utf-8")

    assert "BPMN Viewer" not in md
