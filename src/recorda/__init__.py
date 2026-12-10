"""Provisional explicit recording API; see devguide/FIRST_SLICE.md."""

from .calls import call
from .capture import Omitted, Reference
from .policy import CapturePolicy
from .presentation import inspection_view
from .reader import OperationRecord, ScientificRecord, inspect, inspect_operation
from .references import LocalFileResolver, check_reference, check_references
from .runtime import RecordingSession, record, session, start, stop

__all__ = [
    "CapturePolicy",
    "LocalFileResolver",
    "Omitted",
    "OperationRecord",
    "RecordingSession",
    "Reference",
    "ScientificRecord",
    "call",
    "check_reference",
    "check_references",
    "inspect",
    "inspect_operation",
    "inspection_view",
    "record",
    "session",
    "start",
    "stop",
]
__version__ = "0.3.3"
