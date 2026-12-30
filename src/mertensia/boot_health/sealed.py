"""Accept sealed deployments and recover to a previously healthy image."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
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


def system_esp():
    # Compare the writable enrollment copy with the UKI-authenticated root.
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


def confirm_trial(esp, booted):
    verity = booted["composefs"].get("verity", "")
    if not re.fullmatch("[0-9a-f]{128}", verity):
        raise health.HealthError("Invalid trial identity")
    expected = ["uki", f"/EFI/Linux/bootc/bootc_composefs-{verity}.efi"]
    directory = esp / "loader/entries"

    def matching_entry():
        matches = [
            entry
            for entry in directory.glob("bootc_*.conf")
            if expected in [line.split() for line in entry.read_text().splitlines()]
        ]
        if len(matches) != 1:
            raise health.HealthError("Cannot identify the selected trial")
        return matches[0]

    entry = matching_entry()
    if "+" in entry.stem:
        if not BOOT_COUNT.exists():
            raise health.HealthError("Missing boot counter for active trial")
        subprocess.run(
            ["/usr/lib/systemd/systemd-bless-boot", "good"], check=True, timeout=20
        )
        if matching_entry().name != entry.stem.split("+")[0] + ".conf":
            raise health.HealthError("Trial counter was not cleared")
    # An interruption after blessing but before saving STATE is recoverable.
    print("Confirmed sealed boot trial", flush=True)


def accept_boot():
    if not health.sealed_boot():
        raise health.HealthError("Expected sealed boot")
    # Reading deployment metadata on a cold rollback boot can exceed the
    # five-second probe budget. Keep this one-shot read bounded independently.
    status = json.loads(health.command(["bootc", "status", "--json"], timeout=20))[
        "status"
    ]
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
    # Never replace shared firmware executables as part of an OS trial.
    # Both deployments depend on the chain installed by the trusted ISO.
    esp = system_esp()
    if state.get("trial") == current or BOOT_COUNT.exists():
        confirm_trial(esp, status["booted"])
    exhausted = (
        state.get("trial")
        and current == good
        and any((esp / "loader/entries").glob("bootc_*+0-*.conf"))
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
    if current == good and state.get("trial") and not exhausted:
        # A manual fallback before exhaustion must retain the trial record.
        return
    health.atomic_json(STATE, {"healthy": current})
