"""The message format of one Prüfidentifikator, shared by the web-app export and the makrake input."""

from efoli import get_format_of_pruefidentifikator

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
