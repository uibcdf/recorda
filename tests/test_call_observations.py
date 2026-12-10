from types import SimpleNamespace

import pytest

import recorda
from recorda.integrations.observations import observe_call


@pytest.mark.parametrize("failed", [False, True])
def test_only_scoped_delivered_catalog_metadata_is_retained(tmp_path, monkeypatch, failed):
    import smonitor

    # Exercise real SMonitor scope inheritance and dispatch, with an isolated manager.
    from smonitor.core.manager import Manager

    manager = Manager()
    manager.configure(
        enabled=True,
        level="DEBUG",
        handlers=[],
        codes={"DEMO-W-001": {"user_message": "visible"}},
        signals={"demo.warning": {}},
        duplicate_policy="off",
        warning_coalesce_window_s=0,
    )
    monkeypatch.setattr(smonitor, "get_manager", lambda: manager)
    monkeypatch.setenv("RECORDA_JOURNAL_DIR", str(tmp_path))
    original = ValueError("scientific failure")
    try:
        with recorda.call("analysis", return_recorda=True) as run:
            with observe_call(run, diagnostic_providers=("demo",)):
                manager.emit("WARNING", "private text", code="DEMO-W-001", source="demo.warning")
                manager.emit("WARNING", "private text", code="DEMO-W-001", source="other.warning")
                if failed:
                    raise original
    except ValueError as caught:
        assert failed and caught is original
    (path,) = tmp_path.glob("*.jsonl")
    result = recorda.inspect_operation(path, run.operation_id)
    assert result.status == ("failed" if failed else "succeeded")
    evidence = result.operations[0]["outputs"]
    assert evidence["smonitor"]["events"] == [
        {"source": "demo.warning", "code": "DEMO-W-001", "level": "WARNING"}
    ]
    assert evidence["ackredit"]["coverage"] == "unavailable"
    assert "private text" not in path.read_text()


def test_credit_capture_uses_native_ids_and_discards_free_context(tmp_path, monkeypatch):
    from contextlib import contextmanager

    monkeypatch.setenv("RECORDA_JOURNAL_DIR", str(tmp_path))
    received = {}

    @contextmanager
    def capture(name, *, context):
        received.update(context)
        native = {
            "schema": "ackredit.attribution@1",
            "items": [{"id": "method:1", "title": "private text"}],
            "uses": [
                {
                    "item_id": "method:1",
                    "used_by": "demo.run",
                    "roles": ["method"],
                    "context": {"token": "private text"},
                }
            ],
        }
        yield SimpleNamespace(attribution=SimpleNamespace(to_dict=lambda: native))

    with recorda.call("analysis", return_recorda=True) as run:
        with observe_call(run, diagnostic_providers=(), credit_capture=capture):
            pass
    assert received == {
        "recorda_session_id": run.record.session_id,
        "recorda_operation_id": run.record.operation_id,
    }
    credits = run.record.operations[0]["outputs"]["ackredit"]
    assert credits["items"] == [{"id": "method:1"}]
    assert credits["uses"] == [{"item_id": "method:1", "used_by": "demo.run", "roles": ["method"]}]
    assert "private text" not in run.record.to_json()
