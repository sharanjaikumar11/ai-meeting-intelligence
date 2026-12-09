import json
import os
import stat
import time
import zipfile

import pytest

from meeting_intelligence.maintenance import backup, restore, retention


def job(root, job_id="a" * 32, status="completed", age_days=0):
    folder = root / "outputs" / "web" / job_id
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps({"id": job_id, "status": status}))
    (folder / "result.json").write_text('{"transcript": "private text"}')
    (folder / "recording").write_bytes(b"audio data")
    stamp = time.time() - age_days * 86400
    for item in [*folder.iterdir(), folder]:
        os.utime(item, (stamp, stamp))
    return folder


def test_retention_preview_preserves_files_and_apply_skips_active_and_recent(tmp_path):
    old = job(tmp_path, age_days=40)
    active = job(tmp_path, "b" * 32, "processing", 40)
    recent = job(tmp_path, "c" * 32, age_days=1)
    assert retention(tmp_path, 30) == [old.name]
    assert old.exists()
    assert retention(tmp_path, 30, apply=True) == [old.name]
    assert not old.exists()
    assert active.exists() and recent.exists()


def test_retention_validates_all_storage_before_deleting(tmp_path):
    old = job(tmp_path, age_days=40)
    (old.parent / "unexpected").mkdir()
    with pytest.raises(ValueError, match="Unexpected"):
        retention(tmp_path, 30, apply=True)
    assert old.exists()


def test_backup_restore_round_trip_excludes_credentials_and_models(tmp_path):
    runtime = tmp_path / "runtime"
    original = job(runtime)
    (runtime / ".env").write_text("GEMINI_API_KEY=secret")
    (runtime / "models").mkdir()
    (runtime / "models" / "weights").write_bytes(b"weights")
    archive = tmp_path / "backup.zip"
    assert backup(runtime, archive) == 1
    with zipfile.ZipFile(archive) as saved:
        assert set(saved.namelist()) == {
            f"{original.name}/state.json",
            f"{original.name}/result.json",
            f"{original.name}/recording",
        }
    destination = tmp_path / "restored"
    assert restore(archive, destination) == 1
    for source in original.iterdir():
        assert (
            destination / "outputs/web" / original.name / source.name
        ).read_bytes() == source.read_bytes()
    assert not (destination / ".env").exists()
    with pytest.raises(ValueError, match="must not exist"):
        restore(archive, destination)
    with pytest.raises(FileExistsError):
        backup(runtime, archive)


@pytest.mark.parametrize(
    "name", ["../escape", "/absolute", "a" * 32 + "/../../escape", "a" * 32 + "/.env"]
)
def test_restore_rejects_archive_traversal_and_unexpected_files(tmp_path, name):
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr(name, "bad")
    with pytest.raises(ValueError, match="unsafe"):
        restore(archive, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_restore_rejects_symlinks(tmp_path):
    archive = tmp_path / "link.zip"
    info = zipfile.ZipInfo("a" * 32 + "/recording")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr(info, "/outside")
    with pytest.raises(ValueError, match="unsafe"):
        restore(archive, tmp_path / "restored")


def test_backup_refuses_active_meeting_and_unexpected_file(tmp_path):
    folder = job(tmp_path, status="processing")
    with pytest.raises(ValueError, match="terminal"):
        backup(tmp_path, tmp_path / "backup.zip")
    assert not (tmp_path / "backup.zip").exists()
    (folder / ".env").write_text("secret")
    with pytest.raises(ValueError, match="Unexpected"):
        backup(tmp_path, tmp_path / "backup.zip")


def test_restore_invalid_state_leaves_no_partial_destination(tmp_path):
    archive = tmp_path / "bad-state.zip"
    with zipfile.ZipFile(archive, "w") as output:
        output.writestr("a" * 32 + "/state.json", '{"status":"processing"}')
    with pytest.raises(ValueError, match="unfinished"):
        restore(archive, tmp_path / "restored")
    assert not (tmp_path / "restored").exists()
    assert not list(tmp_path.glob("meeting-restore-*"))
