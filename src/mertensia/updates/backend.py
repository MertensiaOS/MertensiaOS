"""Stage bootc updates without restarting, after local boot acceptance."""

import argparse
import base64
import hashlib
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from mertensia.boot_health.backend import (
    TRUST,
    sealed_boot,
    EVENT,
    atomic_json,
    installed_system,
)


STATE = Path("/var/lib/mertensia/updates")
TRIAL_GUARD = Path("/run/mertensia-boot-trial-incomplete")
STATUS = STATE / "status.json"
ACKNOWLEDGEMENT = STATE / "acknowledgement.json"
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
RELEASE_REPOSITORY = "ghcr.io/mertensiaos/mertensiaos"
RELEASE_LABEL = "io.github.mertensiaos.release-order"
SHA256 = re.compile(r"[0-9a-f]{64}")


class UpdateError(RuntimeError):
    pass


def command(argv, timeout=15):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateError(f"{Path(argv[0]).name} unavailable or timed out") from error
    if result.returncode:
        # Full bootc diagnostics remain in its service journal, rather than in
        # public desktop state. Do not publish registry authentication details.
        raise UpdateError(
            f"{Path(argv[0]).name} exited with status {result.returncode}"
        )
    return result.stdout


def read_record(path):
    try:
        record = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    if not isinstance(record, dict):
        raise UpdateError(f"Invalid {path.name}")
    return record


def recovery_pending():
    event = read_record(EVENT)
    if not event and not EVENT.exists():
        return None
    if (
        event.get("version") != 1
        or not isinstance(event.get("event_id"), str)
        or not event["event_id"].startswith("rollback-")
        or not event.get("restored_image_digest")
    ):
        raise UpdateError("Invalid recovery event; automatic OS updates remain paused")
    acknowledged = read_record(ACKNOWLEDGEMENT).get("event_id")
    return event["event_id"] if event["event_id"] != acknowledged else None


def bootc_status():
    data = json.loads(
        command(["bootc", "status", "--json", "--format-version=1"], timeout=60)
    )
    status = data["status"]
    if not isinstance(status, dict) or not isinstance(status.get("booted"), dict):
        raise UpdateError("No booted bootc deployment")
    return status


def publish(status, reason=None):
    staged = status.get("staged")
    if staged and staged.get("downloadOnly"):
        staged = None
    digest = staged.get("image", {}).get("imageDigest") if staged else None
    attempt = read_record(STATE / "attempt.json")
    record = {
        "version": 1,
        "boot_id": BOOT_ID.read_text().strip(),
        "staged_digest": digest,
        "recovery_pending": recovery_pending(),
        "reason": reason if reason is not None else attempt.get("reason"),
        "booted": deployment_summary(status.get("booted")),
        "staged": deployment_summary(staged),
        "rollback_queued": bool(status.get("rollbackQueued")),
        "last_attempt": attempt.get("last_attempt"),
        "last_successful_check": attempt.get("last_successful_check"),
        "activity": attempt.get("activity")
        if attempt.get("boot_id") == BOOT_ID.read_text().strip()
        else None,
    }
    atomic_json(STATUS, record)
    return record


def deployment_summary(deployment):
    """Publish selected image metadata, never registry credentials or diagnostics."""
    image = (deployment or {}).get("image") or {}
    return {"digest": image.get("imageDigest"), "version": image.get("version")}


def record_attempt(activity, reason=None, *, successful=False):
    previous = read_record(STATE / "attempt.json")
    now = datetime.now(timezone.utc).isoformat()
    atomic_json(
        STATE / "attempt.json",
        {
            "boot_id": BOOT_ID.read_text().strip(),
            "activity": activity,
            "reason": reason,
            "last_attempt": now
            if activity in {"downloading", "deferred"}
            else previous.get("last_attempt"),
            "last_successful_check": now
            if successful
            else previous.get("last_successful_check"),
        },
    )


def healthy_boot():
    for unit in (
        "greenboot-healthcheck.service",
        "mertensia-boot-health-status.service",
    ):
        properties = command(
            [
                "systemctl",
                "show",
                unit,
                "--property=ActiveState,Result,ExecMainStartTimestampMonotonic",
            ]
        )
        state = dict(
            line.split("=", 1) for line in properties.splitlines() if "=" in line
        )
        if (
            state.get("ActiveState") != "active"
            or state.get("Result") != "success"
            or state.get("ExecMainStartTimestampMonotonic", "0") == "0"
        ):
            return False
    return True


def unmetered_network():
    # NetworkManager's global state is CONNECTED_GLOBAL=70.
    # NO=2 and GUESS_NO=4 are unmetered; UNKNOWN, YES and GUESS_YES defer.
    for property_name, expected in (("State", {"u 70"}), ("Metered", {"u 2", "u 4"})):
        output = command(
            [
                "busctl",
                "--system",
                "get-property",
                "org.freedesktop.NetworkManager",
                "/org/freedesktop/NetworkManager",
                "org.freedesktop.NetworkManager",
                property_name,
            ]
        )
        if output.strip() not in expected:
            return False
    return True


def skip_reason(status):
    if recovery_pending():
        return "Automatic OS updates are paused after recovery; run sudo mertensia-update resume"
    if status.get("staged") and not (
        tracked_download(status) or interrupted_download(status)
    ):
        return "An OS deployment is already staged"
    if status.get("rollbackQueued"):
        return "A manual rollback is queued"
    booted = status["booted"]
    image = booted.get("image", {}).get("image", {})
    reference = image.get("image", "")
    if image.get("transport") != "registry" or not reference or "@" in reference:
        return "The installed image does not follow a registry tag"
    if image.get("signature") != "containerPolicy":
        return "The installed image does not enforce the container signature policy"
    if booted.get("incompatible"):
        return "The deployment contains local changes incompatible with bootc"
    if not healthy_boot():
        return "Boot health and recovery collection have not completed successfully"
    if not unmetered_network():
        return "Waiting for an unmetered internet connection"
    return None


@contextmanager
def locked(*, blocking=True):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o755)
    with (STATE / "lock").open("a") as stream:
        os.chmod(stream.name, 0o600)
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError as error:
            raise UpdateError(
                "An OS update operation is already running. Try again when it finishes."
            ) from error
        yield


def official_reference(deployment):
    image = (deployment.get("image") or {}).get("image") or {}
    reference = image.get("image", "")
    if (
        image.get("transport") == "registry"
        and image.get("signature") == "containerPolicy"
        and (
            re.fullmatch(
                re.escape(RELEASE_REPOSITORY) + r"(?::[\w][\w.-]{0,127})?", reference
            )
            # A signed alternate channel must never bypass the sealed trial,
            # trust continuity or release ordering checks.
            or (sealed_boot() and reference and "@" not in reference)
        )
    ):
        return reference
    return None


def deployment_digest(deployment):
    digest = (deployment.get("image") or {}).get("imageDigest", "")
    if (
        not isinstance(digest, str)
        or not digest.startswith("sha256:")
        or not SHA256.fullmatch(digest[7:])
    ):
        raise UpdateError("Missing image digest for release verification")
    return digest


def download_intent(booted, reference):
    return {"reference": reference, "booted": deployment_digest(booted)}


def tracked_download(status):
    booted = status["booted"]
    reference = official_reference(booted)
    staged = status.get("staged") or {}
    return (
        reference is not None
        and staged.get("downloadOnly") is True
        and official_reference(staged) == reference
        and read_record(STATE / "download-intent.json")
        == download_intent(booted, reference)
    )


def interrupted_download(status):
    booted = status["booted"]
    reference = official_reference(booted)
    staged = status.get("staged") or {}
    target = (staged.get("image") or {}).get("image") or {}
    return (
        sealed_boot()
        and reference is not None
        and staged.get("downloadOnly") is True
        and target.get("transport") == "registry"
        and target.get("image") == reference
        and target.get("signature") is None
        and read_record(STATE / "download-intent.json")
        == download_intent(booted, reference)
    )


def authenticate_download(staged, reference):
    # A saved intent identifies our transaction but proves nothing about
    # the signature. Check the immutable manifest under bootc's own policy.
    repository = reference.rsplit("/", 1)
    repository[-1] = repository[-1].split(":", 1)[0]
    image = "/".join(repository) + "@" + deployment_digest(staged)
    with tempfile.TemporaryDirectory(dir=STATE) as destination:
        command(
            [
                "skopeo",
                "--policy",
                "/etc/containers/mertensia-bootc-policy.json",
                "copy",
                "--src-no-creds",
                "--preserve-digests",
                "--remove-signatures",
                "docker://" + image,
                "dir:" + destination,
            ],
            timeout=3600,
        )


def ostree_release_config(deployment):
    from gi.repository import GLib

    checksum = (deployment.get("ostree") or {}).get("checksum", "")
    if not isinstance(checksum, str) or not SHA256.fullmatch(checksum):
        raise UpdateError("Missing OSTree deployment checksum for release verification")
    variant = command(
        [
            "ostree",
            "show",
            "--repo=/sysroot/ostree/repo",
            "--print-metadata-key=ostree.container.image-config",
            checksum,
        ]
    )
    try:
        return GLib.Variant.parse(
            GLib.VariantType.new("s"), variant.strip(), None, None
        ).unpack()
    except GLib.Error as error:
        raise UpdateError(
            "Invalid release metadata in the verified deployment"
        ) from error


def release_order(deployment):
    composefs = deployment.get("composefs")
    if composefs is None:
        serialized = ostree_release_config(deployment)
    else:
        if (
            not isinstance(composefs, dict)
            or composefs.get("missingVerityAllowed") is not False
        ):
            raise UpdateError(
                "Composefs deployment requires strict fs-verity for automatic updates"
            )
        serialized = command(
            [
                "bootc",
                "internals",
                "cfs",
                "--system",
                "oci",
                "inspect",
                "--config",
                "@" + deployment_digest(deployment),
            ]
        )
    try:
        config = json.loads(serialized)
        order = (config.get("config", {}).get("Labels") or {}).get(RELEASE_LABEL)
    except (ValueError, TypeError, AttributeError) as error:
        raise UpdateError(
            "Invalid release metadata in the verified deployment"
        ) from error
    if sealed_boot():
        labels = config.get("config", {}).get("Labels") or {}
        expected = {
            "boot-layout": "sealed-composefs",
            "mok-certificate": base64.b64encode(
                (TRUST / "mok.der").read_bytes()
            ).decode(),
            "pcr-public-sha256": hashlib.sha256(
                (TRUST / "pcr.pem").read_bytes()
            ).hexdigest(),
        }
        if composefs is None or any(
            labels.get("io.github.mertensiaos." + key) != value
            for key, value in expected.items()
        ):
            raise UpdateError(
                "Sealed update changes boot trust. Owner enrollment is required."
            )
    if order is None:
        return (0, 0)
    if not isinstance(order, str) or not re.fullmatch(
        r"[1-9][0-9]{0,19}\.[1-9][0-9]{0,19}", order
    ):
        raise UpdateError("Invalid release order in the verified deployment")
    return tuple(map(int, order.split(".")))


def remember_release(deployment, *, candidate=False):
    path = STATE / "highest-release.json"
    previous = read_record(path)
    highest = previous.get("order", [0, 0])
    previous_digest = previous.get("digest")
    if (
        not isinstance(highest, list)
        or len(highest) != 2
        or any(type(value) is not int or value < 0 for value in highest)
        or previous
        and (
            not isinstance(previous_digest, str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", previous_digest)
        )
    ):
        raise UpdateError("Invalid saved release order")
    order = release_order(deployment)
    digest = deployment_digest(deployment)
    if candidate and (
        order == (0, 0)
        or order < tuple(highest)
        or order == tuple(highest)
        and digest != previous_digest
    ):
        raise UpdateError(
            "Automatic update rejected an older or conflicting signed release"
        )
    if order > tuple(highest):
        atomic_json(path, {"order": list(order), "digest": digest}, mode=0o600)


def bootc_upgrade(*options):
    try:
        result = subprocess.run(
            ["bootc", "upgrade", *options], timeout=3600, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise UpdateError("OS update download was interrupted or timed out") from error
    if result.returncode:
        raise UpdateError(f"OS update staging failed (bootc exit {result.returncode})")


def stage_official(status, reference):
    booted = status["booted"]
    remember_release(booted)
    rollback = status.get("rollback")
    if rollback and official_reference(rollback):
        remember_release(rollback)
    intent = STATE / "download-intent.json"
    if interrupted_download(status):
        authenticate_download(status["staged"], reference)
    else:
        atomic_json(intent, download_intent(booted, reference), mode=0o600)
        bootc_upgrade("--download-only")
        status = bootc_status()
    if status.get("staged"):
        staged = status["staged"]
        if (
            sealed_boot()
            and staged.get("downloadOnly") is True
            and not official_reference(staged)
        ):
            from mertensia.boot_health.origin import set_staged_policy

            target = staged["image"]["image"]
            if (
                target.get("transport") != "registry"
                or target.get("image") != reference
                or target.get("signature") is not None
                or official_reference(status["booted"]) != reference
                or deployment_digest(status["booted"]) != deployment_digest(booted)
            ):
                raise UpdateError("Unexpected sealed download origin")
            downloaded = deployment_digest(staged)
            try:
                set_staged_policy(staged, reference)
            except (KeyError, OSError, subprocess.SubprocessError) as error:
                raise UpdateError(
                    "Could not preserve signed composefs origin"
                ) from error
            status = bootc_status()
            if deployment_digest(status.get("staged") or {}) != downloaded:
                raise UpdateError("Downloaded manifest changed during origin repair")
        if not tracked_download(status):
            raise UpdateError(
                "Downloaded deployment changed before release verification"
            )
        remember_release(status["staged"], candidate=True)
        # A failed or interrupted trial setup must leave the previous EFI
        # entries active. The finalizer checks this volatile marker on shutdown.
        sealed_update = sealed_boot()
        if sealed_update:
            verified = deployment_digest(status["staged"])
            TRIAL_GUARD.touch(mode=0o600)
        bootc_upgrade("--from-downloaded")
        status = bootc_status()
        if sealed_update:
            from mertensia.boot_health import sealed
            from mertensia.boot_health.backend import HealthError

            try:
                staged = status.get("staged") or {}
                if (
                    staged.get("downloadOnly") is not False
                    or deployment_digest(staged) != verified
                    or official_reference(staged) != reference
                    or deployment_digest(status["booted"]) != deployment_digest(booted)
                ):
                    raise UpdateError("Staged image differs from the verified download")
                sealed.arm_trial(status)
                TRIAL_GUARD.unlink()
            except (HealthError, KeyError, TypeError, OSError, ValueError) as error:
                raise UpdateError(
                    "Boot counting failed. Activation blocked until the next boot."
                ) from error
    intent.unlink(missing_ok=True)
    return status


def stage():
    status = bootc_status()
    reason = skip_reason(status)
    if reason:
        print(reason, flush=True)
        record_attempt("deferred", reason)
        return publish(status, reason)
    # Inherit stdout/stderr so bootc's diagnostics go directly to the journal.
    # Never use --apply: the user's normal restart activates this deployment.
    record_attempt("downloading")
    publish(status)
    try:
        reference = official_reference(status["booted"])
        if reference:
            status = stage_official(status, reference)
        else:
            bootc_upgrade()
            status = bootc_status()
    except UpdateError as error:
        record_attempt("failed", str(error))
        publish(bootc_status())
        raise
    record_attempt("idle", successful=True)
    return publish(status)


def resume():
    # Resumption is an explicit acknowledgement, not an upgrade or a reboot.
    if not healthy_boot():
        raise UpdateError(
            "Wait for successful boot health and recovery collection before resuming"
        )
    event_id = recovery_pending()
    if event_id:
        atomic_json(ACKNOWLEDGEMENT, {"event_id": event_id}, mode=0o600)
    record_attempt("idle")
    return publish(bootc_status())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("stage", "status", "resume"))
    args = parser.parse_args(argv)
    try:
        if os.geteuid() != 0:
            if args.operation != "status":
                raise UpdateError("OS update operations require root")
            print(json.dumps(read_record(STATUS), sort_keys=True))
            return 0
        if not installed_system():
            print("Skipping OS updates outside the installed system")
            return 0
        with locked():
            if args.operation == "stage":
                record = stage()
            elif args.operation == "resume":
                record = resume()
            else:
                record = publish(bootc_status())
        print(json.dumps(record, sort_keys=True))
        return 0
    except (
        UpdateError,
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as error:
        print(f"MertensiaOS updates: {error}", flush=True)
        return 1
