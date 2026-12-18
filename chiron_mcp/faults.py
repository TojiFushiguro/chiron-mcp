"""The one line Ask's server log gets when a part of Ask fails in a way it did not expect.

    2026-12-17T21:50:03.412Z ask fault where=tool error=KeyError at=query.py:412:run_table

Which part, what kind of error, and where in Ask's own code it was raised. Never the error's
own words: a database error quotes the values it failed on, and an error about a request
quotes the request, so the words of an error can be a question, a name or a patient's value.

This module is on its own, and small, on purpose. A tool may fail, so the tool server needs
to leave this line; it must not be able to reach the call log, the usage ledger or anything
else that is kept (tests/planted_text.py, [reach]). All this module can do is print this one
line to the server's own log, made only of a time, a part's short name, an error type's name
and a place in the code.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
import sys

_PLAIN = re.compile(r"[^A-Za-z0-9_.:<>-]")


def _plain(text, most: int) -> str:
    """Letters, digits and a few marks, and short: nothing that could carry a sentence."""
    return _PLAIN.sub("_", str(text or ""))[:most] or "-"


def fault(where: str, exc: BaseException) -> str | None:
    """Print the line for `exc`, raised in the part named `where`, and return it. Never
    raises: a line about an error must not be an error of its own."""
    try:
        at, tb = None, getattr(exc, "__traceback__", None)
        while tb is not None:
            code = tb.tb_frame.f_code
            if "chiron_mcp" in (code.co_filename or ""):
                at = f"{os.path.basename(code.co_filename)}:{tb.tb_lineno}:{code.co_name}"
            tb = tb.tb_next
        now = _dt.datetime.now(_dt.timezone.utc)
        text = (now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z ask fault"
                f" where={_plain(where, 40)} error={_plain(type(exc).__name__, 60)}"
                + (f" at={_plain(at, 120)}" if at else ""))
        print(text, file=sys.stderr, flush=True)
        return text
    except Exception:  # noqa: BLE001
        return None
