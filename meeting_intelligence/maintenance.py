"""Offline, opt-in retention and backup tools for a single-user runtime.

Stop the application before backup, restore, or applying retention. Backups contain
recordings and meeting outputs, so protect them like the original meeting data.
"""

import argparse
import json
import re
import shutil
import stat
import tempfile
import time
import zipfile
from pathlib import Path, PurePosixPath

JOB_ID = re.compile(r"[0-9a-f]{32}")
FILES = {"state.json", "result.json", "recording"}
FINAL_STATES = {"completed", "failed", "interrupted"}


def checked(path: Path) -> Path:
    """Reject links before resolving, including links in existing ancestors."""
    path = path.absolute()
    for part in (path, *path.parents):
        try:
            tag = getattr(part.lstat(), "st_reparse_tag", 0)
        except FileNotFoundError:
            tag = 0
        if part.is_symlink() or tag == 0xA0000003:  # Windows junction, including Python 3.11
            raise ValueError("Symbolic links and junctions are not supported.")
    return path.resolve()


def meeting_folders(runtime: Path) -> list[Path]:
    root = checked(runtime / "outputs" / "web")
    if not root.exists():
        return []
    folders = []
    for child in root.iterdir():
        resolved = checked(child)
        if resolved.parent != root or not JOB_ID.fullmatch(child.name) or not child.is_dir():
            raise ValueError("Unexpected entry in meeting storage; maintenance stopped.")
        for item in child.rglob("*"):
            checked(item)
            if item.parent != child or item.name not in FILES or not item.is_file():
                raise ValueError("Unexpected meeting file; maintenance stopped.")
        folders.append(child)
    return folders


def retention(runtime: Path, days: int, *, apply: bool = False) -> list[str]:
    if days < 1:
        raise ValueError("Retention days must be positive.")
    cutoff = time.time() - days * 86400
    candidates = []
    for folder in meeting_folders(runtime):
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        if state.get("status") not in FINAL_STATES:
            continue
        latest = max([folder.stat().st_mtime, *(p.stat().st_mtime for p in folder.iterdir())])
        if latest < cutoff:
            candidates.append(folder)
    if apply:
        # All paths were validated before any deletion. The app must be stopped.
        for folder in candidates:
            checked(folder)
            shutil.rmtree(folder)
    return [folder.name for folder in candidates]


def backup(runtime: Path, archive: Path) -> int:
    folders = meeting_folders(runtime)
    archive = checked(archive)
    root = checked(runtime / "outputs" / "web")
    if archive.is_relative_to(root):
        raise ValueError("Store backups outside meeting storage.")
    for folder in folders:
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        if state.get("status") not in FINAL_STATES:
            raise ValueError("Backup requires all meetings to be in a terminal state.")
    # Exclusive creation never replaces an existing archive.
    with archive.open("xb") as stream:
        try:
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as output:
                for folder in folders:
                    for source in sorted(folder.iterdir()):
                        output.write(source, f"{folder.name}/{source.name}")
        except BaseException:
            stream.close()
            archive.unlink()
            raise
    return len(folders)


def restore(archive: Path, destination: Path) -> int:
    """Restore into a NEW runtime; never overwrite existing meetings or settings."""
    archive = checked(archive)
    destination = checked(destination)
    if destination.exists():
        raise ValueError("Restore destination must not exist.")
    if not destination.parent.is_dir():
        raise ValueError("Restore destination parent must exist.")
    with zipfile.ZipFile(archive) as source:
        names = set()
        jobs = set()
        for item in source.infolist():
            parts = PurePosixPath(item.filename).parts
            mode = item.external_attr >> 16
            if (
                len(parts) != 2
                or not JOB_ID.fullmatch(parts[0])
                or parts[1] not in FILES
                or item.filename != "/".join(parts)
                or item.filename in names
                or (stat.S_IFMT(mode) not in {0, stat.S_IFREG})
                or item.is_dir()
            ):
                raise ValueError("Archive contains an unsafe or unexpected entry.")
            names.add(item.filename)
            jobs.add(parts[0])
        if any(f"{job}/state.json" not in names for job in jobs):
            raise ValueError("Every archived meeting requires state.json.")
        with tempfile.TemporaryDirectory(prefix="meeting-restore-", dir=destination.parent) as temp:
            staged = Path(temp) / "runtime"
            web = staged / "outputs" / "web"
            web.mkdir(parents=True)
            for item in source.infolist():
                target = web / item.filename
                target.parent.mkdir(exist_ok=True)
                with source.open(item) as incoming, target.open("xb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)
            for job in jobs:
                state = json.loads((web / job / "state.json").read_text(encoding="utf-8"))
                if state.get("status") not in FINAL_STATES:
                    raise ValueError("Archive contains unfinished meetings.")
            staged.rename(destination)
    return len(jobs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prune = commands.add_parser("retention", help="Preview expired meetings; opt in to deletion")
    prune.add_argument("--environment-root", type=Path, required=True)
    prune.add_argument("--days", type=int, required=True)
    prune.add_argument("--apply", action="store_true")
    prune.add_argument("--offline", action="store_true", help="Confirm application is stopped")
    pack = commands.add_parser("backup")
    pack.add_argument("--environment-root", type=Path, required=True)
    pack.add_argument("--archive", type=Path, required=True)
    pack.add_argument("--offline", action="store_true", required=True)
    unpack = commands.add_parser("restore")
    unpack.add_argument("--archive", type=Path, required=True)
    unpack.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "retention":
        if args.apply and not args.offline:
            parser.error("Stop the application and pass --offline before applying retention.")
        print(
            json.dumps(
                {
                    "applied": args.apply,
                    "meetings": retention(args.environment_root, args.days, apply=args.apply),
                }
            )
        )
    elif args.command == "backup":
        print(json.dumps({"meetings_backed_up": backup(args.environment_root, args.archive)}))
    else:
        print(json.dumps({"meetings_restored": restore(args.archive, args.destination)}))


if __name__ == "__main__":
    main()
