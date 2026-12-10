"""Let a component offer a record of one call in an existing or private journal."""

import os
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4

from .reader import OperationRecord, inspect_operation
from .runtime import _ACTIVE, Operation, RecordingSession


def _journal_path():
    configured = os.environ.get("RECORDA_JOURNAL_DIR")
    if configured:
        directory = Path(configured).expanduser()
    else:
        state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
        directory = Path(state) / "recorda" / "journals"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory.absolute() / f"{uuid4().hex}.jsonl"


class RecordedCall:
    """Write declared facts inside the boundary and wrap the native result after exit."""

    def __init__(self, requested):
        self._operation = None
        self._requested = requested
        self.record = None

    @property
    def captures_outputs(self):
        """Whether producing output-only evidence is useful under the active policy."""
        op = self._operation
        return isinstance(op, Operation) and op.session._capture_policy.outputs and op._active

    @property
    def operation_id(self):
        return getattr(self._operation, "id", None)

    @property
    def session_id(self):
        return self._operation.session.id if self._operation is not None else None

    def output(self, name, value, *, structured=False):
        if self._operation is not None:
            self._operation.output(name, value, structured=structured)

    def step(self, name, *, parameters=None):
        """Declare a child of this method with the same capture profile."""
        op = self._operation
        if op is None:
            return nullcontext()
        if not op._active:
            raise RuntimeError("steps require an active call")
        return op.session.operation(name, profile=op.profile, parameters=parameters)

    def result(self, value):
        """Keep the complete native value as the first element when a view was requested."""
        if self._requested and self.record is None:
            raise RuntimeError("retrieve the result after the recorded call exits")
        return value if self.record is None else (value, self.record)


@contextmanager
def call(
    name, *, return_recorda=False, profile=None, inputs=None, parameters=None, implementation=None
):
    """Declare one semantic operation, borrowing the active session when available."""
    if type(return_recorda) is not bool:
        raise TypeError("return_recorda must be a bool")
    active = _ACTIVE.get()
    scope = RecordedCall(return_recorda)
    if active is None and not return_recorda:
        yield scope
        return

    session = active or RecordingSession(name, path=_journal_path())
    try:
        with ExitStack() as stack:
            if active is None:
                stack.enter_context(session)
            operation = session.operation(
                name,
                profile=profile,
                inputs=inputs,
                parameters=parameters,
                implementation=implementation,
            )
            scope._operation = operation
            with operation:
                yield scope
        if return_recorda:
            if scope.operation_id is None:
                scope.record = OperationRecord(
                    session.id,
                    None,
                    "excluded_by_policy",
                    [],
                    session.path.absolute(),
                    {"mode": "excluded_by_policy"},
                )
            else:
                # Read a consistent boundary between writes in another task or thread.
                with session._lock:
                    scope.record = inspect_operation(session.path, scope.operation_id)
    except BaseException as error:
        if return_recorda:
            note = f"Recorda journal: {session.path.absolute()}"
            if scope.operation_id is not None:
                note += f" (operation_id={scope.operation_id})"
            elif scope._operation is not None:
                note += " (operation excluded by capture policy)"
            try:
                BaseException.add_note(error, note)
            except BaseException:
                pass  # A malformed native notes attribute must not replace its exception.
        raise
