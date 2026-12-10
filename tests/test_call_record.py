import asyncio
import json
import re

import pytest

import recorda


def example(value, *, return_recorda=False):
    with recorda.call("test.example", return_recorda=return_recorda, profile="method") as run:
        run.output("value", value)
    return run.result(value)


def test_flag_and_session_have_independent_effects(tmp_path, monkeypatch):
    directory = tmp_path / "implicit"
    monkeypatch.setenv("RECORDA_JOURNAL_DIR", str(directory))
    native = (object(), object())
    assert example(native) is native
    assert not directory.exists()
    result, standalone = example(native, return_recorda=True)
    assert result is native and standalone.status == "succeeded"
    assert recorda.inspect(standalone.journal_path).status == "succeeded"
    with recorda.session("notebook", path=tmp_path / "shared.jsonl") as session:
        assert example(native) is native
        with recorda.call("test.parent", return_recorda=True) as parent:
            result, child = example(native, return_recorda=True)
            assert result is native
        assert example(native) is native
    assert len(session.record.operations) == 4
    assert child.session_id == parent.record.session_id == session.id != standalone.session_id
    assert [op["id"] for op in parent.record.operations] == [
        parent.operation_id,
        child.operation_id,
    ]
    assert len(child.operations) == 1 and child.operations[0]["parent_id"] == parent.operation_id
    assert list(directory.glob("*.jsonl")) == [standalone.journal_path]
    assert recorda.inspect_operation(session.path, child.operation_id) == child
    assert str(tmp_path) not in child.to_json()
    assert json.loads(child.to_json())["operation_id"] == child.operation_id
    with pytest.raises(KeyError):
        recorda.inspect_operation(session.path, standalone.operation_id)


def test_exclusions_and_disabled_outputs(tmp_path):
    config = recorda.CapturePolicy(profiles=["other"], outputs=False)
    with recorda.session("policy", path=tmp_path / "restricted", capture_policy=config) as session:
        native, excluded = example("private", return_recorda=True)
        with recorda.call("included", profile="other", return_recorda=True) as visible:
            assert not visible.captures_outputs
            visible.output("payload", {"text": "private"}, structured=True)
    assert native == "private" and excluded.status == "excluded_by_policy"
    assert excluded.operation_id is None and excluded.operations == []
    (op,) = visible.record.operations
    assert op["outputs"] == {} and op["capture"]["outputs"] == "omitted_by_policy"
    assert "private" not in session.path.read_text()
    assert session.record.coverage["excluded_boundaries"]["by_profile"] == [
        {"profile": "method", "calls": 1}
    ]


def test_structured_scientific_fields_are_explicit_bounded_and_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDA_JOURNAL_DIR", str(tmp_path))
    with recorda.call("declared", return_recorda=True) as run:
        run.output("implicit", [1, 2])
        run.output("selection", {"indices": [1, 2], "token": ["private"]}, structured=True)
        run.output("oversized", [1] * 5000, structured=True)
        recursive = []
        recursive.append(recursive)
        run.output("recursive", recursive, structured=True)
    data = run.record.operations[0]["outputs"]
    assert data["implicit"]["reason"] == "unsupported_type"
    assert data["selection"] == {
        "indices": [1, 2],
        "token": {"kind": "omitted", "reason": "sensitive_name"},
    }
    assert data["recursive"]["reason"] == data["oversized"]["reason"] == "oversized_value"
    assert "private" not in run.record.journal_path.read_text()


def test_original_failure_and_interrupted_journal_are_recoverable(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORDA_JOURNAL_DIR", str(tmp_path))
    failure = RuntimeError("native detail")
    with pytest.raises(RuntimeError) as caught:
        with recorda.call("failed", return_recorda=True) as run:
            with run.step("interrupted"):
                (path,) = tmp_path.glob("*.jsonl")
                partial = recorda.inspect_operation(path, run.operation_id)
                assert [op["status"] for op in partial.operations] == ["incomplete"] * 2
                raise failure
    assert caught.value is failure
    (note,) = failure.__notes__
    assert str(path) in note
    identifier = re.search(r"operation_id=([0-9a-f-]+)", note)[1]
    finished = recorda.inspect_operation(path, identifier)
    assert [op["status"] for op in finished.operations] == ["failed", "failed"]
    assert "native detail" not in path.read_text()
    with pytest.raises(RuntimeError, match="no recording session"):
        recorda.stop()


def test_interleaved_calls_have_disjoint_views(tmp_path):
    async def task(label):
        with recorda.call(label, return_recorda=True) as run:
            await asyncio.sleep(0)
            with run.step(label + ".child"):
                await asyncio.sleep(0)
        return run.record

    async def concurrent():
        with recorda.session("concurrent", path=tmp_path / "tasks"):
            return await asyncio.gather(task("left"), task("right"))

    left, right = asyncio.run(concurrent())
    assert [op["name"] for op in left.operations] == ["left", "left.child"]
    assert [op["name"] for op in right.operations] == ["right", "right.child"]
