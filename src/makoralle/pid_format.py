"""The message format of one Prüfidentifikator, shared by the web-app export and the makrake input."""

from efoli import get_format_of_pruefidentifikator

#: efoli splits UTILMD by Sparte (UTILMDS/UTILMDG/UTILMDW) for PIDs; the dataset's step formats and the
#: arrow labels only ever say "UTILMD" (the message type), so a PID row says it too. Without this
#: ~430 rows per bundle would flip from the right "UTILMD" to a variant the arrow label next to it does not use.
_UTILMD_VARIANTS = frozenset({"UTILMDS", "UTILMDG", "UTILMDW"})


def format_of_pid(pid: int, step_format: str | None) -> str | None:
    """The message format of one Prüfidentifikator, from efoli; the step's format if efoli cannot tell.

    A step can carry PIDs of several formats (``pid_refs: [17011, 35005]`` with one
    ``format: ORDERS``, Hochfrequenz/mako_prozesse#253), so the step's format is only right for
    some of its PIDs. Falling back to it for a PID efoli does not know keeps the old behaviour.
    """
    try:
        fmt = get_format_of_pruefidentifikator(str(pid)).value
    except ValueError:
        return step_format
    return "UTILMD" if fmt in _UTILMD_VARIANTS else fmt
