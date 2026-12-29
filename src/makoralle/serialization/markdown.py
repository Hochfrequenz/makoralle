"""Render process YAML into MkDocs-flavoured Markdown (with Mermaid diagrams)."""

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from makoralle.config import ahb_pid_url
from makoralle.ebd_clusters import cluster_to_kind, extract_cluster
from makoralle.models.process import REF_PREFIX, DeadlineRule, is_known_actor, is_ref_step
from makoralle.notation import deadline_tag
from makoralle.serialization.wsd import _unverzueglich_sentence_beyond_the_tag, span_of_lanes

logger = logging.getLogger(__name__)


def _escape_mermaid(text: str) -> str:
    r"""Escape special characters for Mermaid node labels.

    Quotes and newlines only. It deliberately does **not** rejoin hyphenated line breaks.

    This used to carry ``re.sub(r"(\w)- (\w)", r"\1\2", text)``, meant for a PDF line break
    ("verbrau- chende"). A regex cannot tell that from a German *Ergänzungsstrich*, so it shipped
    "Arbeits- und Leistungswerte" as "Arbeitsund" (makoralle#50).

    Every call site here is EBD text, and that text arrives already de-hyphenated: ``makorele``'s
    ``p09_parse_ebd`` runs ``dehyphenate`` over every check and hint it flattens (``_flatten``,
    makorele#203), so the decision trees p12 builds carry their line breaks already resolved
    against an adjudicated table. Re-deciding that here can only degrade it -- and the
    measurements agree:

    * the p09 EBD source carries nothing this rule could fix: none of the 18240 strings in dataset
      v0.0.36's ``FV2604/pipeline/09_ebds`` contains a newline, so the artifact can only ever appear
      already flattened -- and all 37 ``\w- \w`` hits there are suspension hyphens;
    * the rule only ever did damage: rendering all 196 FV2604 processes drove it 134 times over
      7 distinct hyphen pairs (from 8 distinct source strings), 7 of 7 wrong, 0 true positives --
      and the same 134 in FV2510 and FV2610;
    * the narrower rule proposed in makoralle#50 (exempt connectives, keep a hyphen before a
      capital) rewrites **0** occurrences on all three bundles, so it is deletion plus a rule that
      can only mis-fire on unseen input.

    ``makorele.pipeline.wrapped_text`` records, in the module comment above ``CONNECTIVES``, that
    the last two attempts at deciding this with a regex -- the bare one above, and a lowercase-only
    lookaround -- each shipped mangled German. ``makorele.pipeline.hyphenation`` resolves it
    properly, against an adjudicated table of 916 breaks.
    """
    text = text.replace('"', "'")
    text = text.replace("\n", " ")
    return text.strip()


def _wrap_text(text: str, max_len: int = 80) -> str:
    """Wrap text for Mermaid node labels using <br/> for line breaks."""
    text = _escape_mermaid(text)
    if len(text) <= max_len:
        return text
    words = text.split()
    lines = []
    current = ""
    for word in words:
        if current and len(current) + 1 + len(word) > max_len:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}" if current else word
    if current:
        lines.append(current)
    return "<br/>".join(lines)


#: The fill/stroke of each outcome class, from the company palette's *semantic* tokens
#: (``companystylesheet/css/hochfrequenz.css``) rather than from raw red and green. The colours
#: carry the decision, so they cannot be mapped to the brand lila the way the sequence diagrams
#: were (makorele#38); what they can be mapped to is the palette's own positive/negative/neutral
#: family, which exists for exactly this (makoralle#23).
#:
#: The stroke is the *dark* token of each family, not the base one. Measured contrast against the
#: light fill, base vs dark: accept 1.94 vs 4.87, reject 1.42 vs 5.79, info 1.31 vs 5.91 — the base
#: token would have left `accept` exactly as invisible as the raw `#ccffcc/#00cc00` pair it
#: replaces (1.94) and made `reject` worse than the `#ffcccc/#cc0000` it replaces (4.14 -> 1.42).
#: Every class is more legible than what it replaces, and the three hued ones are legible to the
#: same degree (4.87 / 5.79 / 5.91). `unknown` is not, deliberately — see below.
#:
#: `unknown` is the exception on purpose: the palette's neutral grey with the soft-black ink, so
#: that an outcome the source did not classify reads as *outlined but uncoloured* rather than as a
#: fourth outcome. No hue is available for "no answer".
OUTCOME_STYLES = {
    # --color-negative-light / --color-negative-dark
    "reject": "fill:#ffaaac,stroke:#6d292b",
    # --color-positive-light / --color-positive-dark
    "accept": "fill:#b9cf85,stroke:#44541f",
    # --color-neutral-light / --color-neutral-dark: the source states an outcome that is neither
    # an approval nor a rejection, and the gelb family is what annotates elsewhere in this corpus
    "info": "fill:#ffd495,stroke:#68491a",
    # --neutral-grau / --weiches-schwarz: the source classifies nothing
    "unknown": "fill:#e7e6e5,stroke:#25141d",
}

#: mermaid class per outcome kind. The kinds come from `ebd_clusters`, i.e. from the
#: EBD PDF's own `Cluster:` prefix — the only authority on what an answer code means.
_OUTCOME_CLASS = {"rejection": "reject", "approval": "accept", "info": "info", "unknown": "unknown"}


def _outcome_cluster(cluster: str | None, hint: str | None) -> str | None:
    """The branch's cluster: the resolved field, else the `Cluster:` prefix of its hint.

    p09 does not always lift the prefix into `if_*_cluster` — in the committed EBD data
    only 91 branches have the field while **1110** carry the prefix in the hint alone.
    """
    if cluster and cluster.strip():
        return cluster.strip()
    extracted, _ = extract_cluster(hint)
    return extracted


def _outcome_kind(cluster: str | None, result: str | None) -> str:
    """Classify a branch's outcome: `rejection`, `approval`, `info` or `unknown`.

    Only the cluster classifies (see :func:`_outcome_cluster`); `result` is accepted as
    an argument so callers cannot mistake it for one. Without a cluster the answer is
    `unknown` — grey — never an approval and never a rejection.

    That split is not a judgement call, it is measured against
    Hochfrequenz/machine-readable_entscheidungsbaumdiagramme, where every EBD is verified
    from an independent source (ebdamame + rebdhuhn). Over the 1437 answer codes shared
    with that repo (FV2604 and FV2610 agree):

    ==========================================  ==============
    rule                                        agreement
    ==========================================  ==============
    the result text, by substring ("ablehnung")  822/1407 58.4 %
    cluster, falling back to the result text    1030/1407 73.2 %
    **cluster only, else unknown**             1304/1407 92.7 %
    ==========================================  ==============

    The fallback is what costs the 19 points: the result text carries the same constant
    for every code of an EBD, so it invents a rejection for 372 codes the verified data
    classifies as unknown. Per kind, the current rule classifies every verified approval
    (92/92) and every verified rejection (822/822) exactly; the residue is 98 codes where
    this pipeline has a cluster the verified corpus does not, plus 5 info/unknown
    crossings.
    """
    del result  # deliberately unused: it does not classify anything
    if cluster and cluster.strip():
        return cluster_to_kind(cluster.strip())
    return "unknown"


def _outcome_class(cluster: str | None, result: str | None) -> str:
    """The mermaid class for a branch's outcome — see :func:`_outcome_kind`."""
    return _OUTCOME_CLASS[_outcome_kind(cluster, result)]


def _outcome_label(code: str, cluster: str | None, result: str | None) -> str:
    """`A01: Zustimmung` — the code plus whatever names the outcome, or the bare code.

    The cluster names it first, so a branch the EBD did classify does not degrade to a
    bare answer code. The result text is still allowed to *name* an outcome even though
    it may not *classify* one (see :func:`_outcome_kind`): a possibly-stale name is
    better than none, whereas a wrong colour asserts something the source did not say.
    """
    for value in (cluster, result):
        if value and value.strip():
            return f"{code}: {value.strip()}"
    return code


def _render_ebd_flowchart(dt: dict[str, Any]) -> list[str]:
    """Render an EBD decision tree as a Mermaid flowchart with full text."""
    steps = dt.get("steps", [])
    if not steps:
        return []

    lines = ["```mermaid", "flowchart TD"]
    lines.extend(f"    classDef {name} {style}" for name, style in OUTCOME_STYLES.items())
    lines.append("")

    for step in steps:
        nr = step["nr"]
        check = _wrap_text(step.get("check", ""))
        lines.append(f'    s{nr}{{{{"{nr}. {check}"}}}}')
        lines.extend(_flowchart_branch(step, "if_yes", "ja", "ry"))
        lines.extend(_flowchart_branch(step, "if_no", "nein", "rn"))
        if isinstance(step.get("next"), int):
            lines.append(f"    s{nr} --> s{step['next']}")

    lines.append("```")
    return lines


def _flowchart_branch(step: dict[str, Any], branch: str, label: str, node: str) -> list[str]:
    """One branch of a flowchart step: an edge to another step, or an outcome leaf.

    A leaf is drawn for a coded branch and for a branch whose only outcome is its ``*_result`` --
    ``ja → Ende``, which the document prints without a code (165 cells in EBD und Codelisten 4.1).
    A branch with neither draws nothing: the source does not say where it leads.
    """
    nr = step["nr"]
    target = step.get(branch)
    if target and isinstance(target, int):
        return [f"    s{nr} -->|{label}| s{target}"]
    code = step.get(f"{branch}_code")
    result = step.get(f"{branch}_result", "")
    cluster = _outcome_cluster(step.get(f"{branch}_cluster"), step.get(f"{branch}_hint"))
    if code:
        text = _outcome_label(code, cluster, result)
    elif result and result.strip():
        text = result.strip()
    else:
        return []
    return [
        f'    s{nr} -->|{label}| {node}{nr}["{_escape_mermaid(text)}"]',
        f"    {node}{nr}:::{_outcome_class(cluster, result)}",
    ]


def _render_ebd_steps(dt: dict[str, Any]) -> list[str]:
    """Render EBD decision steps as a collapsible detail list with full text."""
    steps = dt.get("steps", [])
    if not steps:
        return []

    lines = ['??? abstract "Decision Steps"']
    for step in steps:
        nr = step["nr"]
        check = _escape_mermaid(step.get("check", ""))
        lines.append(f"    - **Step {nr}:** {check}")
        lines.extend(_steps_branch(step, "if_yes", "\u2713"))
        lines.extend(_steps_branch(step, "if_no", "\u2717"))
        if isinstance(step.get("next"), int):
            hint = f" {_escape_mermaid(step['next_hint'])}" if step.get("next_hint") else ""
            lines.append(f"        - \u2192 Step {step['next']}{hint}")

    return lines


def _steps_branch(step: dict[str, Any], branch: str, mark: str) -> list[str]:
    """One branch of a step in the detail list; the same three cases as :func:`_flowchart_branch`."""
    target = step.get(branch)
    if target and isinstance(target, int):
        hint = f" {_escape_mermaid(step[f'{branch}_hint'])}" if step.get(f"{branch}_hint") else ""
        return [_with_sunset(f"        - {mark} \u2192 Step {target}{hint}", step, branch)]
    code = step.get(f"{branch}_code")
    hint = _escape_mermaid(step.get(f"{branch}_hint", ""))
    result = step.get(f"{branch}_result", "")
    if code:
        line = f"        - {mark} \u2192 {code} {hint}" if hint else f"        - {mark} \u2192 {code} {result}"
        return [_with_sunset(line, step, branch)]
    if result and result.strip():
        leaf = f"        - {mark} \u2192 {result.strip()}"
        return [_with_sunset(f"{leaf} {hint}" if hint else leaf, step, branch)]
    return []


def _with_sunset(line: str, step: dict[str, Any], branch: str) -> str:
    """``line``, ended by the branch's sunset in the document's own words when it has one.

    The parser takes "Nutzungsm\u00f6glichkeit Ende: \u2026" out of the Hinweis into ``*_sunset`` (an ISO
    local date-time or ``offen``), so the step list says it again here or loses it (#76). A
    line without a sunset is returned untouched, trailing space and all. A branch with no
    outcome draws no line at all (see :func:`_steps_branch`), so a sunset on one is not shown;
    EBD 4.1 has no such branch.
    """
    sunset = step.get(f"{branch}_sunset")
    return f"{line.rstrip()} (Nutzungsm\u00f6glichkeit Ende: {sunset})" if sunset else line


def _render_ebd_stub(dt: dict[str, Any]) -> list[str]:
    """What stands in for the tree of an ``E_`` id that has none (see :data:`~makoralle.models.ebd.TreeKind`).

    Nothing for a real tree. Otherwise the kind, the section's own sentence verbatim, and whatever
    it points at: the tree to use instead, or the code lists that make the decision.
    """
    kind = dt.get("kind", "tree")
    if kind == "tree":
        return []
    line = f"**No decision tree** (`{kind}`)"
    if dt.get("note"):
        # Verbatim, on one line: this is markdown text, not a mermaid label, so it needs none of
        # _escape_mermaid's quote swapping. (This bypass predates #50, when _escape_mermaid would
        # also have glued "Strom- und Gas" shut; that rule is gone, but the bypass is still right.)
        line += f": {' '.join(dt['note'].split())}"
    if dt.get("use_ebd"):
        line += f" \u2192 {dt['use_ebd']}"
    if dt.get("codelisten"):
        line += f" Codelisten: {', '.join(dt['codelisten'])}"
    return [line]


def _pid_table(sd: dict[str, Any], formatversion: str | None = None) -> list[str]:
    """Per-step Prüfidentifikatoren, each linked to its AHB table page (pinned to ``formatversion`` when set)."""
    rows = []
    for s in sd.get("steps", []):
        pids = s.get("pid_refs") or []
        if not pids:
            continue
        links = ", ".join(f"[{p}]({ahb_pid_url(p, formatversion)})" for p in pids)
        msg = (s.get("message") or "").replace("|", r"\|")
        rows.append(f"| {s.get('nr')} | {msg} | {s.get('format') or ''} | {links} |")
    if not rows:
        return []
    return [
        "**Prüfidentifikatoren:**",
        "",
        "| Schritt | Nachricht | Format | Prüfidentifikator |",
        "|---|---|---|---|",
        *rows,
        "",
    ]


def _renders_as_unplaceable_note(step: dict[str, Any], participants: list[str]) -> bool:
    """Whether this step is drawn as a "(!) … ungelesen" note rather than as an arrow."""
    sender, receiver = step.get("sender", ""), step.get("receiver", "")
    if is_known_actor(sender) and is_known_actor(receiver):
        return False
    anchor = next((role for role in (sender, receiver) if is_known_actor(role)), None)
    if is_ref_step(step.get("message"), step.get("subprocess_ref")) and anchor:
        return False  # stays a self-message on the lifeline it names
    return bool(anchor) or any(is_known_actor(p) for p in participants)


def _deadline_legend(sd: dict[str, Any]) -> list[str]:
    """A short vocabulary legend for the deadline tags/notes rendered on the SD
    image. Only the marker kinds actually present on this diagram are listed:
    inline tags (unverzüglich/parallel/terminiert), an (i) reference note, and/or
    a [REVIEW] note for a still-unstructured complex Frist."""
    steps = sd.get("steps", [])
    participants = sd.get("participants", [])
    types = {(s.get("deadline_rule") or {}).get("type") for s in steps}
    # Gated on the tags this diagram actually RENDERS, not on the rule types it holds. Keying on
    # the type listed every form of a family as soon as one member appeared: over the 231
    # `diagrams[]` entries at v0.0.20, `main` emits 704 tag lines of which 522 are stale on 146
    # processes (and 160 tags its own legend never defines), and
    # `abmeldung_einer_marktlokation_aus_dem_modell_2_durch_den_nb_lpb`, whose only Frist renders
    # `{u}`, got every `{u …}` line there is. Deriving the legend from `deadline_tag` cannot
    # drift from the arrows, because it is the function that drew them.
    rules = [DeadlineRule.model_validate(s["deadline_rule"]) for s in steps if s.get("deadline_rule")]
    tags = {deadline_tag(rule) for rule in rules}
    tags.discard("")
    has_tags = bool(tags)
    # Matched MARKER BY MARKER, not against the whole tag. A tag composes: `{u #2 täglich}` states
    # an immediacy anchor and a recurrence, `{u täglich ≤2WT nach ÜZ#3}` a recurrence and a bound.
    # A `fullmatch` on the whole string defines only whichever entry happens to match end to end,
    # so those two lost their step and their bound respectively — the same "marker on the diagram
    # that nothing explains" this block exists to prevent, one level in.
    unverzueglich = {tag for tag in tags if tag.startswith("{u")}
    parallel = {tag for tag in tags if tag.startswith("{∥")}
    terminiert = tags - unverzueglich - parallel

    def marks(group: set[str], pattern: str) -> bool:
        return any(re.search(pattern, tag) for tag in group)

    # Since makorele#101 a bare-tagged `unverzüglich` whose sentence says more also renders as an
    # unflagged `(i)` note, so keying this entry on the `reference` type alone would leave 107 of
    # the 228 shipped diagrams showing an `(i)` marker the legend does not define — the same
    # failure the `(!)` comment below records.
    has_reference = "reference" in types or any(_unverzueglich_sentence_beyond_the_tag(rule) for rule in rules)
    has_complex = "complex" in types
    # The same "(!)" marker now also flags a step whose endpoint could not be read
    # (makorele#78), and that step need not carry a deadline at all — without this the
    # legend either omits the marker the diagram shows or defines it as a Frist it is not.
    # Only steps that actually render as a note: a "ref" with an unread endpoint stays a
    # self-message (its other end never named an actor), and a step with no lane at all is
    # dropped. Without that exclusion the legend announced a marker the diagram does not
    # show -- live on reklamation_von_werten_beim_msb's primary SD, whose three unread
    # endpoints are all refs (a later SD of the same process does draw such a note). The
    # block is rendered for the WSD-SVG page too, not just the Mermaid fallback, so a false
    # entry was not confined to one output.
    has_unread_endpoint = any(_renders_as_unplaceable_note(step, participants) for step in steps)
    if not (has_tags or has_reference or has_complex or has_unread_endpoint):
        return []
    lines = ["**Fristen (Legende der Diagramm-Markierungen):**", ""]
    if "{u}" in tags:
        lines.append("- `{u}` — unverzüglich")
    # The immediacy anchor leads the tag, directly after the `u`; a `#N` later in the string
    # belongs to the bound instead (`{u ≤2WT nach ÜT#1}`), which the next entry describes.
    # `{u #N}` without an event is live: `verpflichtung_gmsb` nr 4 ("Unmittelbar nach Nr. 3.").
    if marks(unverzueglich, r"^\{u (ÜZ|ÜT)?#[\d/]+"):
        lines.append("- `{u #N}` / `{u ÜZ#N}` — unverzüglich nach (dem ÜZ/ÜT von) Schritt N")
    # Since makoralle#59 the `u` always leads an `unverzüglich` tag and a `≤` marks the bound, so
    # the old "`{≤HH:MM nWT ÜZ#N}`" entry named a form the diagrams no longer show — and it
    # defined the bound as if it were the obligation, the defect #59 fixed on the arrows.
    # Not anchored on the `≤`: a clock may sit between them (`{u ≤07:00 1WT nach ÜT#1}`), and a
    # Werktage count appears nowhere else in a tag.
    if marks(unverzueglich, r"\b\d+(WT|KT|h)\b"):
        lines.append(
            "- `{u ≤nWT vor|nach ÜZ#N}` — unverzüglich, spätestens n Werktage vor/nach dem ÜZ/ÜT von Schritt N"
        )
    if marks(unverzueglich, r"≤\d\d:\d\d"):
        lines.append(
            "- `{u ≤HH:MM nWT nach ÜZ#N}` — unverzüglich, spätestens um HH:MM; steht eine nWT-Angabe "
            "dabei, gilt die Uhrzeit für den errechneten Tag"
        )
    # Spelled out rather than glossed as "wiederkehrend", because `_terminiert_core`'s own comment
    # is right that the two are different claims: werktäglich excludes Saturdays and Sundays.
    if marks(unverzueglich, r"\b(täglich|werktäglich)\b"):
        lines.append(
            "- `{u täglich …}` / `{u werktäglich …}` — unverzüglich, und die Pflicht wiederholt sich "
            "täglich bzw. werktäglich (werktäglich ohne Sa/So)"
        )
    # `{∥}` ships where the source names no single step — `beendigung_einer_konfiguration_vom_msb`
    # nr 3, "Parallel zu Nr. 1 oder 2.", whose disjunction the flat rule cannot hold.
    if "{∥}" in tags:
        lines.append("- `{∥}` — parallel zu einem der genannten Schritte")
    if marks(parallel, r"^\{∥#[\d/]+\}$"):
        lines.append("- `{∥#N}` — parallel zu Schritt N")
    if marks(terminiert, r"\b\d+(WT|KT|h)\b"):
        lines.append(
            "- `{≤nWT vor|nach Anker}` — terminierte Frist, n Werktage vor/nach einem Termin "
            "(z. B. Zahlungsziel, Änderungstermin); der Anker kann auch ein Schritt sein (`≤nWT nach #N`)"
        )
    # Anchored on the opening brace: a recurring tag carries a clock too (`{täglich ≤14:00}`), and
    # its own entry already explains it, so matching the clock anywhere put this line on all five
    # recurring diagrams for a form none of them draws.
    if marks(terminiert, r"^\{≤\d\d:\d\d"):
        lines.append("- `{≤HH:MM Anker}` — spätestens um HH:MM")
    # On the 906 `diagrams[]` basis at v0.0.20, 5 rows ship the bare-anchor form (all
    # `{≤Zahlungsziel}`) and 6 a recurring one, and the legend defined neither —
    # `übermittlung_der_täglichen_ausfallarbeitsüberführungszeitreihe` nr 1 ships `{täglich ≤14:00}`
    # on its shipped .wsd today. "Not a digit after the ≤" is what separates a named Termin from a
    # Werktage count or a clock, and reads as the one rule it is.
    if marks(terminiert, r"^\{≤[^\d≤]"):
        lines.append("- `{≤Anker}` — spätestens zu einem Termin ohne Fristangabe (z. B. `{≤Zahlungsziel}`)")
    if marks(terminiert, r"^\{(täglich|werktäglich)\b"):
        lines.append(
            "- `{täglich ≤HH:MM}` / `{werktäglich ≤HH:MM}` — wiederkehrende Frist, täglich bzw. "
            "werktäglich bis spätestens HH:MM (werktäglich ohne Sa/So)"
        )
    # The bare word, still reachable but by ONE route now: a `terminiert` rule whose only
    # structured content is the subject event ("spätester ÜT ist …", with no date at all).
    # Since makoralle#65 `deadline_tag` follows the lift rather than the flat type, so a rule
    # holding nothing structured lifts to `complex` and draws no tag — where it used to draw
    # this word from a type the structure had already erased, which gave one structure two
    # tags. makrake renders the same word for the same shape (`schedule_tag`'s last arm),
    # which is why the entry stays and the shape sits in the notation matrix.
    if "{terminiert}" in tags:
        lines.append("- `{terminiert}` — terminierte Frist, im Klartext in der Notiz")
    # No entry for `tag_of`'s `{… ; …}` conditional form on purpose: `deadline_tag` cannot
    # produce one, because `deadline_from_rule` always yields exactly one alternative. An entry
    # here would be unreachable and untestable, so it belongs in the makoralle#57 step 3 change
    # that makes the parser fill a second alternative — beside the tests that can then reach it.
    if has_reference:
        lines.append(
            # Since makoralle#59 an `(i)` note also carries the *outer bound* of an
            # `unverzüglich` Frist whose structured fields describe the immediacy anchor
            # instead — 27 rows at dataset v0.0.20, e.g.
            # `abrechnung_einer_für_den_esa_erbrachten_leistung` nr 2, whose "jedoch spätester
            # ÜT ist der 4. WT vor dem Zahlungsziel" exists only in this note. Naming the note
            # as only "das Ereignis, auf das sich `{u}` bezieht" would send a reader who needs
            # the bound past the one place it is written.
            "- `(i) …` (Notiz) — Frist im Klartext: Verweis auf eine Tabelle / ein SD / den "
            "Rahmenvertrag, eine Bedingung, das Ereignis, auf das sich `{u}` bezieht, oder "
            "die spätere Frist, die `{u}` begrenzt"
        )
    if has_complex:
        lines.append("- `(!) … [REVIEW]` (Notiz) — komplexe Frist, noch nicht strukturiert geparst")
    if has_unread_endpoint:
        lines.append("- `(!) … ungelesen` (Notiz) — Schritt mit unlesbarem Endpunkt, als Notiz statt als Pfeil")
    lines.append("")
    return lines


def _render_sequence_diagram(sd: dict[str, Any]) -> list[str]:  # pylint: disable=too-many-locals
    """Render a Mermaid sequence diagram with full message text."""
    steps = sd.get("steps", [])
    participants = sd.get("participants", [])
    if not steps:
        return []

    lines = ["```mermaid", "sequenceDiagram"]
    # Same rule as emit_wsd: the "?" placeholder is not an actor, and naming it makes
    # Mermaid draw a nameless lifeline beside the real ones (makorele#78).
    known_lanes = [p for p in participants if is_known_actor(p)]
    for p in known_lanes:
        lines.append(f"    participant {p}")

    for step in steps:
        nr = step.get("nr", "")
        sender = step.get("sender", "")
        receiver = step.get("receiver", "")
        message = step.get("message", "")
        fmt = step.get("format", "")
        subprocess_ref = step.get("subprocess_ref", "")
        pids = step.get("pid_refs", [])

        # Build message label
        is_ref = is_ref_step(message, subprocess_ref)
        stripped_message = (message or "").strip()
        # The source tables already write "ref …" in most of the corpus (244 steps of the
        # shipped dataset carry both markers), and prefixing those again produced
        # "7. ref ref Stammdatenänderung …" on every one of them.
        needs_prefix = bool(subprocess_ref) and not REF_PREFIX.match(stripped_message)
        label = f"{nr}. ref {stripped_message}" if needs_prefix else f"{nr}. {stripped_message}"
        # Keyed on subprocess_ref, not on is_ref_step: a parsed subprocess call has never
        # carried its format and PIDs in the label, while a step that merely *writes*
        # "ref …" always has. Keying the omission on the message would drop them the first
        # time the pipeline attaches a PID to such a step — invisible in today's corpus,
        # where none of the 91 prefix-only refs carries one.
        if not subprocess_ref:
            if fmt:
                label += f" [{fmt}]"
            if pids:
                pid_str = ",".join(str(p) for p in pids)
                label += f" (PID:{pid_str})"

        # Mermaid expresses the dashed/solid shaft (-->> vs ->>); the open-vs-filled
        # head distinction has no clean Mermaid equivalent, so it is not carried here.
        arrow = "-->>" if step.get("line") == "dashed" else "->>"

        anchor = next((role for role in (sender, receiver) if is_known_actor(role)), None)
        if is_known_actor(sender) and is_known_actor(receiver):
            lines.append(f"    {sender}{arrow}+{receiver}: {label}")
            if subprocess_ref and sender != receiver:
                lines.append(f"    Note right of {receiver}: Subprocess call")
        elif is_ref and anchor:
            # A "ref" is a subprocess box on one lifeline, so its other endpoint never
            # named an actor: it stays the self-message the .wsd emitter draws, rather
            # than becoming a note that reports a missing counterpart it never had.
            lines.append(f"    {anchor}{arrow}+{anchor}: {label}")
        elif anchor:
            # An endpoint the pipeline could not read: say the step and leave the other
            # side open, rather than drawing an arrow to a lane that stands for
            # "unknown". The .wsd rendering does the same, with a [REVIEW] flag the
            # webapp's worklist picks up; this document has no such worklist, so the
            # marker is plain text. Which side is missing is left unsaid on purpose —
            # see _unknown_endpoint_note in the .wsd emitter.
            lines.append(f"    Note over {anchor}: (!) {label} — Gegenstelle ungelesen")
        elif known_lanes:
            # Neither endpoint known: span the outermost lanes. Note over takes at most
            # two actors in Mermaid's grammar (actor_pair), so naming every lane would
            # break the whole diagram, not just this line.
            lines.append(f"    Note over {span_of_lanes(known_lanes)}: (!) {label} — beide Endpunkte ungelesen")
        else:
            logger.warning("dropping step %s from the Mermaid diagram: no lane is known", nr)

    lines.append("```")
    return lines


def _render_sd_table(sd: dict[str, Any]) -> list[str]:
    """Render sequence diagram step details as a collapsible table."""
    steps = sd.get("steps", [])
    if not steps:
        return []

    lines = ['??? abstract "Step Details"', ""]
    lines.append("    | Nr | From | To | Message | Format | Type | PIDs | Deadline |")
    lines.append("    |---|---|---|---|---|---|---|---|")
    for step in steps:
        nr = step.get("nr", "")
        sender = step.get("sender", "")
        receiver = step.get("receiver", "")
        message = step.get("message", "")
        fmt = step.get("format", "")
        subprocess_ref = step.get("subprocess_ref", "")
        pids = step.get("pid_refs", [])
        deadline = step.get("deadline", "")

        if subprocess_ref:
            message = f"\u21aa {message}"
            deadline = "\u2014"

        if isinstance(deadline, str):
            deadline = deadline.replace("\n", " ").replace("|", "\\|")

        pid_str = ",".join(str(p) for p in pids) if pids else ""

        lines.append(
            f"    | {nr} | {sender} | {receiver} | {message} | "
            f"{fmt} | {'subprocess_ref' if subprocess_ref else ''} | {pid_str} | {deadline} |"
        )

    return lines


def yaml_to_markdown(  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
    yaml_content: str, has_bpmn: bool = False, has_sequence: bool = False
) -> str:
    """Convert YAML process data to full enhanced markdown."""
    data = yaml.safe_load(yaml_content)
    lines = []

    proc = data.get("process", {})
    lines.append(f"# {proc.get('name', 'Unknown Process')}")
    lines.append("")
    lines.append(f"**Source:** {proc.get('source', '')}")
    lines.append("")

    # Use Case section with admonitions
    uc = data.get("use_case")
    if uc:
        lines.append("## Use Case")
        lines.append("")
        lines.append(f"**Goal:** {uc.get('goal', '')}")
        lines.append("")
        if uc.get("description"):
            lines.append(uc["description"])
            lines.append("")
        if uc.get("roles"):
            lines.append(f"**Roles:** {', '.join(uc['roles'])}")
            lines.append("")
        if uc.get("preconditions"):
            lines.append('??? info "Preconditions"')
            for p in uc["preconditions"]:
                lines.append(f"    - {p}")
            lines.append("")
        if uc.get("triggers"):
            lines.append('??? tip "Triggers"')
            for t in uc["triggers"]:
                lines.append(f"    - {t}")
            lines.append("")
        if uc.get("postconditions_success"):
            lines.append('??? success "Success"')
            for p in uc["postconditions_success"]:
                lines.append(f"    - {p}")
            lines.append("")
        if uc.get("postconditions_failure"):
            lines.append('??? failure "Failure"')
            for p in uc["postconditions_failure"]:
                lines.append(f"    - {p}")
            lines.append("")
        if uc.get("failure_cases"):
            lines.append('??? failure "Failure cases"')
            for p in uc["failure_cases"]:
                lines.append(f"    - {p}")
            lines.append("")
        if uc.get("additional_requirements"):
            lines.append('??? note "Additional Requirements"')
            for r in uc["additional_requirements"]:
                lines.append(f"    - {r}")
            lines.append("")

    # Sequence Diagram section
    sd = data.get("sequence_diagram")
    if sd and sd.get("steps"):
        lines.append("## Sequence Diagram")
        lines.append("")
        if has_sequence:
            # Faithful websequencediagrams render (fragments, refs, source actor
            # order, step numbers). Embedded inline + interactive pan/zoom viewer.
            process_id = proc.get("id", "")
            # The embedded image links to the interactive viewer (pan/zoom + clickable PIDs).
            lines.append(
                f"[![Sequence Diagram: {proc.get('name', '')}](../../sequence/{process_id}.svg)]"
                f"(../../sequence/{process_id}.html)"
            )
            lines.append("")
            lines.append(f"[Open interactive sequence diagram](../../sequence/{process_id}.html){{ .md-button }}")
            lines.append("")
        else:
            lines.extend(_render_sequence_diagram(sd))  # Mermaid fallback
            lines.append("")
        lines.extend(_deadline_legend(sd))
        lines.extend(_pid_table(sd, proc.get("formatversion")))  # per-step Prüfidentifikatoren → AHB links
        lines.extend(_render_sd_table(sd))
        lines.append("")

    # Decision Trees (EBD) section
    dts = data.get("decision_trees", [])
    if dts:
        lines.append("## Decision Trees (EBD)")
        lines.append("")
        for dt in dts:
            ebd_id = dt.get("id", "")
            ebd_name = _escape_mermaid(dt.get("name", ""))
            role = dt.get("role", "")
            step_count = len(dt.get("steps", []))

            lines.append(f"### {ebd_id} \u2014 {ebd_name}")
            lines.append("")
            lines.append(f"**Role:** {role} | **Steps:** {step_count}")
            lines.append("")

            stub = _render_ebd_stub(dt)
            if stub:
                lines.extend(stub)
                lines.append("")

            flowchart = _render_ebd_flowchart(dt)
            if flowchart:
                lines.extend(flowchart)
                lines.append("")

            step_details = _render_ebd_steps(dt)
            if step_details:
                lines.extend(step_details)
                lines.append("")

    # PID Mappings section
    pids = data.get("pid_mappings", [])
    if pids:
        lines.append("## Prüfidentifikatoren (PID)")
        lines.append("")
        lines.append("| PID | Anwendungsfall | Von | An | AHB | Weg |")
        lines.append("|---|---|---|---|---|---|")
        for pid in pids:
            lines.append(
                f"| {pid.get('prüfidentifikator', '')} | "
                f"{pid.get('anwendungsfall', '')} | "
                f"{pid.get('kommunikation_von', '')} | "
                f"{pid.get('kommunikation_an', '')} | "
                f"{pid.get('ahb', '')} | "
                f"{pid.get('übertragungsweg', '')} |"
            )
        lines.append("")

    # Activity Diagram / BPMN link
    if has_bpmn:
        process_id = proc.get("id", "")
        lines.append("## Activity Diagram")
        lines.append("")
        lines.append(
            f"[Open BPMN Viewer (interactive)](../../bpmn/{process_id}.bpmn.html){{ .md-button .md-button--primary }}"
        )
        lines.append("")

    return "\n".join(lines)


def emit_markdown(
    yaml_path: Path, output_dir: Path, bpmn_dir: Path | None = None, sequence_dir: Path | None = None
) -> Path:
    """Emit a markdown file from a YAML process definition.

    Args:
        yaml_path: Path to the YAML file
        output_dir: Directory to write the markdown file
        bpmn_dir: Optional path to BPMN directory to check for viewer files
        sequence_dir: Optional path to the rendered sequence-diagram SVG directory
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    yaml_content = yaml_path.read_text(encoding="utf-8")

    # Check if BPMN / sequence-diagram viewers exist for this process
    process_id = yaml_path.stem
    has_bpmn = False
    if bpmn_dir:
        has_bpmn = (bpmn_dir / f"{process_id}.bpmn.html").exists()
    has_sequence = False
    if sequence_dir:
        has_sequence = (sequence_dir / f"{process_id}.svg").exists()

    md = yaml_to_markdown(yaml_content, has_bpmn=has_bpmn, has_sequence=has_sequence)
    output_path = output_dir / yaml_path.with_suffix(".md").name
    output_path.write_text(md, encoding="utf-8")
    return output_path
