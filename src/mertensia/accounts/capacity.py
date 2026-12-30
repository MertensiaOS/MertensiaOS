"""Space policy for file-backed encrypted homes on the system volume."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys

import dbus

from . import state
from .validation import RequestError, USERNAME_RE

GIB = 1024**3
STEP = GIB // 4
MIN_HOME = 2 * GIB
HOME_ROOT = Path("/var/home")
RESIZE_STATE = Path("/var/lib/mertensia/home-resizes")


def reserve(total: int) -> int:
    """Free space for deployments, staging and logs, beyond ext4's own reserve."""
    return max(4 * GIB, min(total // 8, 32 * GIB))


def _images(directory):
    images = {}
    for image in directory.iterdir():
        if not image.name.endswith(".home"):
            continue
        info = image.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise RequestError("Cannot verify encrypted home storage.")
        images[image.stem] = (info.st_ino, info.st_size, info.st_blocks * 512)
    return images


def _pending(username, inode):
    try:
        data = json.loads((RESIZE_STATE / username).read_text())
    except FileNotFoundError:
        return None
    except ValueError as error:
        raise RequestError("Cannot verify a pending home expansion.") from error
    if not isinstance(data, dict) or not all(
        type(data.get(key)) is int for key in ("inode", "target", "filesystem")
    ):
        raise RequestError("Cannot verify a pending home expansion.")
    return data if data["inode"] == inode else None


def _budget(directory, *, include_pending):
    # PAM can allocate or discard a legacy image outside our lifecycle lock.
    # Reject a moving snapshot and use the lower free-space observation.
    before = os.statvfs(directory)
    images = _images(directory)
    committed = 0
    for username, (inode, size, allocated) in images.items():
        pending = (
            _pending(username, inode)
            if include_pending and USERNAME_RE.fullmatch(username)
            else None
        )
        if pending:
            size = max(size, pending["target"])
        committed += max(0, size - allocated)
    if images != _images(directory):
        raise RequestError("Home storage is changing. Wait a moment and try again.")
    after = os.statvfs(directory)
    free = min(fs.f_bavail * fs.f_frsize for fs in (before, after))
    # Leave an extra increment for new filesystem metadata and rounding.
    return free - reserve(after.f_blocks * after.f_frsize) - committed - STEP, committed


def available(directory: Path = HOME_ROOT) -> int:
    budget, _ = _budget(directory, include_pending=True)
    return max(0, budget) // STEP * STEP


def overcommitted(directory: Path = HOME_ROOT) -> bool:
    """Unprivileged login check for outstanding sparse image allocations."""
    budget, committed = _budget(directory, include_pending=False)
    return committed > 0 and budget < 0


def initial_size(budget: int) -> int:
    if budget < MIN_HOME:
        raise RequestError(
            "Not enough space for another encrypted home. Free system disk space and try again."
        )
    return max(MIN_HOME, min(16 * GIB, budget // 4 // STEP * STEP))


# Opt in through the signed record. A pre-existing fixed-size home may
# intentionally use the same LUKS and rebalance settings.
POLICY = {
    "mertensiaManagedHome": True,
    "autoResizeMode": "off",
    "rebalanceWeight": 0,
    "luksDiscard": False,
    "luksOfflineDiscard": False,
}


def creation_fields() -> dict:
    return {"diskSize": initial_size(available()), **POLICY}


def managed(username: str, record: dict) -> bool:
    """Only handle local, preallocated ext4/LUKS homes with our resize policy."""
    if not USERNAME_RE.fullmatch(username) or record.get("userName") != username:
        return False
    fields = {"storage": "luks", "fileSystemType": "ext4", **POLICY}
    home = f"/home/{username}"
    overrides = record.get("perMachine", [])
    bindings = record.get("binding", {})
    if not isinstance(overrides, list) or not isinstance(bindings, dict):
        return False
    # A machine binding can override both the global record and perMachine.
    # Fail closed on any conflicting location or storage policy. ResizeHome
    # acts on homed's chosen image, while we size the local file by name.
    for section in (record, *overrides, *bindings.values()):
        if not isinstance(section, dict):
            return False
        if section.get("homeDirectory", home) not in (home, f"/var{home}"):
            return False
        if section.get("imagePath", home + ".home") not in (
            home + ".home",
            f"/var{home}.home",
        ):
            return False
        for key, expected in fields.items():
            if section is not record and key not in section:
                continue
            actual = section.get(key)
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
    # The original diskSize may be stale after a per-machine resize.
    info = image.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size < MIN_HOME:
        raise RequestError("Cannot verify encrypted home storage.")
    fs = os.statvfs(home)
    total = fs.f_blocks * fs.f_frsize
    marker = RESIZE_STATE / username
    pending = _pending(username, info.st_ino)
    if pending:
        # A timeout does not cancel homed. Never stack a new increment on
        # a larger image until the mounted filesystem has also grown.
        if (
            info.st_size >= pending["target"]
            and total > pending["filesystem"]
            and home.is_mount()
        ):
            marker.unlink()
            return
        raise RequestError(
            "A previous home expansion is unconfirmed. Check the encrypted home before expanding it again."
        )
    if automatic and fs.f_bavail * fs.f_frsize >= min(4 * GIB, total // 5):
        return
    increment = min(8 * GIB, max(GIB, info.st_size // 4 // STEP * STEP), available())
    if not increment:
        if automatic:
            return
        raise RequestError(
            "Not enough space to expand this home. Free system disk space and try again."
        )
    target = info.st_size + increment
    state.atomic_write(
        marker,
        json.dumps({"inode": info.st_ino, "target": target, "filesystem": total}),
        0o600,
    )
    current = image.lstat()
    if (current.st_ino, current.st_size) != (
        info.st_ino,
        info.st_size,
    ) or not home.is_mount():
        marker.unlink()
        raise RequestError("The encrypted home changed. Refresh and try again.")
    try:
        operations.manager.ResizeHome(username, target, "{}", timeout=120)
    except dbus.DBusException as error:
        # A request rejected before the resize started can be retried later.
        # Preserve the reservation for timeouts and partial failures.
        if (
            error.get_dbus_name()
            in {
                "org.freedesktop.home1.HomeBusy",
                "org.freedesktop.home1.HomeNotActive",
            }
            and image.lstat().st_size == info.st_size
        ):
            marker.unlink()
        raise
    current = image.lstat()
    fs = os.statvfs(home)
    if (
        current.st_ino != info.st_ino
        or current.st_size < target
        or not home.is_mount()
        or fs.f_blocks * fs.f_frsize <= total
    ):
        raise RequestError(
            "Could not confirm the new home size. Refresh before trying again."
        )
    marker.unlink()


def main() -> int:
    from .operations import SystemOperations

    operations = SystemOperations()
    failed = False
    for name, _uid, status, *_ in operations.manager.ListHomes():
        if status != "active":
            continue
        try:
            with state.lifecycle_lock(state.DEFAULT_PATHS.lock):
                record = operations.home_record(str(name))
                if record:
                    grow(operations, str(name), record, automatic=True)
        except (OSError, RequestError, dbus.DBusException) as error:
            # A logout or failed resize must not starve the other active homes.
            print(
                f"Home storage check failed for {name!r} ({type(error).__name__})",
                file=sys.stderr,
            )
            failed = True
    return int(failed)
