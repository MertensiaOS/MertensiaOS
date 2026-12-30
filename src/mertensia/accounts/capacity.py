"""Space policy for file-backed encrypted homes on the system volume."""

from __future__ import annotations

import os
from pathlib import Path
import stat

from .validation import RequestError, USERNAME_RE

GIB = 1024**3
STEP = GIB // 4
MIN_HOME = 2 * GIB
HOME_ROOT = Path("/var/home")


def reserve(total: int) -> int:
    """Free space for deployments, staging and logs, beyond ext4's own reserve."""
    return max(4 * GIB, min(total // 8, 32 * GIB))


def available(directory: Path = HOME_ROOT) -> int:
    """Deduct the still unallocated part of each image, including inactive homes."""
    fs = os.statvfs(directory)
    free = fs.f_bavail * fs.f_frsize
    committed = 0
    for image in directory.iterdir():
        if not image.name.endswith(".home"):
            continue
        info = image.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise RequestError("Cannot verify encrypted home storage.")
        committed += max(0, info.st_size - info.st_blocks * 512)
    # Leave an extra increment for new filesystem metadata and rounding.
    return (
        max(0, free - reserve(fs.f_blocks * fs.f_frsize) - committed - STEP)
        // STEP
        * STEP
    )


def initial_size(budget: int) -> int:
    if budget < MIN_HOME:
        raise RequestError(
            "Not enough space for another encrypted home. Free system disk space and try again."
        )
    return max(MIN_HOME, min(16 * GIB, budget // 4 // STEP * STEP))


POLICY = {
    "autoResizeMode": "off",
    "rebalanceWeight": 0,
    "luksDiscard": False,
    "luksOfflineDiscard": False,
}


def creation_fields() -> dict:
    return {"diskSize": initial_size(available()), **POLICY}


def managed(username: str, record: dict) -> bool:
    """Only handle local, preallocated ext4/LUKS homes with our resize policy."""
    if not USERNAME_RE.fullmatch(username):
        return False
    fields = {"storage": "luks", "fileSystemType": "ext4", **POLICY}
    image = f"/home/{username}.home"
    for section in (record, *record.get("perMachine", [])):
        if section.get("imagePath", image) not in {image, f"/var{image}"}:
            return False
        for key, expected in fields.items():
            actual = (
                section.get(key) if section is record else section.get(key, expected)
            )
            if type(actual) is not type(expected) or actual != expected:
                return False
    return True


def grow(operations, username: str, record: dict, *, automatic: bool) -> None:
    """Called with the account lifecycle lock held. Never unlock or shrink a home."""
    if not managed(username, record):
        if automatic:
            return
        raise RequestError("This home does not use managed storage.")
    home = HOME_ROOT / username
    image = HOME_ROOT / (username + ".home")
    if (
        str(operations.manager.GetHomeByName(username)[1]) != "active"
        or not home.is_mount()
    ):
        if automatic:
            return
        raise RequestError("Sign in to this account before expanding its home.")
    if automatic:
        fs = os.statvfs(home)
        if fs.f_bavail * fs.f_frsize >= min(4 * GIB, fs.f_blocks * fs.f_frsize // 5):
            return
    # The original diskSize may be stale after a per-machine resize.
    info = image.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size < MIN_HOME:
        raise RequestError("Cannot verify encrypted home storage.")
    increment = min(8 * GIB, max(GIB, info.st_size // 4 // STEP * STEP), available())
    if not increment:
        if automatic:
            return
        raise RequestError(
            "Not enough space to expand this home. Free system disk space and try again."
        )
    target = info.st_size + increment
    operations.manager.ResizeHome(username, target, "{}", timeout=120)
    if image.lstat().st_size < target:
        raise RequestError(
            "Could not confirm the new home size. Refresh before trying again."
        )


def main() -> int:
    from . import state
    from .operations import SystemOperations

    operations = SystemOperations()
    for name, _uid, status, *_ in operations.manager.ListHomes():
        if status != "active":
            continue
        with state.lifecycle_lock(state.DEFAULT_PATHS.lock):
            record = operations.home_record(str(name))
            if record:
                grow(operations, str(name), record, automatic=True)
    return 0
