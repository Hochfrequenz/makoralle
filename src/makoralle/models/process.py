"""Pydantic models for MaKo processes (use cases, sequence diagrams, and steps)."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, model_validator

from makoralle.models.codeliste import Codeliste
from makoralle.models.ebd import DecisionTree
from makoralle.models.formatversion import Formatversion
from makoralle.models.pid import PIDMapping
from makoralle.models.source import SourceDocument
from makoralle.models.sparte import Sparte


class DeadlineRule(BaseModel):
    """Structured deadline derived from free-text Frist."""

    type: str  # "unverzüglich", "parallel", "none", "complex",
    # "terminiert" (fixed relative to an external anchor), "reference" (real but
    # irreducible — kept as a note, without a [REVIEW] flag).
    latest_time: str | None = None  # e.g. "07:00"
    business_days: int | None = None  # e.g. 1 for "1. WT"
    reference_step: int | None = None  # step number this deadline is relative to
    reference_event: str | None = None  # "ÜT" (Übertragungstag) or "ÜZ" (Übertragungszeitpunkt)
    direction: Literal["vor", "nach"] | None = None  # WT count before/after the anchor
    anchor: str | None = None  # external anchor when it is not a step ("Änderungstermin", "Zahlungsziel", …)
    recurring: bool = False  # "täglich …" recurring obligation
    #: How often, in the source's own word: "täglich" or "werktäglich". A bool cannot tell the
    #: two apart, and rendering both as "täglich" claims a weekend obligation the source does
    #: not impose — MaBiS's Netzgangzeitreihe says "Werktäglich für den Vortag bzw. Vortage bis
    #: 12:00 Uhr", and two shipped steps read it as a daily duty (makorele#101). Kept beside
    #: ``recurring`` rather than replacing it, so a dataset written before this field still
    #: parses; readers that only ask "is it recurring?" need no change.
    recurrence: str | None = None
    raw: str = ""  # original free-text deadline


#: What the pipeline writes for an endpoint it could not read: neither the step's action
#: text nor Vision named the actor (makorele p08 ``extract_roles_from_action``). It is a
#: placeholder, not a name — every consumer that reasons about actors already skips it,
#: but a serializer that draws a lifeline per actor has no such notion: naming it makes
#: the renderer place a lane called "?" that no participant list declares and that a
#: reader cannot tell from a real actor (makorele#78).
UNKNOWN_ENDPOINT = "?"


def is_known_actor(role: str | None) -> bool:
    """True if ``role`` names an actor rather than standing in for one we could not read.

    Lives beside the fields it judges, because it is a property of the model rather than
    of one output dialect: the WSD and the Mermaid serializer both need the same rule.

    ``"NB"`` is an actor; ``"?"`` and ``""`` are not.
    """
    return bool(role) and role != UNKNOWN_ENDPOINT


#: "ref Aufbereitung …" and "ref: Aktivierung …" — the source tables write the marker both
#: ways, and a check for "ref " alone missed the colon form.
REF_PREFIX = re.compile(r"^ref\b", re.I)

#: What to cut off a ref message to get the name of the referenced process: one or more
#: leading "ref" markers *with* the ":" / "." / whitespace that follows each ("ref: Aktivierung …"
#: -> "Aktivierung …", "ref. ref: X" -> "X"). Unlike :data:`REF_PREFIX`, which only *detects* a ref
#: box, this one is for stripping; stripping with ``REF_PREFIX`` left ": Aktivierung …" behind
#: (makoralle#131). ``ref_links`` resolves names with this same pattern, so the exporter and the
#: resolver agree on where the name starts. A bare "ref" (or "ref ") strips to "", which makrake
#: answers by drawing the ``subprocess_ref`` instead.
REF_MARKER_PREFIX = re.compile(r"^(ref(?:[:.\s]+|$))+", re.I)


def is_ref_step(message: str | None, subprocess_ref: str | None = None) -> bool:
    """True if the step is a reference to a subprocess rather than a message to an actor.

    Two markers say so and they do not always agree: the parsed ``subprocess_ref``, and a
    message that opens with "ref" as the source tables write it (with a space, a colon or a
    dot). Both serializers read this when deciding what an *unread* endpoint means — a ref's
    other end never named an actor, so it must not become a note about a missing
    counterpart in one output and a self-message in the other.

    The *shape* of a fully readable ref step is a separate question, and the two emitters
    **differ there by decision** (makoralle#36): WSD draws a self-message for the "ref " form only, Mermaid an arrow.
    Measured against the released corpus (v0.0.15), that
    difference is visible in exactly **one** step — `herstellung_einer_100_lf-zuordnung…`
    Nr. 9, `NB -> LFA`, "ref Abrechnungsdaten Bilanzkreisabrechnung", where WSD writes
    `NB->>NB` and Mermaid `NB->>+LFA`. Every other readable "ref " step already names the same
    party twice, so both emitters draw the same self-arrow.

    Mermaid's "Subprocess call" note is keyed on a parsed ``subprocess_ref`` rather than on the
    message (and drawn only when the step's two endpoints differ), so that one disagreeing step
    gets no note at all — its ``subprocess_ref`` is ``None``, while 114 of the 142 same-party
    ``"ref "`` steps do carry one.

    Both of those counts are over the space form — ``_has_ref_prefix`` in the WSD emitter, i.e.
    ``startswith("ref ")`` — and not over what this function accepts. Counting everything it accepts
    gives 119 of 151, and the extra nine are messages spelled ``ref:`` (eight) or ``ref.`` (one),
    *not* steps recognised through their ``subprocess_ref``: on the released corpus all **119** steps
    carrying one (127 occurrences — a file can print the same step more than once) also match
    :data:`REF_PREFIX`, so that arm of the ``or`` below adds nothing here. It stays because "the two
    markers do not always agree" is a claim about the parser rather than about this corpus, but
    nobody should expect a diff from touching it. Unifying the rule the other way —
    self-message for the colon form too — would reshape 7 arrows whose ref title names their
    receiver ("ref: Deaktivierung … vom BIKO an NB"), which is a decision about what the
    diagram should say rather than a cleanup, which makoralle#36 decided: the split stays — WSD
    draws the readable ``"ref "`` (space-prefix) form as a single-lifeline self-message, the
    colon/dot forms keep their sender→receiver arrows, and Mermaid keeps the arrow whenever both
    endpoints were read (whether or not the title spells the receiver out), plus its subprocess
    note when a ``subprocess_ref`` was parsed and the two endpoints differ.
    """
    return bool(subprocess_ref) or bool(REF_PREFIX.match((message or "").strip()))


class SDStep(BaseModel):
    """A single sequence-diagram step (one message from a sender to a receiver)."""

    nr: int
    sender: str
    receiver: str
    message: str
    format: str | None = None
    description: str = ""
    deadline: str | None = None
    deadline_rule: DeadlineRule | None = None
    ebd_ref: str | None = None
    subprocess_ref: str | None = None  # name of referenced subprocess
    # Where that name resolves, as ``ref_links.ref_target_id`` spells it: ``uc`` or ``uc__sd``.
    # None on a message step and on a ref no curated override or exact name match resolves.
    subprocess_ref_id: str | None = None
    pid_refs: list[int] = []  # linked Prüfidentifikatoren
    # UML message style. `line` is detected from the diagram (solid message /
    # dashed reply). `arrowhead` is derived structurally, not detected: open by
    # default, filled only on a synchronous-call request that immediately precedes
    # a dashed reply (see derive_arrowheads). Hence the open default here.
    line: Literal["solid", "dashed"] = "solid"
    arrowhead: Literal["filled", "open"] = "open"


class SDBranch(BaseModel):
    """One branch of a fragment. alt has >=2 branches; opt/loop/par have one."""

    condition: str | None = None
    step_nrs: list[int] = []
    fragments: list[SDFragment] = []


class SDFragment(BaseModel):
    """A combined fragment (alt/opt/loop/par) grouping one or more branches."""

    type: str  # "alt" | "opt" | "loop" | "par"
    label: str | None = None
    branches: list[SDBranch]


class SDBranchRef(BaseModel):
    """One level of a path to a branch: a fragment of the enclosing list, and one of its branches.

    Both are 0-based positions, in ``fragments`` and in ``SDFragment.branches``. Whether they exist is
    checked where the path is followed (:func:`follow_path`), which can name the note.
    """

    fragment: int
    branch: int


class SDNote(BaseModel):
    """A note annotation attached to one or more participants in a sequence diagram."""

    position: str  # "over" | "left" | "right"
    participants: list[str]
    text: str
    after_step: int | None = None
    branch_path: list[SDBranchRef] | None = None
    """The fragment branch the note stands in, at the top of it, as the path from the diagram's
    fragments down to that branch (:func:`branch_at`). It says what ``after_step`` cannot: that a
    note belongs to a branch without steps, such as an ``[else]`` in which nothing further happens.
    A note below a step of a branch needs no path, because the step already says which branch.

    A note has one anchor, so ``after_step`` and ``branch_path`` exclude each other; with neither, it
    is a note on the whole diagram. ``None`` by default, so that a note from a file written before
    this field re-emits byte-identically (the YAML is dumped with ``exclude_none``)."""

    @model_validator(mode="after")
    def _one_anchor(self) -> SDNote:
        if self.after_step is not None and self.branch_path is not None:
            raise ValueError(f"note {self.text!r} has both an after_step and a branch_path; it can have one anchor")
        return self


_Fragment = TypeVar("_Fragment")
_Branch = TypeVar("_Branch")


def follow_path(
    fragments: Sequence[_Fragment],
    path: Sequence[SDBranchRef],
    branches_of: Callable[[_Fragment], Sequence[_Branch]],
    fragments_of: Callable[[_Branch], Sequence[_Fragment]],
) -> _Branch:
    """:func:`branch_at` for any shape of fragments; the two callables read one level of it.

    Positions are checked against both ends: Python would count a negative one from the end of the
    list, and a reference can turn negative after it was validated.
    """
    branch: _Branch | None = None
    for depth, ref in enumerate(path):
        if not 0 <= ref.fragment < len(fragments):
            raise ValueError(f"branch_path[{depth}]: no fragment {ref.fragment}, there are {len(fragments)}")
        branches = branches_of(fragments[ref.fragment])
        if not 0 <= ref.branch < len(branches):
            raise ValueError(
                f"branch_path[{depth}]: no branch {ref.branch} in fragment {ref.fragment}, there are {len(branches)}"
            )
        branch = branches[ref.branch]
        fragments = fragments_of(branch)
    if branch is None:
        raise ValueError("branch_path is empty")
    return branch


def branch_at(fragments: list[SDFragment], path: list[SDBranchRef]) -> SDBranch:
    """The branch ``path`` leads to, starting at a diagram's top-level ``fragments``.

    Raises :class:`ValueError` if ``path`` is empty or names a fragment or branch that does not exist.
    """
    found: SDBranch = follow_path(fragments, path, lambda fragment: fragment.branches, lambda branch: branch.fragments)
    return found


class SequenceDiagram(BaseModel):
    """A sequence diagram: participants, ordered steps, fragments, and notes."""

    participants: list[str]
    steps: list[SDStep]
    fragments: list[SDFragment] = []
    notes: list[SDNote] = []

    @model_validator(mode="after")
    def _note_branches_exist(self) -> SequenceDiagram:
        for note in self.notes:
            if note.branch_path is not None:
                try:
                    branch_at(self.fragments, note.branch_path)
                except ValueError as e:
                    raise ValueError(f"note {note.text!r}: {e}") from e
        return self


class NamedSD(SequenceDiagram):
    """A sequence diagram with its identity within a Use Case."""

    slug: str = ""  # per-UC id, e.g. "vom_nb_verantwortlich_ausgehend"
    name: str | None = None  # switcher label, e.g. "vom NB (verantwortlich) ausgehend"
    source_heading: str | None = None


class UseCase(BaseModel):
    """The use-case description of a process (goal, roles, pre/postconditions)."""

    goal: str
    description: str
    roles: list[str]
    preconditions: list[str] = []
    triggers: list[str] = []
    postconditions_success: list[str] = []
    postconditions_failure: list[str] = []
    failure_cases: list[str] | None = None
    """The "Fehlerfälle" row (MMMA spells it "Fehlerfall"): what can go wrong, as opposed to
    ``postconditions_failure``, the state after it went wrong ("Nachbedingung im Fehlerfall").

    ``None``, not ``[]``, by default: the YAML is dumped with ``exclude_none``, so a use case read
    from a file written before this field re-emits byte-identically (the dataset's deserialization
    gate). ``None`` means "not extracted", ``[]`` "the source row is empty"."""
    additional_requirements: list[str] = []


class CrossReference(BaseModel):
    """A typed reference from one process to another related process."""

    id: str
    relation: str
    description: str = ""


class SourceDocuments(BaseModel):
    """The editions a process was derived from, one per kind of input.

    ``uc_sd`` is the process document the use case and its sequence diagrams were cut from,
    ``ebd``/``pid``/``ad`` the corpus documents whose records were linked in. Typed as editions
    since 0.0.23; the field was free text before and never populated (absent from every committed
    process YAML, null only in pipeline intermediates), so no reader loses anything.
    """

    uc_sd: SourceDocument | None = None
    ebd: SourceDocument | None = None
    pid: SourceDocument | None = None
    ad: SourceDocument | None = None


class Process(BaseModel):
    """A complete MaKo process: identity, use case, sequence diagrams, and cross-references."""

    id: str
    name: str
    source: str
    category: str
    # strom or gas, stamped by the parser from the bundle (Bundle.sparte_for). None outside a
    # bundle run, and in records written before 0.3.0.
    sparte: Sparte | None = None
    # The BDEW Formatversion this process was bundled for. None outside a bundle run.
    formatversion: Formatversion | None = None
    use_case: UseCase | None = None
    sequence_diagram: SequenceDiagram | None = None
    diagrams: list[NamedSD] = []
    decision_trees: list[DecisionTree] = []
    codelisten: list[Codeliste] = []
    pid_mappings: list[PIDMapping] = []
    activity_diagram: dict[str, Any] | None = None
    related_processes: list[CrossReference] = []
    source_documents: SourceDocuments | None = None

    @model_validator(mode="after")
    def _primary_sd(self) -> Process:
        if self.diagrams and self.sequence_diagram is None:
            d = self.diagrams[0]
            self.sequence_diagram = SequenceDiagram(
                participants=d.participants, steps=d.steps, fragments=d.fragments, notes=d.notes
            )
        return self
