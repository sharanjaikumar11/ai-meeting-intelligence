"""Individual accounts for HTTPS private deployments; no public registration.

HTTP Basic credentials must travel through the HTTPS VPN proxy. The loopback
backend remains within the trusted host. Account administration is an offline CLI.
"""

import argparse
import base64
import binascii
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}")
SCRYPT_N = 16384


def normalize_username(value: str) -> str:
    name = value.strip().lower()
    if not USERNAME.fullmatch(name) or name == "local":
        raise ValueError(
            "Use 1-64 letters, numbers, dots, hyphens or underscores; local is reserved."
        )
    return name


def password_record(password: str) -> dict:
    if len(password) < 12 or len(password.encode("utf-8")) > 1024:
        raise ValueError("Password must contain at least 12 characters and at most 1024 bytes.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=8, p=1, dklen=32)
    return {"salt": salt.hex(), "hash": digest.hex(), "scheme": "scrypt-v1"}


def account_path(root: Path) -> Path:
    return root / "access" / "users.json"


def read_accounts(root: Path) -> dict:
    path = account_path(root)
    if not path.exists():
        return {}
    users = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(users, dict):
        raise ValueError("Invalid account configuration")
    return users


def save_accounts(root: Path, users: dict):
    path = account_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("users." + secrets.token_hex(8) + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as output:
            os.chmod(temporary, 0o600)
            json.dump(users, output, indent=2)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def add_account(root: Path, username: str, password: str):
    name = normalize_username(username)
    users = read_accounts(root)
    if name in users:
        raise ValueError("Account already exists; remove it before creating a replacement.")
    users[name] = password_record(password)
    save_accounts(root, users)


def remove_account(root: Path, username: str):
    name = normalize_username(username)
    users = read_accounts(root)
    if name not in users:
        raise ValueError("Account does not exist.")
    del users[name]
    save_accounts(root, users)


def verify(root: Path, username: str, password: str) -> str | None:
    try:
        name = normalize_username(username)
        if len(password.encode("utf-8")) > 1024:
            return None
        record = read_accounts(root).get(name)
        # Unknown accounts still perform the same password derivation.
        salt = bytes.fromhex(record["salt"]) if record else b"\0" * 16
        expected = bytes.fromhex(record["hash"]) if record else b"\0" * 32
        if record and (record.get("scheme") != "scrypt-v1" or len(salt) != 16):
            return None
        digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=8, p=1, dklen=32)
        return name if hmac.compare_digest(digest, expected) and record else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class FailureLimiter:
    """Bounded failure counters, including a global cap for rotating identities."""

    def __init__(self):
        self.entries = OrderedDict()
        self.lock = threading.Lock()

    def _count(self, key, now):
        count, expires = self.entries.get(key, (0, now + 60))
        if expires <= now:
            count, expires = 0, now + 60
        return count, expires

    def allowed(self, key):
        with self.lock:
            now = time.monotonic()
            return self._count(key, now)[0] < 10 and self._count("*", now)[0] < 100

    def failed(self, key):
        with self.lock:
            now = time.monotonic()
            for item in (key, "*"):
                count, expires = self._count(item, now)
                self.entries[item] = (count + 1, expires)
                self.entries.move_to_end(item)
            while len(self.entries) > 1024:
                self.entries.popitem(last=False)


def install_auth(app, environment_root: Path):
    """Set request.state.user; require accounts when MEETING_AUTH_REQUIRED=1."""
    mode = os.environ.get("MEETING_AUTH_REQUIRED", "0")
    if mode not in {"0", "1"}:
        raise ValueError("MEETING_AUTH_REQUIRED must be 0 or 1")
    required = mode == "1"
    marker = environment_root / "access" / "remote-required"
    if not required and marker.exists():
        raise ValueError("This runtime requires remote authentication; use compose.remote.yaml.")
    if required:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("Authentication required for this runtime.\n", encoding="utf-8")
    limiter = FailureLimiter()

    @app.middleware("http")
    async def authenticate(request, call_next):
        request.state.user = "local"
        if not required or request.url.path == "/health/live":
            return await call_next(request)
        key = request.client.host if request.client else "unknown"
        if not limiter.allowed(key):
            return JSONResponse(
                {"detail": "Too many sign-in attempts. Try again later."},
                status_code=429,
                headers={"Retry-After": "60", "Cache-Control": "no-store"},
            )
        identity = None
        header = request.headers.get("authorization", "")
        try:
            scheme, encoded = header.split(" ", 1)
            if scheme.lower() == "basic" and len(encoded) <= 4096:
                decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
                username, password = decoded.split(":", 1)
                identity = await run_in_threadpool(verify, environment_root, username, password)
        except (ValueError, UnicodeError, binascii.Error):
            pass
        if identity is None:
            if header:
                limiter.failed(key)
            return JSONResponse(
                {"detail": "Sign in with your meeting account."},
                status_code=401,
                headers={
                    "WWW-Authenticate": 'Basic realm="Meeting Intelligence", charset="UTF-8"',
                    "Cache-Control": "no-store",
                },
            )
        request.state.user = identity
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment-root", type=Path, required=True)
    parser.add_argument("command", choices=["add", "remove", "list"])
    parser.add_argument("username", nargs="?")
    args = parser.parse_args()
    if args.command != "list" and not args.username:
        parser.error("username is required")
    if args.command == "add":
        password = getpass.getpass("New password (minimum 12 characters): ")
        if password != getpass.getpass("Confirm password: "):
            parser.error("Passwords do not match")
        add_account(args.environment_root, args.username, password)
        print("Account created.")
    elif args.command == "remove":
        remove_account(args.environment_root, args.username)
        print("Account removed; subsequent requests are denied.")
    else:
        print("\n".join(sorted(read_accounts(args.environment_root))))


if __name__ == "__main__":
    main()
