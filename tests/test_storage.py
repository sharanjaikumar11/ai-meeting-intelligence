import pytest

from meeting_intelligence.storage import JsonStore


def test_failed_serialization_preserves_completed_result(tmp_path):
    store = JsonStore()
    store.save(tmp_path, "result.json", {"transcript": "completed"})
    with pytest.raises(TypeError):
        store.save(tmp_path, "result.json", {"invalid": object()})
    assert store.read(tmp_path / "result.json") == {"transcript": "completed"}


def test_atomic_replacement_updates_existing_state(tmp_path):
    store = JsonStore()
    store.save(tmp_path, "state.json", {"status": "processing"})
    store.save(tmp_path, "state.json", {"status": "completed"})
    assert store.read(tmp_path / "state.json") == {"status": "completed"}
    assert not (tmp_path / "state.json.tmp").exists()
