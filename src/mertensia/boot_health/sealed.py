"""Accept sealed deployments and recover to a previously healthy image."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from . import backend as health

STATE = health.EVENT.parent / "sealed.json"
BOOT_COUNT = Path(
    "/sys/firmware/efi/efivars/LoaderBootCountPath-4a67b082-0a4c-41cf-b6c7-440b29bb8c4f"
)


def digest(deployment):
    value = (deployment or {}).get("image", {}).get("imageDigest")
    if not isinstance(value, str) or not re.fullmatch("sha256:[0-9a-f]{64}", value):
        raise health.HealthError("Missing immutable deployment identity")
    return value


def replace_efi(directory, files):
    """Stage every file on the ESP before replacing any active path."""
    staged = {}
    try:
        for name, source in files.items():
            target = directory / name
            data = source.read_bytes()
            if not data.startswith(b"MZ") or not target.is_file():
                raise health.HealthError("Unexpected EFI boot layout")
            if target.read_bytes() == data:
                continue
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
                staged[target] = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        for target, temporary in staged.items():
            os.replace(temporary, target)
            fd = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        for temporary in staged.values():
            temporary.unlink(missing_ok=True)


def system_esp():
    # All three sources are in /usr on the UKI-authenticated composefs root.
    # Never take an executable or certificate from a writable staging location.
    esp = Path(
        health.command(["bootctl", "--print-esp-path"], time.monotonic() + 10).strip()
    )
    if (
        esp not in (Path("/efi"), Path("/boot"), Path("/boot/efi"))
        or not esp.is_mount()
    ):
        raise health.HealthError("Cannot identify mounted system ESP")
    if (esp / "mertensia-mok.der").read_bytes() != (
        health.TRUST / "mok.der"
    ).read_bytes():
        raise health.HealthError("Boot certificate change requires owner enrollment")
    return esp


def arm_trial(status):
    """Give the new UKI three boot attempts. Leave the fallback uncounted."""
    directory = system_esp() / "loader/entries.staged"
    entries = list(directory.glob("*.conf"))
    if len(entries) != 2:
        raise health.HealthError("Expected exactly two staged bootc entries")

    def find_entry(deployment, priority):
        verity = deployment["composefs"]["verity"]
        if not re.fullmatch("[0-9a-f]{128}", verity):
            raise health.HealthError("Invalid composefs identity")
        expected = "/EFI/Linux/bootc/bootc_composefs-" + verity + ".efi"
        for entry in entries:
            fields = [line.split() for line in entry.read_text().splitlines()]
            if ["uki", expected] in fields and any(
                len(pair) == 2
                and pair[0] == "sort-key"
                and pair[1].endswith("-" + priority)
                for pair in fields
            ):
                return entry
        raise health.HealthError("Missing staged UKI or incorrect boot priority")

    candidate = find_entry(status["staged"], "0")
    previous = find_entry(status["booted"], "1")
    if candidate == previous or any("+" in entry.stem for entry in entries):
        raise health.HealthError("Ambiguous boot count state")
    trial = candidate.with_name(candidate.stem + "+3.conf")
    candidate.rename(trial)
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    health.atomic_json(
        STATE, {"healthy": digest(status["booted"]), "trial": digest(status["staged"])}
    )


def refresh_esp():
    esp = system_esp()
    pairs = list(Path("/usr/lib/efi/shim").glob("*/EFI/fedora"))
    if len(pairs) != 1:
        raise health.HealthError("Expected one packaged shim and MokManager pair")
    replace_efi(
        esp / "EFI/BOOT",
        {
            "grubx64.efi": Path("/usr/lib/systemd/boot/efi/systemd-bootx64.efi.signed"),
            "mmx64.efi": pairs[0] / "mmx64.efi",
            "BOOTX64.EFI": pairs[0] / "shimx64.efi",
        },
    )


def accept_boot():
    if not health.sealed_boot():
        raise health.HealthError("Expected sealed boot")
    status = json.loads(
        health.command(["bootc", "status", "--json"], time.monotonic() + 10)
    )["status"]
    current = digest(status["booted"])
    if status["booted"]["composefs"]["missingVerityAllowed"] is not False:
        raise health.HealthError("Expected strict composefs verification")
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    good = state.get("healthy")
    try:
        health.check_desktop()
    except health.HealthError:
        # A broken first install, a manually selected deployment, or two bad
        # boots must never cause an endless alternation between deployments.
        if (
            not good
            or current == good
            or state.get("pending")
            or status.get("staged")
            or status.get("rollbackQueued")
            or not status.get("rollback")
            or digest(status["rollback"]) != good
        ):
            print(
                "No safe automatic fallback, manual intervention required", flush=True
            )
            raise
        subprocess.run(["bootc", "rollback"], check=True, timeout=60)
        health.atomic_json(STATE, {"healthy": good, "pending": current})
        subprocess.run(["systemctl", "--no-block", "reboot"], check=True, timeout=10)
        raise
    refresh_esp()
    # Confirm only the entry selected by systemd-boot. Its EFI variable is
    # absent on ordinary boots, including automatic fallback.
    if BOOT_COUNT.exists():
        subprocess.run(
            ["/usr/lib/systemd/systemd-bless-boot", "good"], check=True, timeout=20
        )
        print("Confirmed sealed boot trial", flush=True)
    exhausted = (
        state.get("trial")
        and current == good
        and any((system_esp() / "loader/entries").glob("bootc_*+0-*.conf"))
    )
    if (state.get("pending") or exhausted) and current == good:
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        health.atomic_json(
            health.EVENT,
            {
                "version": 1,
                "event_id": "rollback-" + boot_id,
                "boot_id": boot_id,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "restored_image_digest": current,
            },
        )
    health.atomic_json(STATE, {"healthy": current})
