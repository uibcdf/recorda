"""Associate selected delivered diagnostics and native credits with a declared call."""

from contextlib import ExitStack, contextmanager
from threading import Lock


class _CatalogDiagnostics:
    name = "recorda"

    def __init__(self, manager, providers, ids):
        self.manager = manager
        self.providers = frozenset(providers)
        self.ids = ids
        self.events = []
        self.overflow = 0
        self.lock = Lock()

    def handle(self, event, *, profile="user"):
        extra = event.get("extra")
        if type(extra) is not dict or any(extra.get(k) != v for k, v in self.ids.items()):
            return
        code, source, level = (event.get(k) for k in ("code", "source", "level"))
        if (
            type(code) is not str
            or type(source) is not str
            or level not in {"WARNING", "ERROR", "CRITICAL"}
        ):
            return
        provider = source.partition(".")[0]
        if provider not in self.providers or code not in self.manager.get_codes():
            return
        # Some cataloged exceptions supply a source at emission only. Keep the
        # approved provider label in that case, never an arbitrary source string.
        source = source if source in self.manager.get_signals() else provider
        with self.lock:
            if len(self.events) < 128:
                self.events.append({"source": source, "code": code, "level": level})
            else:
                self.overflow += 1

    def snapshot(self):
        with self.lock:
            return {
                "coverage": "selected_delivered_catalog_warnings_and_errors",
                "events": list(self.events),
                "overflow": self.overflow,
            }


def _credit_summary(capture):
    native = capture.attribution.to_dict()
    # Contexts can distinguish native uses with the same visible attribution.
    # Present those projected credits once, without exposing free-form context.
    uses = {}
    for use in native["uses"][:128]:
        key = (use["item_id"], use["used_by"], tuple(use["roles"]))
        uses[key] = {k: use[k] for k in ("item_id", "used_by", "roles")}
    return {
        "coverage": "native_uses_in_call_and_descendants",
        "source_schema": native["schema"],
        "items": [
            {k: item[k] for k in ("id", "doi", "version") if k in item}
            for item in native["items"][:128]
        ],
        "uses": list(uses.values()),
        "native_use_count": len(native["uses"]),
        "additional_items": max(0, len(native["items"]) - 128),
        "additional_uses": max(0, len(native["uses"]) - 128),
    }


@contextmanager
def observe_call(call, *, diagnostic_providers, credit_capture=None):
    """Use public provider scopes. Attach only when this operation retains outputs.

    The caller selects catalog producers and can supply Ackredit's native capture
    factory. Opaque run IDs scope handler delivery without replacing user handlers.
    """
    if not call.captures_outputs:
        yield
        return
    ids = {"recorda_operation_id": call.operation_id, "recorda_session_id": call.session_id}
    stack = ExitStack()
    diagnostics = credits = None
    diagnostic_status = "unavailable"
    credit_status = "unavailable" if credit_capture is None else "capture_failed"

    def finish():
        nonlocal diagnostic_status, credit_status
        try:
            stack.close()
        except Exception:
            diagnostic_status = credit_status = "finalization_failed"
        if credits is not None and credit_status == "observing":
            try:
                credit_facts = _credit_summary(credits)
            except Exception:
                credit_facts = {"coverage": "snapshot_failed"}
        else:
            credit_facts = {"coverage": credit_status}
        call.output("ackredit", credit_facts, structured=True)
        call.output(
            "smonitor",
            diagnostics.snapshot()
            if diagnostic_status == "observing"
            else {"coverage": diagnostic_status},
            structured=True,
        )

    try:
        try:
            import smonitor

            manager = smonitor.get_manager()
            diagnostics = _CatalogDiagnostics(manager, diagnostic_providers, ids)
            stack.callback(manager.remove_handler, diagnostics)
            manager.add_handler(diagnostics)
            stack.enter_context(smonitor.diagnostic_scope(smonitor.CapturePolicy(), safe_extra=ids))
            diagnostic_status = "observing"
        except Exception:
            diagnostic_status = "attachment_failed"
        if credit_capture is not None:
            try:
                credits = stack.enter_context(credit_capture("recorda.call", context=ids))
                credit_status = "observing"
            except Exception:
                credit_status = "capture_failed"
        yield
    except BaseException as error:
        try:
            finish()
        except BaseException:
            # Storage faults cannot replace the scientific failure already in flight.
            try:
                BaseException.add_note(error, "Recorda could not retain all provider observations.")
            except BaseException:
                pass
        raise
    else:
        finish()
