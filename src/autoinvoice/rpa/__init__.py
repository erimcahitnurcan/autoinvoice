"""RPA workflow: watch an inbox folder, process new invoices and file them by result."""

from autoinvoice.rpa.audit import AuditLog, configure_logging
from autoinvoice.rpa.workflow import (
    Destination,
    FileResult,
    StabilityTracker,
    WorkflowFolders,
    handle_file,
    inbox_files,
    move_unique,
    run_once,
)

__all__ = [
    "AuditLog",
    "Destination",
    "FileResult",
    "StabilityTracker",
    "WorkflowFolders",
    "configure_logging",
    "handle_file",
    "inbox_files",
    "move_unique",
    "run_once",
]
