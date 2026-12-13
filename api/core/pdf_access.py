"""Serialize PyMuPDF access shared by desktop bridge calls in one process."""
from __future__ import annotations

from contextlib import contextmanager
from threading import RLock

import fitz


# PyMuPDF shares native state across documents. pywebview can dispatch previews
# on different threads, including previews requested through different tools.
# A Word page comparison needs two documents open on the same thread.
_access = RLock()


@contextmanager
def open_pdf(*args, **kwargs):
    """Hold the process-local gate from opening a document through closing it.

    Only use the document and its pages inside this context. Converters and
    worker processes run outside it, each process owning its own independent gate.
    """
    with _access, fitz.open(*args, **kwargs) as document:
        yield document
