#!/usr/bin/python3
"""Fixed test operations inside a disposable QEMU guest; no remote shell."""

from __future__ import annotations

import base64
import ctypes
import ctypes.util
import configparser
from contextlib import contextmanager
import fcntl
import grp
import json
import os
import pwd
import pty
import select
import re
import shutil
import shlex
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path


CONTRACT_PATH = Path("/usr/share/mertensia-integration/contract.json")
if not CONTRACT_PATH.exists():
    CONTRACT_PATH = Path(__file__).with_name("contract.json")
CONTRACT = json.loads(CONTRACT_PATH.read_text())
PORT = Path("/dev/virtio-ports") / CONTRACT["channel"]
GUARD = Path("/sys/firmware/qemu_fw_cfg/by_name") / CONTRACT["fw_cfg_name"] / "raw"
TOKEN = CONTRACT["token"].encode()
DISK = "/dev/vda"
SERIAL = CONTRACT["disk_serial"]
ROLE = Path("/usr/share/mertensia-integration/role")
if not ROLE.exists():
    ROLE = Path(__file__).with_name("role")
ACCOUNT = "integration_admin"
SECOND_ACCOUNT = "integration_user"
ROTATION_ACCOUNT = "integration_rotation"


def sealed_boot():
    return any(
        arg.startswith("composefs.digest=")
        for arg in Path("/proc/cmdline").read_text().split()
    )


def root_partition(sealed):
    return "/dev/vda2" if sealed else "/dev/vda3"


def verify_sealed_policy(metadata, booted, cmdline):
    deployment = booted.get("composefs") or {}
    digest = deployment.get("verity", "")
    require(
        deployment.get("bootType") == "Uki"
        and deployment.get("bootloader") == "systemd"
        and deployment.get("missingVerityAllowed") is False
        and re.fullmatch("[0-9a-f]{128}", digest)
        and "composefs.digest=v1-sha512-12:" + digest in cmdline.split(),
        "expected a strict sealed UKI matching the booted deployment",
    )
    tokens = list(metadata["tokens"].values())
    require(
        len(metadata["keyslots"]) == 2
        and len(tokens) == 1
        and tokens[0].get("type") == "systemd-tpm2"
        and tokens[0].get("tpm2-pcrs") == [7, 12, 13]
        and tokens[0].get("tpm2_pubkey_pcrs") == [11],
        "unexpected sealed TPM policy",
    )


def reseal(recovery_key, check_trial=False, setup_password=None):
    require(
        role() == "payload" and secure_boot() and sealed_boot(),
        "expected a sealed guest",
    )
    wait_for_gdm()
    health = boot_health()
    require(health["healthy"], "sealed boot did not pass desktop health")
    if check_trial:
        entries = list(Path("/boot/loader/entries").glob("bootc_*.conf"))
        require(
            "Confirmed sealed boot trial" in health["journal"]
            and len(entries) == 1
            and "+" not in entries[0].stem,
            "sealed trial counter was not cleared",
        )
    if setup_password is not None:
        require(check_trial, "expected initial setup")
        result = create_accounts(setup_password, recovery_key=recovery_key)
    else:
        interactive_reseal(recovery_key)
        result = {}
    return dict(result, resealed=True, remeasured_objects=check_verity_warnings())


def interactive_reseal(recovery_key):
    pid, fd = pty.fork()
    if not pid:
        os.execv("/usr/bin/mertensia-reseal-root", ["mertensia-reseal-root"])
    try:
        pending = b""
        sent = False
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if not select.select([fd], [], [], 1)[0]:
                continue
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            pending = (pending + chunk)[-4096:]
            if not sent and b"root recovery key:" in pending:
                os.write(fd, recovery_key.encode() + b"\n")
                sent = True
        else:
            os.kill(pid, 9)
    finally:
        os.close(fd)
        _, status_code = os.waitpid(pid, 0)
    require(sent and status_code == 0, "guest TPM reseal failed")


HEALTH_UNIT = "greenboot-healthcheck.service"
HEALTH_FAILURE = Path(
    "/etc/greenboot/check/required.d/00-mertensia-integration-local.sh"
)
EVENT = Path("/var/lib/mertensia/boot-health/recovery.json")
TEST_STATE = Path("/var/lib/mertensia-integration")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(argv, *, input_text=None, timeout=180):
    result = subprocess.run(
        argv,
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )
    if result.returncode:
        # Never include stdin (passwords/recovery keys) in diagnostics.
        raise RuntimeError(
            f"{Path(argv[0]).name} exited {result.returncode}: {result.stderr[-4000:]}"
        )
    return result.stdout.strip()


def guard_guest():
    require(os.geteuid() == 0, "the integration agent requires guest root")
    require(
        GUARD.read_bytes() in {TOKEN, TOKEN + b"\0"},
        "dedicated QEMU integration opt-in is absent",
    )
    require(
        run(["systemd-detect-virt", "--vm"]) in {"qemu", "kvm"}, "guest is not QEMU"
    )
    observed_serial = run(["lsblk", "-dnro", "SERIAL", DISK])
    require(
        observed_serial == SERIAL,
        f"test disk serial does not match (expected {SERIAL}, received {observed_serial})",
    )
    disks = json.loads(run(["lsblk", "--json", "-d", "-o", "PATH,TYPE,RO"]))[
        "blockdevices"
    ]
    require(
        {disk["path"] for disk in disks if disk["type"] == "disk" and not disk["ro"]}
        == {DISK},
        "guest must contain exactly one writable disk",
    )


def role():
    value = ROLE.read_text().strip()
    require(value in {"live", "payload"}, "invalid integration image role")
    return value


def wait_for_gdm(timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = subprocess.run(
            ["systemctl", "is-active", "gdm.service"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("GDM did not become active within the readiness timeout")


def status():
    return json.loads(run(["bootc", "status", "--json"]))


def boot_identity():
    data = status()
    booted = data.get("status", {}).get("booted")
    require(isinstance(booted, dict), "bootc has no booted deployment")
    image = booted.get("image", {})
    digest = image.get("imageDigest") or booted.get("ostree", {}).get("checksum")
    require(bool(digest), "bootc status has no deployment identity")
    return {
        "digest": digest,
        "image": image.get("image", {}).get("image", ""),
        "status": data,
    }


def secure_boot():
    values = list(Path("/sys/firmware/efi/efivars").glob("SecureBoot-*"))
    return bool(values) and all(
        len(path.read_bytes()) >= 5 and path.read_bytes()[4] == 1 for path in values
    )


def live_probe():
    require(role() == "live", "installation requires the integration live image")
    enforce = Path("/sys/fs/selinux/enforce")
    selinux_enforcing = enforce.is_file() and enforce.read_text().strip() == "1"
    require(selinux_enforcing, "live installer SELinux is not enforcing")
    wait_for_gdm()
    run(["systemctl", "is-active", "dbus.service"])
    for unit in (
        HEALTH_UNIT,
        "greenboot-set-rollback-trigger.service",
        "mertensia-boot-health-status.service",
        "bootc-fetch-apply-updates.timer",
        "bootc-fetch-apply-updates.service",
        "mertensia-update-status.service",
    ):
        masked = subprocess.run(
            ["systemctl", "is-enabled", unit],
            text=True,
            capture_output=True,
            timeout=10,
        )
        require(
            masked.stdout.strip() == "masked", f"live installer did not mask {unit}"
        )
    rows = run(["/usr/libexec/mertensia-installer-helper", "probe"]).splitlines()
    result = json.loads(rows[-1])
    require(result.get("ok") is True, f"installer requirements failed: {result}")
    listed = json.loads(
        run(["/usr/libexec/mertensia-installer-helper", "list-disks"]).splitlines()[-1]
    )
    require(
        any(disk["path"] == DISK for disk in listed["disks"]),
        "installer cannot select the test disk",
    )
    return {
        "requirements": result,
        "test_disk_visible": True,
        "selinux_enforcing": selinux_enforcing,
    }


def install_external_agent(recovery):
    """Instrument only the mutable configuration on the disposable QEMU disk."""
    run(
        ["cryptsetup", "open", "--key-file=-", root_partition(True), "test-agent"],
        input_text=recovery,
    )
    try:
        with tempfile.TemporaryDirectory(dir="/run") as root:
            run(["mount", "/dev/mapper/test-agent", root])
            try:
                [etc] = Path(root).glob("state/deploy/*/etc")
                require(etc.resolve() == etc, "unexpected configuration path")
                agent = etc / "mertensia-integration"
                agent.mkdir()
                shutil.copyfile(Path(__file__), agent / "agent.py")
                shutil.copyfile(CONTRACT_PATH, agent / "contract.json")
                shutil.copyfile(
                    "/usr/share/mertensia-integration/brave_probe.py",
                    agent / "brave_probe.py",
                )
                shutil.copyfile(
                    "/usr/share/mertensia-integration/add_test_policy.py",
                    agent / "add_test_policy.py",
                )
                (agent / "role").write_text("payload\n")
                units = etc / "systemd/system"
                name = "mertensia-integration.service"
                for unit in (name, "mertensia-integration-brave.service"):
                    text = (Path("/usr/lib/systemd/system") / unit).read_text()
                    (units / unit).write_text(
                        text.replace(
                            "/usr/libexec/mertensia-integration-agent",
                            "/etc/mertensia-integration/agent.py",
                        ).replace(
                            "/usr/share/mertensia-integration/brave_probe.py",
                            "/etc/mertensia-integration/brave_probe.py",
                        )
                    )
                (units / "multi-user.target.wants" / name).symlink_to("../" + name)
                (units / "bootc-fetch-apply-updates.timer").symlink_to("/dev/null")
                run(
                    [
                        "setfiles",
                        "-r",
                        str(etc.parent),
                        "/etc/selinux/targeted/contexts/files/file_contexts",
                        str(agent),
                        str(units),
                    ]
                )
            finally:
                run(["umount", root])
    finally:
        run(["cryptsetup", "close", "test-agent"])


def install(send, sealed=False, external_agent=False):
    live_probe()
    config = Path("/usr/lib/mertensia-installer/install.conf").read_text().splitlines()
    require(
        ("BOOT_LAYOUT=sealed-composefs" in config) == sealed,
        "wrong installer boot layout",
    )
    listed = json.loads(
        run(["/usr/libexec/mertensia-installer-helper", "list-disks"]).splitlines()[-1]
    )
    disk = next(disk for disk in listed["disks"] if disk["path"] == DISK)
    process = subprocess.Popen(
        [
            "/usr/libexec/mertensia-installer-helper",
            "install",
            "--disk",
            DISK,
            "--expected-disk",
            json.dumps(disk),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    recovery = None
    complete = False
    try:
        for line in process.stdout:
            event = json.loads(line)
            if event.get("event") == "recovery-key":
                recovery = event["key"]
                # The host keeps this in memory; it is omitted from JSON/JUnit logs.
                send({"type": "secret", "recovery_key": recovery})
                process.stdin.write("confirm-recovery\n")
                process.stdin.flush()
            elif event.get("event") == "error":
                raise RuntimeError(event.get("message", "installer returned an error"))
            else:
                send({"type": "progress", "event": event})
                complete = complete or event.get("event") == "complete"
        code = process.wait(timeout=180)
        require(
            code == 0 and complete and recovery is not None,
            "installer did not complete its recovery handshake",
        )
        require(
            Path("/sys/fs/selinux/enforce").read_text().strip() == "1",
            "SELinux enforcement changed during installation",
        )
        # Success must include cleanup, rather than merely an installed filesystem.
        require(
            not Path("/dev/mapper/mertensia-root").exists(),
            "installer left its root mapping open",
        )

        def mounted(node):
            return any(node.get("mountpoints") or []) or any(
                mounted(child) for child in node.get("children", [])
            )

        layout = json.loads(run(["lsblk", "--json", "-o", "PATH,MOUNTPOINTS", DISK]))
        require(
            not any(mounted(node) for node in layout["blockdevices"]),
            "installer left a test partition mounted",
        )
        metadata = json.loads(
            run(
                [
                    "cryptsetup",
                    "luksDump",
                    "--dump-json-metadata",
                    root_partition(sealed),
                ]
            )
        )
        require(
            len(metadata["keyslots"]) == (1 if sealed else 2)
            and (not sealed or not metadata["tokens"]),
            "installed volume retains an unexpected encryption keyslot",
        )
        if sealed:
            if external_agent:
                install_external_agent(recovery)
            # Force the real bootloader and systemd to exercise trial
            # confirmation, even for the first installation without an update.
            with tempfile.TemporaryDirectory(dir="/run") as esp:
                run(["mount", "-o", "nosuid,nodev,noexec", DISK + "1", esp])
                try:
                    entries = list((Path(esp) / "loader/entries").glob("bootc_*.conf"))
                    require(len(entries) == 1, "expected one initial sealed entry")
                    entry = entries[0]
                    entry.rename(entry.with_name(entry.stem + "+3.conf"))
                finally:
                    run(["umount", esp])
        return {
            "installed": True,
            "recovery_key_received": True,
            "target_cleaned_up": True,
        }
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)


def check_tpm_unlock(result, *, expect_tpm):
    if expect_tpm:
        require(
            result.returncode == 0,
            f"TPM unlock returned {result.returncode}: {result.stderr[-2000:]}",
        )
        return
    # Replacing the TPM can fail while loading the sealed key, before a
    # passphrase is available. libcryptsetup reports that as exit 1 rather
    # than the exit 2 used for an incorrect passphrase. Require the specific
    # key rejection diagnostic so missing plugins/devices or other failures
    # cannot satisfy this negative test.
    rejected = result.returncode in {1, 2} and any(
        message in result.stderr
        for message in (
            "TPM key integrity check failed",
            "Failed to unseal secret using TPM2: State not recoverable",
        )
    )
    require(
        rejected,
        f"Expected TPM key rejection, got exit {result.returncode}: {result.stderr[-2000:]}",
    )


def check_verity_warnings():
    journal = run(["journalctl", "-b", "-k", "-o", "cat", "--no-pager"])
    return verify_interrupted_reads(journal, Path("/sysroot/composefs/objects"))


def verify_interrupted_reads(journal, objects):
    # Only accept the observed interrupted descriptor lookup after measuring
    # and reading the exact content-addressed file through the kernel again.
    checked = []
    previous = ""
    for line in journal.splitlines():
        if "failed to load fs-verity info" in line:
            match = re.search(r"lower file '([0-9a-f]{126})'", line)
            require(
                match and "Error -4 getting verity descriptor size" in previous,
                "unexplained fs-verity metadata failure",
            )
            paths = list(objects.glob("??/" + match[1]))
            require(len(paths) == 1, "cannot identify interrupted composefs object")
            obj = paths[0]
            with obj.open("rb") as stream:
                # FS_IOC_MEASURE_VERITY on x86_64, SHA-512 output.
                result = bytearray(struct.pack("=HH", 0, 64) + bytes(64))
                fcntl.ioctl(stream, 0xC0046686, result)
                require(
                    struct.unpack_from("=HH", result) == (2, 64)
                    and result[4:].hex() == obj.parent.name + obj.name,
                    "composefs object has unexpected fs-verity digest",
                )
                while stream.read(1024 * 1024):
                    pass
            checked.append(obj.parent.name + obj.name)
        previous = line
    return checked


def root_checks(recovery_key, *, expect_tpm=True, expect_offline=False):
    require(role() == "payload", "installed test payload is not booted")
    require(secure_boot(), "Secure Boot is disabled in the installed system")
    require(
        Path("/dev/tpmrm0").exists() or Path("/dev/tpm0").exists(),
        "TPM disappeared after installation",
    )
    sealed = sealed_boot()
    source = ""
    # OSTree can expose / through composefs; its physical encrypted filesystem
    # remains mounted at /sysroot. Verify the backing mount in either layout.
    for target in ("/sysroot", "/"):
        result = subprocess.run(
            ["findmnt", "--nofsroot", "-nro", "SOURCE", "--mountpoint", target],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode == 0 and result.stdout.strip().startswith("/dev/mapper/"):
            source = result.stdout.strip()
            break
    require(
        source.startswith("/dev/mapper/"),
        "root was not unlocked into an encrypted mapping",
    )
    mapping = source.removeprefix("/dev/mapper/")
    mapped = run(["cryptsetup", "status", mapping])
    require(
        root_partition(sealed) in mapped,
        "root mapping does not use the disposable test disk",
    )
    features = run(["tune2fs", "-l", source])
    require(
        any(
            line.startswith("Filesystem features:") and "verity" in line.split()
            for line in features.splitlines()
        ),
        "encrypted root filesystem lacks fs-verity support",
    )
    require(
        Path("/sys/fs/selinux/enforce").read_text().strip() == "1",
        "installed SELinux is not enforcing",
    )
    if expect_offline:
        require(
            run(["nmcli", "networking"]).strip() == "disabled",
            "networking did not remain disabled across the offline boot",
        )
    if sealed:
        metadata = json.loads(
            run(
                ["cryptsetup", "luksDump", "--dump-json-metadata", root_partition(True)]
            )
        )
        verify_sealed_policy(
            metadata, status()["status"]["booted"], Path("/proc/cmdline").read_text()
        )
    else:
        require(
            "tpm2-device=auto" in Path("/etc/crypttab").read_text(),
            "installed crypttab lacks TPM unlock",
        )
    token = subprocess.run(
        [
            "cryptsetup",
            "open",
            "--test-passphrase",
            "--token-only",
            "--token-type",
            "systemd-tpm2",
            root_partition(sealed),
        ],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180,
    )
    check_tpm_unlock(token, expect_tpm=expect_tpm)
    with tempfile.NamedTemporaryFile(
        mode="w", dir="/run", prefix="integration-recovery-"
    ) as key:
        os.fchmod(key.fileno(), 0o600)
        key.write(recovery_key)
        key.flush()
        run(
            [
                "cryptsetup",
                "open",
                "--test-passphrase",
                "--disable-external-tokens",
                "--key-file",
                key.name,
                root_partition(sealed),
            ]
        )
    wait_for_gdm()
    health = boot_health()
    require(
        health["healthy"],
        "installed system did not pass Greenboot: " + json.dumps(health),
    )
    require(
        run(["systemctl", "is-active", "firewalld.service"]) == "active",
        "firewalld did not start at boot",
    )
    require(
        run(["firewall-cmd", "--get-default-zone"]) == "mertensia-public",
        "unexpected runtime firewall zone",
    )
    require(
        run(["firewall-cmd", "--list-services"]) == "dhcpv6-client",
        "unexpected services in the default firewall zone",
    )
    run(["nft", "list", "table", "inet", "firewalld"])
    return {
        "secure_boot": True,
        "selinux_enforcing": True,
        "firewall_active": True,
        "tpm_unlock": expect_tpm,
        "root_fsverity_supported": True,
        "remeasured_objects": check_verity_warnings() if sealed else [],
        "recovery_key_unlock": True,
        "gdm_active": True,
        "greenboot_healthy": True,
        "offline_checked": expect_offline,
        **boot_identity(),
    }


def health_fixture():
    guard_guest()
    require(role() == "payload", "health failure injection requires the test payload")
    mode = Path("/usr/share/mertensia-integration/health-mode").read_text().strip()
    if mode == "always":
        print("Injected persistent integration health-check failure", flush=True)
        return 1
    require(mode == "transient", "unexpected integration health fixture mode")
    TEST_STATE.mkdir(mode=0o700, exist_ok=True)
    marker = TEST_STATE / "transient-failed"
    revision = Path("/usr/share/mertensia-integration/revision").read_text()
    if marker.exists() and marker.read_text() == revision:
        return 0
    marker.write_text(revision)
    print("Injected one-time integration health-check failure", flush=True)
    return 1


def boot_health():
    require(role() == "payload", "health inspection requires the installed test system")
    # The sealed unit has a 240s start timeout. Allow an additional 30s for
    # startup ordering and polling during cold rollback boots.
    timeout = 270 if sealed_boot() else 180
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        output = run(
            ["systemctl", "show", HEALTH_UNIT, "--property=ActiveState,Result"],
            timeout=10,
        )
        state = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
        if state.get("ActiveState") in {"active", "failed"}:
            messages = run(
                [
                    "journalctl",
                    "-b",
                    "-u",
                    HEALTH_UNIT,
                    "--no-pager",
                    "-o",
                    "cat",
                    "-n",
                    "200",
                ],
                timeout=10,
            )
            healthy = (
                state["ActiveState"] == "active" and state.get("Result") == "success"
            )
            if healthy and not sealed_boot():
                fragment = (
                    Path("/usr/lib/bootupd/grub2-static/configs.d/08_greenboot.cfg")
                    .read_text()
                    .strip()
                )
                config = Path("/boot/grub2/grub.cfg").read_text()
                require(
                    fragment in config,
                    "installed GRUB configuration lacks the packaged Greenboot fragment",
                )
                require(
                    "grubenv" in config,
                    "installed GRUB does not load the persistent environment",
                )
                environment = run(
                    ["grub2-editenv", "/boot/grub2/grubenv", "list"], timeout=10
                )
                require(
                    "boot_success=1" in environment.splitlines(),
                    "Greenboot did not set boot success",
                )
                require(
                    not any(
                        line.startswith("boot_counter=")
                        for line in environment.splitlines()
                    ),
                    "healthy boot retained the retry counter",
                )
            return {
                "healthy": healthy,
                "manual_intervention": "manual intervention" in messages.lower(),
                "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                "journal": messages,
                **boot_identity(),
            }
        time.sleep(1)
    raise RuntimeError(f"Greenboot did not settle within {timeout} seconds")


def recovery_event():
    health = boot_health()
    require(health["healthy"], "cannot confirm recovery on an unhealthy boot")
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        if EVENT.exists():
            event = json.loads(EVENT.read_text())
            if event.get("boot_id") == health["boot_id"]:
                require(
                    event.get("restored_image_digest") == health["digest"],
                    "recovery event names the wrong image",
                )
                require(
                    EVENT.stat().st_mode & 0o777 == 0o644,
                    "recovery event is not readable by the desktop",
                )
                return event
        time.sleep(1)
    raise RuntimeError(
        "successful fallback did not publish a current-boot recovery event"
    )


def set_local_health_failure(enabled):
    require(
        role() == "payload" and isinstance(enabled, bool),
        "invalid health failure request",
    )
    if enabled:
        require(not HEALTH_FAILURE.exists(), "local health fixture already exists")
        HEALTH_FAILURE.parent.mkdir(parents=True, exist_ok=True)
        HEALTH_FAILURE.write_text(
            "#!/usr/bin/bash\necho 'Injected integration failure in every deployment'\nexit 1\n"
        )
        HEALTH_FAILURE.chmod(0o755)
    else:
        HEALTH_FAILURE.unlink(missing_ok=True)
    return {"local_health_failure": enabled}


@contextmanager
def writable_mount(mountpoint, *, bind=False):
    options = (
        run(["findmnt", "-nro", "OPTIONS", "--mountpoint", mountpoint])
        .strip()
        .split(",")
    )
    readonly = "ro" in options
    remount = "remount,bind" if bind else "remount"
    if readonly:
        run(["mount", "-o", f"{remount},rw", mountpoint])
    try:
        yield
    finally:
        if readonly:
            run(["mount", "-o", f"{remount},ro", mountpoint])


def stage_grub_failure(image):
    """Break only the staged test BLS entry; leave signed kernel bytes intact."""
    result = stage_upgrade(image)
    staged = status()["status"]["staged"]
    checksum = staged["ostree"]["checksum"]
    require(
        isinstance(checksum, str) and re.fullmatch(r"[a-f0-9]{64}", checksum),
        "invalid staged checksum",
    )
    # Use upstream arming before explicit finalization, just as its shutdown
    # service does. This lets the fixed test operation alter the resulting BLS.
    run(["/usr/libexec/greenboot/greenboot", "set-rollback-trigger"])
    run(["ostree", "admin", "finalize-staged"], timeout=180)

    def deployment_checksum(path):
        for line in path.read_text().splitlines():
            if line.startswith("options "):
                for option in shlex.split(line[len("options ") :]):
                    if option.startswith("ostree=/ostree/"):
                        target = (
                            Path("/sysroot") / option.removeprefix("ostree=/")
                        ).resolve()
                        return target.name.partition(".")[0]
        return None

    entries = [
        path
        for path in Path("/boot/loader/entries").glob("*.conf")
        if deployment_checksum(path) == checksum
    ]
    require(len(entries) == 1, "could not uniquely identify the staged test BLS entry")
    entry = entries[0]
    text = entry.read_text()
    require(
        any(line.startswith("linux ") for line in text.splitlines()),
        "staged BLS has no linux directive",
    )
    TEST_STATE.mkdir(mode=0o700, exist_ok=True)
    backup = TEST_STATE / "grub-entry.json"
    require(not backup.exists(), "a GRUB failure fixture is already pending")
    backup.write_text(json.dumps({"name": entry.name, "text": text}))
    with writable_mount("/boot"):
        entry.write_text(
            "\n".join(
                "linux /mertensia-integration-missing-kernel"
                if line.startswith("linux ")
                else line
                for line in text.splitlines()
            )
            + "\n"
        )
    return result | {"grub_failure_staged": True}


def restore_grub_entry():
    backup = TEST_STATE / "grub-entry.json"
    value = json.loads(backup.read_text())
    require(Path(value["name"]).name == value["name"], "invalid test BLS backup")
    linux = next(
        line for line in value["text"].splitlines() if line.startswith("linux ")
    )
    with writable_mount("/boot"):
        for path in Path("/boot/loader/entries").glob("*.conf"):
            text = path.read_text()
            if "linux /mertensia-integration-missing-kernel" in text:
                path.write_text(
                    text.replace("linux /mertensia-integration-missing-kernel", linux)
                )
    backup.unlink()
    return {"grub_entry_restored": True}


def account_request(user, password, *, firstboot, recovery_key=None):
    data = {
        "username": user,
        "real_name": "Integration Test",
        "password": password,
        "firstboot": firstboot,
        "admin": firstboot,
    }
    if firstboot:
        data.update(
            hostname="mertensia-integration",
            locale="en_US.UTF-8",
            timezone="UTC",
            keymap="us",
        )
        if recovery_key is not None:
            wrong = ("A" if recovery_key[0] != "A" else "B") + recovery_key[1:]
            reply = account_helper(
                "mertensia-setup",
                dict(data, recovery_key=wrong),
                expect_denial="Could not verify the recovery key",
            )
            require(
                reply.get("event") == "unlock-error", "expected a retryable key error"
            )
            require(
                not Path("/var/lib/mertensia/firstboot-complete").exists(),
                "wrong key completed setup",
            )
            data["recovery_key"] = recovery_key
    return account_helper("mertensia-setup" if firstboot else ACCOUNT, data)


def account_helper(caller, data, *, expect_denial=None):
    environment = os.environ.copy()
    # This root-only test fixture exercises the real helper's caller/lifecycle
    # handling. GUI polkit authorization remains a separate manual UI check.
    environment["PKEXEC_UID"] = str(pwd.getpwnam(caller).pw_uid)
    result = subprocess.run(
        ["/usr/libexec/mertensia-accounts-helper"],
        input=json.dumps(data) + "\n",
        text=True,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=300,
    )
    reply = json.loads(result.stdout.splitlines()[-1])
    if expect_denial is not None:
        require(
            result.returncode == 1
            and reply.get("ok") is False
            and expect_denial in reply.get("message", ""),
            f"expected account helper denial: {expect_denial}",
        )
        return reply
    require(
        result.returncode == 0
        and reply.get("ok") is True
        and reply.get("username") == data["username"],
        f"account helper failed during {data.get('operation', 'creation')}",
    )
    return reply


def create_accounts(password, *, recovery_key=None):
    require(role() == "payload", "accounts must be created in the installed payload")
    first = account_request(
        ACCOUNT, password, firstboot=True, recovery_key=recovery_key
    )
    require(
        first.get("firstboot") is True, "initial request was not handled as first boot"
    )
    second = account_request(SECOND_ACCOUNT, password, firstboot=False)
    require(
        second.get("firstboot") is False,
        "additional account used first-boot privileges",
    )
    return {"initial_admin_created": True, "additional_user_created": True}


def pam_authenticate(user, password, *, expect_success=True):
    """Authenticate via GDM's real PAM stack, without faking a GUI login."""
    pam = ctypes.CDLL(ctypes.util.find_library("pam"))
    libc = ctypes.CDLL(ctypes.util.find_library("c"))

    class Message(ctypes.Structure):
        _fields_ = [("style", ctypes.c_int), ("text", ctypes.c_char_p)]

    class Response(ctypes.Structure):
        _fields_ = [("text", ctypes.c_char_p), ("code", ctypes.c_int)]

    callback_type = ctypes.CFUNCTYPE(
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.POINTER(Message)),
        ctypes.POINTER(ctypes.POINTER(Response)),
        ctypes.c_void_p,
    )
    libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
    libc.calloc.restype = ctypes.c_void_p
    libc.strdup.argtypes = [ctypes.c_char_p]
    libc.strdup.restype = ctypes.c_void_p
    libc.free.argtypes = [ctypes.c_void_p]

    @callback_type
    def conversation(count, messages, responses, _data):
        pointer = libc.calloc(count, ctypes.sizeof(Response))
        if not pointer:
            return 5  # PAM_BUF_ERR
        result = ctypes.cast(pointer, ctypes.POINTER(Response))
        for index in range(count):
            style = messages[index].contents.style
            if style in {1, 2}:  # PAM_PROMPT_ECHO_OFF / PAM_PROMPT_ECHO_ON
                value = password if style == 1 else user
                result[index].text = ctypes.cast(
                    libc.strdup(value.encode()), ctypes.c_char_p
                )
            elif style not in {3, 4}:  # PAM_ERROR_MSG / PAM_TEXT_INFO
                for allocated in range(index):
                    raw = ctypes.cast(
                        ctypes.byref(result[allocated]), ctypes.POINTER(ctypes.c_void_p)
                    )[0]
                    if raw:
                        libc.free(raw)
                libc.free(pointer)
                return 6  # PAM_CONV_ERR
        responses[0] = result
        return 0

    class Conversation(ctypes.Structure):
        _fields_ = [("callback", callback_type), ("data", ctypes.c_void_p)]

    pam.pam_start.argtypes = [
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.POINTER(Conversation),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    pam.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
    pam.pam_acct_mgmt.argtypes = [ctypes.c_void_p, ctypes.c_int]
    pam.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
    handle = ctypes.c_void_p()
    conv = Conversation(conversation, None)
    code = pam.pam_start(
        b"gdm-password", user.encode(), ctypes.byref(conv), ctypes.byref(handle)
    )
    require(code == 0, f"PAM initialization failed ({code})")
    try:
        code = pam.pam_authenticate(handle, 0)
        if not expect_success:
            require(
                code in {7, 11},
                f"wrong password did not produce a PAM authentication rejection for {user} ({code})",
            )
            return
        require(code == 0, f"GDM PAM authentication failed for {user} ({code})")
        code = pam.pam_acct_mgmt(handle, 0)
        require(code == 0, f"GDM PAM account validation failed for {user} ({code})")
    finally:
        pam.pam_end(handle, code)


def login_checks(password, *, check_wrong_password=False):
    import dbus

    deadline = time.monotonic() + 90
    while (
        not Path("/var/lib/mertensia/setup-account-disabled").exists()
        and time.monotonic() < deadline
    ):
        time.sleep(1)
    require(
        Path("/var/lib/mertensia/firstboot-complete").exists(),
        "first-boot marker is absent",
    )
    require(
        Path("/var/lib/mertensia/setup-account-disabled").exists(),
        "setup account retirement did not finish",
    )
    gdm = Path("/etc/gdm/custom.conf").read_text()
    require("AutomaticLoginEnable=False" in gdm, "setup autologin remains enabled")
    if Path("/usr/share/wayland-sessions/plasma.desktop").is_file():
        require("FallbackSession=plasma" in gdm, "setup did not select Plasma")
        require(
            Path("/usr/bin/startplasma-wayland").is_file(),
            "missing Plasma session launcher",
        )
    # AccountsService used to count all shadow entries (including system
    # accounts) toward its 50-user homed enumeration limit. Exercise the real
    # daemon above that boundary, even if the base image has fewer entries.
    for index in range(64):
        if len(Path("/etc/shadow").read_text().splitlines()) >= 64:
            break
        name = f"integration_svc_{index}"
        try:
            pwd.getpwnam(name)
        except KeyError:
            run(
                [
                    "useradd",
                    "--system",
                    "--no-create-home",
                    "--shell",
                    "/usr/sbin/nologin",
                    name,
                ]
            )
    require(
        len(Path("/etc/shadow").read_text().splitlines()) >= 64,
        "shadow enumeration fixture is incomplete",
    )
    run(["systemctl", "restart", "accounts-daemon.service"])
    run(["systemctl", "start", "mertensia-login-users.service"])
    bus = dbus.SystemBus()
    manager = dbus.Interface(
        bus.get_object("org.freedesktop.Accounts", "/org/freedesktop/Accounts"),
        "org.freedesktop.Accounts",
    )
    # Even privileged callers must use the encrypted-home account helper.
    # GNOME's Unlock meta-action implies AccountsService administration.
    try:
        manager.CreateUser(
            "integration_unencrypted", "Must Not Be Created", dbus.Int32(0)
        )
    except dbus.DBusException as error:
        require(
            error.get_dbus_name() == "org.freedesktop.Accounts.Error.NotSupported",
            "AccountsService rejected traditional creation for an unexpected reason",
        )
    else:
        raise RuntimeError(
            "AccountsService allowed traditional unencrypted account creation"
        )
    cached = set()
    for path in manager.ListCachedUsers():
        props = dbus.Interface(
            bus.get_object("org.freedesktop.Accounts", path),
            "org.freedesktop.DBus.Properties",
        )
        values = props.GetAll("org.freedesktop.Accounts.User")
        name = str(values["UserName"])
        if name in (ACCOUNT, SECOND_ACCOUNT):
            require(
                not values["SystemAccount"] and not values["Locked"],
                f"{name} is filtered out by GDM",
            )
            require(
                values["LocalAccount"], f"{name} was not enumerated as a local home"
            )
        cached.add(name)
    for user in (ACCOUNT, SECOND_ACCOUNT):
        require(user in cached, f"{user} is absent from GDM's AccountsService cache")
        public = json.loads(run(["homectl", "inspect", "--json=short", user]))
        require(
            public.get("storage") == "luks", f"{user} does not have an encrypted home"
        )
        require(
            public.get("fileSystemType") == "ext4",
            f"{user} home filesystem is unexpected",
        )
        require(
            ("wheel" in public.get("memberOf", [])) == (user == ACCOUNT),
            "account privileges are wrong",
        )
        # Match polkit's administrator enumeration, not only homed's record or
        # initgroups(). Without NSS group merging, wheel can appear empty here.
        require(
            (user in grp.getgrnam("wheel").gr_mem) == (user == ACCOUNT),
            f"NSS wheel enumeration is wrong for {user}",
        )
        pam_authenticate(user, password)
        if check_wrong_password:
            pam_authenticate(user, password + "-incorrect", expect_success=False)
            # Clear any failure tally before later reboot/update checks.
            pam_authenticate(user, password)
    if check_wrong_password:
        password_change_checks(password)
        account_management_checks()
        concurrent_home_checks(password)
    # A setup caller must no longer be able to create an administrator.
    environment = os.environ.copy()
    environment["PKEXEC_UID"] = str(pwd.getpwnam("mertensia-setup").pw_uid)
    denied_username = "integration_denied"
    denied_request = {
        "username": denied_username,
        "real_name": "Denied Test",
        "password": password,
        "firstboot": True,
        "admin": True,
        "hostname": "mertensia-integration",
        "locale": "en_US.UTF-8",
        "timezone": "UTC",
        "keymap": "us",
    }
    denied = subprocess.run(
        ["/usr/libexec/mertensia-accounts-helper"],
        input=json.dumps(denied_request) + "\n",
        text=True,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    reply = json.loads(denied.stdout.splitlines()[-1])
    require(
        denied.returncode != 0
        and "initial setup is already complete" in reply.get("message", ""),
        "retired setup caller did not receive a lifecycle authorization denial",
    )
    missing = subprocess.run(
        ["homectl", "inspect", denied_username],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
    )
    require(missing.returncode != 0, "retired setup caller created an account")
    run(["systemctl", "is-active", "gdm.service"])
    return {
        "encrypted_homes": True,
        "admin_and_user_privileges": True,
        "gdm_pam_authentication": True,
        "incorrect_password_check": check_wrong_password,
        "encrypted_home_password_change": check_wrong_password,
        "account_management": check_wrong_password,
        "concurrent_encrypted_homes": check_wrong_password,
        "login_users_cached": True,
        "setup_retired": True,
        "gdm_active": True,
    }


def wait_for_inactive_home(username, timeout=60):
    """Wait for homed to finish releasing the disposable PAM login."""
    import dbus

    manager = dbus.Interface(
        dbus.SystemBus().get_object("org.freedesktop.home1", "/org/freedesktop/home1"),
        "org.freedesktop.home1.Manager",
    )
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if manager.GetHomeByName(username, timeout=10)[1] == "inactive":
            return
        time.sleep(0.2)
    raise RuntimeError(
        "Disposable home did not become inactive after GDM PAM authentication"
    )


def concurrent_home_checks(password):
    """Keep both homes mounted as they would be during Switch User."""
    import dbus

    manager = dbus.Interface(
        dbus.SystemBus().get_object("org.freedesktop.home1", "/org/freedesktop/home1"),
        "org.freedesktop.home1.Manager",
    )
    run(["systemctl", "is-enabled", "mertensia-home-storage.timer"])
    run(["systemctl", "is-active", "mertensia-home-storage.timer"])
    users = (ACCOUNT, SECOND_ACCOUNT)
    root = Path("/var/home")

    def reservations():
        sizes = []
        for user in users:
            image = (root / (user + ".home")).stat()
            require(image.st_blocks * 512 >= image.st_size, "home space was released")
            sizes.append(image.st_size)
        fs = os.statvfs(root)
        require(fs.f_bavail * fs.f_frsize >= 4 * 1024**3, "system space exhausted")
        return sizes

    for user in users:
        wait_for_inactive_home(user)
    before = reservations()
    active = []
    try:
        for user in users:
            manager.ActivateHome(
                user, json.dumps({"password": [password]}), timeout=120
            )
            active.append(user)
        require(all((root / user).is_mount() for user in users), "missing active home")
        require(reservations() == before, "login resized an encrypted home")
    finally:
        for user in reversed(active):
            manager.DeactivateHome(user, timeout=120)
    require(reservations() == before, "logout resized an encrypted home")


def password_change_checks(password):
    """Exercise the desktop password change on a disposable standard account."""
    import secrets

    # The account lives only on the disposable test disk. The other fixtures
    # keep their original credentials for reboot, upgrade and rollback checks.
    username = ROTATION_ACCOUNT
    changed = "Z7!v" + secrets.token_hex(24)
    code = """import dbus, json, sys
sys.path.insert(0, '/usr/lib/mertensia/python')
from mertensia.accounts.client import AccountsClient
from mertensia.accounts.passwords import PamError
from mertensia.accounts.validation import RequestError
request = json.load(sys.stdin)
try:
    AccountsClient().change_password(request['username'], request['current'], request['new'])
except dbus.DBusException as error:
    sys.exit({
        'org.freedesktop.home1.HomeBusy': 21,
        'org.freedesktop.home1.AuthenticationLimitHit': 22,
        'org.freedesktop.DBus.Error.AccessDenied': 23,
    }.get(error.get_dbus_name(), 20))
except RequestError as error:
    if isinstance(error, PamError) or isinstance(error.__cause__, PamError):
        sys.exit(24)
    sys.exit(25)
except Exception:
    sys.exit(26)
"""
    account_request(username, password, firstboot=False)
    pam_authenticate(username, password)
    # pam_end drops the home reference before homed finishes unmounting it.
    # Wait before the one password-change request. Never retry a mutation.
    wait_for_inactive_home(username)
    result = subprocess.run(
        ["runuser", "--user", username, "--", "/usr/bin/python3", "-I", "-c", code],
        input=json.dumps({"username": username, "current": password, "new": changed}),
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=180,
    )
    # Never echo service diagnostics or the secret input into the report.
    failure = {
        20: "D-Bus request failed",
        21: "homed reported a busy home",
        22: "homed authentication limit reached",
        23: "D-Bus access denied",
        24: "PAM password change failed",
        25: "account request rejected or change unconfirmed",
        26: "unexpected client error",
    }.get(result.returncode, "runuser or client startup failed")
    require(
        result.returncode == 0,
        f"desktop encrypted-home password change exited {result.returncode}: {failure}",
    )
    pam_authenticate(username, password, expect_success=False)
    pam_authenticate(username, changed)


def account_management_checks():
    """Exercise administrative changes only on the disposable test accounts."""
    username = ROTATION_ACCOUNT
    wait_for_inactive_home(username)
    image = Path("/home") / (username + ".home")
    require(image.is_file(), "missing disposable encrypted home image")
    promote = {"operation": "set-admin", "username": username, "enabled": True}
    account_helper(SECOND_ACCOUNT, promote, expect_denial="not an administrator")
    account_helper(
        ACCOUNT,
        dict(promote, username=ACCOUNT, enabled=False),
        expect_denial="keep at least one enabled administrator",
    )
    account_helper(
        ACCOUNT,
        dict(promote, username=ACCOUNT, operation="set-locked"),
        expect_denial="cannot remove or disable",
    )

    # Seed one unrelated group so replacing all memberships cannot pass.
    run(["homectl", "update", "--offline", "--member-of=users", username])
    for enabled in (True, False):
        account_helper(ACCOUNT, dict(promote, enabled=enabled))
        record = json.loads(run(["homectl", "inspect", "--json=short", username]))
        groups = set(record.get("memberOf", []))
        require(
            "users" in groups and ("wheel" in groups) == enabled,
            "role change lost a group or did not change wheel membership",
        )
        require(
            (username in grp.getgrnam("wheel").gr_mem) == enabled,
            "role change was not reflected in NSS",
        )
    for enabled in (True, False):
        account_helper(ACCOUNT, dict(promote, operation="set-locked", enabled=enabled))
        record = json.loads(run(["homectl", "inspect", "--json=short", username]))
        require(
            record.get("locked", False) is enabled, "home lock state did not change"
        )

    remove = {"operation": "remove", "username": username}
    account_helper(
        ACCOUNT,
        dict(remove, confirm_username=SECOND_ACCOUNT),
        expect_denial="type the username",
    )
    require(image.is_file(), "incorrect confirmation removed the encrypted home")
    account_helper(ACCOUNT, dict(remove, confirm_username=username))
    require(not image.exists(), "confirmed deletion left the encrypted home image")


def persist_agent():
    require(
        role() == "payload", "only the installed disposable disk can persist its agent"
    )
    TEST_STATE.mkdir(mode=0o755, exist_ok=True)
    for source, name in (
        (Path(__file__), "agent.py"),
        (CONTRACT_PATH, "contract.json"),
        (ROLE, "role"),
    ):
        shutil.copyfile(source, TEST_STATE / name)
    name = "mertensia-integration.service"
    unit = (Path("/usr/lib/systemd/system") / name).read_text()
    unit = unit.replace(
        "/usr/libexec/mertensia-integration-agent", str(TEST_STATE / "agent.py")
    )
    # The fixture's default enablement link is dropped when OSTree merges /etc
    # into a production deployment. Use a new name so the unit and its link
    # are both carried forward as local additions.
    persistent_name = "mertensia-integration-persisted.service"
    (Path("/etc/systemd/system") / persistent_name).write_text(unit)
    probe_name = "mertensia-integration-brave.service"
    probe_source = "/usr/share/mertensia-integration/brave_probe.py"
    probe_path = TEST_STATE / "brave_probe.py"
    shutil.copyfile(Path(probe_source), probe_path)
    probe_unit = (Path("/usr/lib/systemd/system") / probe_name).read_text()
    (Path("/etc/systemd/system") / probe_name).write_text(
        probe_unit.replace(probe_source, str(probe_path))
    )
    run(["systemctl", "disable", name])
    run(["systemctl", "enable", persistent_name])
    run(["systemctl", "disable", "--now", "bootc-fetch-apply-updates.timer"])
    return {"agent_persisted": True}


def stage_upgrade(image):
    require(role() == "payload", "upgrade requires the installed system")
    require(
        isinstance(image, str) and image and not image.startswith("-"),
        "invalid upgrade image",
    )
    before = boot_identity()
    run(["bootc", "switch", "--enforce-container-sigpolicy", image], timeout=2400)
    staged = status().get("status", {}).get("staged")
    require(isinstance(staged, dict), "bootc did not stage the requested upgrade")
    return {
        "previous_digest": before["digest"],
        "staged_digest": staged["image"]["imageDigest"],
        "staged": True,
        "signature_policy_enforced": True,
    }


def stage_candidate(image, public_key=""):
    require(
        role() == "payload", "candidate upgrade requires the installed disposable guest"
    )
    repository = "ghcr.io/mertensiaos/mertensiaos"
    candidate = repository + "-integration"
    require(
        isinstance(image, str)
        and re.fullmatch(re.escape(candidate) + r"@sha256:[a-f0-9]{64}", image),
        "expected an exact integration candidate digest",
    )
    path = Path("/etc/containers/mertensia-bootc-policy.json")
    original = path.read_bytes()
    scopes = json.loads(original)
    rules = scopes["transports"]["docker"]
    require(
        image not in rules and candidate not in rules,
        "unexpected pre-existing candidate trust",
    )
    rules[image] = rules[repository]
    key = None
    if public_key:
        decoded = base64.b64decode(public_key, validate=True)
        require(
            decoded.startswith(b"-----BEGIN PUBLIC KEY-----")
            and b"PRIVATE KEY" not in decoded,
            "expected the disposable candidate public signing key",
        )
        key = Path("/etc/pki/containers/mertensia-candidate-test.pub")
        rules[image] = [
            {
                "type": "sigstoreSigned",
                "keyPath": str(key),
                "signedIdentity": {"type": "matchRepository"},
            }
        ]
    registries = Path("/etc/containers/registries.d/mertensia-candidate-test.yaml")
    with registries.open("x", encoding="utf-8") as entry:
        entry.write(
            f"docker:\n  {json.dumps(image)}:\n    use-sigstore-attachments: true\n"
        )
    key_created = False
    try:
        if key is not None:
            with key.open("xb") as entry:
                key_created = True
                entry.write(decoded)
        path.write_text(json.dumps(scopes) + "\n")
        result = stage_upgrade(image)
        require(
            result["staged_digest"] == image.partition("@")[2],
            "staged candidate digest changed",
        )
        return result
    finally:
        path.write_bytes(original)
        registries.unlink()
        if key_created:
            key.unlink(missing_ok=True)


def automatic_upgrade(image):
    """Point only the disposable booted origin at the signed fixture tag."""
    require(role() == "payload", "automatic update requires the installed system")
    require(
        isinstance(image, str) and "@" not in image and not image.startswith("-"),
        "a tagged fixture is required",
    )
    repository = image.rsplit(":", 1)[0]
    require(
        "integration" in repository.rsplit("/", 1)[-1],
        "automatic update requires an integration repository",
    )
    policy = json.loads(Path("/etc/containers/mertensia-bootc-policy.json").read_text())
    rules = policy.get("transports", {}).get("docker", {}).get(repository, [])
    require(
        any(rule.get("type") == "sigstoreSigned" for rule in rules),
        "fixture has no signature policy",
    )
    require(boot_health()["healthy"], "automatic update requires a healthy boot")
    run(["systemctl", "start", "mertensia-boot-health-status.service"])
    before = boot_identity()
    require(
        not before["status"]["status"].get("staged"),
        "automatic update requires no staged deployment",
    )
    if sealed_boot():
        target = before["status"]["status"]["booted"]["image"]["image"]
        require(
            target["image"] == image and target["signature"] == "containerPolicy",
            "sealed installer did not set the signed fixture target",
        )
        return run_automatic_update(before)
    ostree = before["status"]["status"]["booted"]["ostree"]
    deployment_root = Path("/sysroot/ostree/deploy").resolve()
    origin = (
        deployment_root
        / ostree["stateroot"]
        / "deploy"
        / f"{ostree['checksum']}.{ostree['deploySerial']}.origin"
    ).resolve(strict=True)
    require(
        origin.is_relative_to(deployment_root),
        "origin is outside the disposable deployment",
    )
    original = origin.read_bytes()
    config = configparser.ConfigParser(interpolation=None)
    config.read_string(original.decode())
    require(
        config.has_option("origin", "container-image-reference"),
        "booted deployment has no container origin",
    )
    restore_origin = False
    try:
        # Offline test installation tracks a local image. Changing only this
        # test origin exercises the unmodified production updater, including
        # its signature checks, instead of replacing bootc with a test command.
        config.set(
            "origin",
            "container-image-reference",
            "ostree-image-signed:docker://" + image,
        )
        # The backing filesystem also serves writable mounts such as /var.
        with writable_mount("/sysroot", bind=True), origin.open("w") as stream:
            restore_origin = True
            config.write(stream, space_around_delimiters=False)
        return run_automatic_update(before)
    finally:
        if restore_origin:
            with writable_mount("/sysroot", bind=True):
                origin.write_bytes(original)


def run_automatic_update(before):
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text()
    run(["systemctl", "start", "bootc-fetch-apply-updates.service"], timeout=3900)
    after = boot_identity()
    staged = after["status"]["status"].get("staged")
    published = json.loads(Path("/var/lib/mertensia/updates/status.json").read_text())
    require(
        isinstance(staged, dict),
        f"automatic service did not stage the signed fixture: {published.get('reason') or 'no reason reported'}",
    )
    require(
        after["digest"] == before["digest"]
        and Path("/proc/sys/kernel/random/boot_id").read_text() == boot_id,
        "automatic service changed the running deployment or restarted",
    )
    require(
        staged["image"]["image"]["signature"] == "containerPolicy",
        "automatic update bypassed signatures",
    )
    require(
        published["staged_digest"] == staged["image"]["imageDigest"],
        "desktop update status is incorrect",
    )
    if sealed_boot():
        trials = list(Path("/boot/loader/entries.staged").glob("bootc_*+3.conf"))
        require(
            len(trials) == 1 and not staged["downloadOnly"],
            "sealed update lacks a counted trial",
        )
    return {
        "staged_digest": staged["image"]["imageDigest"],
        "no_restart": True,
        "automatic_service": True,
        "signature_policy_enforced": True,
    }


def update_recovery_pause():
    event = recovery_event()
    run(["systemctl", "start", "mertensia-boot-health-status.service"])
    before = status()
    run(["systemctl", "start", "bootc-fetch-apply-updates.service"], timeout=60)
    public = json.loads(Path("/var/lib/mertensia/updates/status.json").read_text())
    require(
        public.get("recovery_pending") == event["event_id"],
        "automatic OS updates did not pause after recovery",
    )
    require(status() == before, "paused automatic updater modified deployments")
    resumed = json.loads(run(["mertensia-update", "resume"]).splitlines()[-1])
    require(
        resumed.get("recovery_pending") is None,
        "administrator acknowledgement did not resume updates",
    )
    require(status() == before, "resuming updates modified deployments")
    return {
        "paused_after_recovery": True,
        "no_deployment_changed": True,
        "administrator_resume": True,
    }


def reject_wrong_signer(image, *, automatic=False):
    """Prove the same signed update is rejected when its signer is wrong."""
    require(role() == "payload", "signature rejection requires the installed system")
    require(
        isinstance(image, str) and image and not image.startswith("-"),
        "invalid update image",
    )
    path = Path("/etc/containers/mertensia-bootc-policy.json")
    original = path.read_bytes()
    policy = json.loads(original)
    head, separator, tail = image.partition("@")[0].rpartition("/")
    require(
        bool(separator) and "integration" in tail,
        "negative signature test requires an integration repository",
    )
    repository = head + "/" + tail.partition(":")[0]
    scope = policy.get("transports", {}).get("docker", {}).get(repository)
    require(
        isinstance(scope, list)
        and any(rule.get("type") == "sigstoreSigned" for rule in scope),
        "integration repository has no signature verification rule",
    )
    staged_before = status()["status"].get("staged")
    expected_rejections = []
    with tempfile.NamedTemporaryFile(
        mode="w", dir="/run", prefix="integration-wrong-signer-"
    ) as key:
        for rule in scope:
            if "fulcio" in rule:
                rule["fulcio"]["buildSignerURI"] += "-wrong-signer"
                expected_rejections.append(
                    f'Required BuildSignerURI "{rule["fulcio"]["buildSignerURI"]}" not found'
                )
            elif rule.get("type") == "sigstoreSigned":
                private = run(
                    [
                        "openssl",
                        "genpkey",
                        "-algorithm",
                        "EC",
                        "-pkeyopt",
                        "ec_paramgen_curve:prime256v1",
                    ]
                )
                key.write(run(["openssl", "pkey", "-pubout"], input_text=private))
                key.flush()
                rule["keyPath"] = key.name
                expected_rejections.append(
                    "cryptographic signature verification failed"
                )
        try:
            # Preserve the inode's production SELinux label and file mode.
            path.write_text(json.dumps(policy) + "\n")
            operations = [["bootc", "switch", "--enforce-container-sigpolicy", image]]
            if automatic:
                operations.append(["bootc", "upgrade", "--download-only"])
            for operation in operations:
                failed = subprocess.run(
                    operation,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=2400,
                )
                require(
                    failed.returncode != 0
                    and any(reason in failed.stderr for reason in expected_rejections),
                    f"expected bootc to reject the incorrect signer, got exit {failed.returncode}: "
                    f"{failed.stderr.strip()[-4000:]}",
                )
                require(
                    status()["status"].get("staged") == staged_before,
                    "rejected update changed the staged deployment",
                )
        finally:
            path.write_bytes(original)
    return {
        "incorrect_signer_rejected": True,
        "no_deployment_staged": True,
        "original_trust_restored": True,
    }


def brave_checks():
    require(role() == "payload", "browser checks require the installed system")
    # Disposable account; never start a root browser or touch locked homed homes.
    name = "mertensia-browser-test"
    require(
        subprocess.run(["getent", "passwd", name], capture_output=True).returncode == 2,
        "browser fixture account already exists",
    )
    TEST_STATE.mkdir(parents=True, exist_ok=True)
    output = TEST_STATE / "brave-probe.json"
    output.unlink(missing_ok=True)
    unit = "mertensia-integration-brave.service"
    run(
        [
            "useradd",
            "--system",
            "--no-log-init",
            "--create-home",
            "--home-dir",
            "/var/lib/mertensia-integration/browser-home",
            name,
        ]
    )
    try:
        try:
            run(["systemctl", "start", unit], timeout=330)
        finally:
            # A detached browser helper can survive the probe itself.
            run(["systemctl", "stop", unit], timeout=30)
        return json.loads(output.read_text())
    finally:
        output.unlink(missing_ok=True)
        run(["userdel", "--remove", name])


def main():
    deadline = time.monotonic() + 120
    while not PORT.exists() and time.monotonic() < deadline:
        time.sleep(1)
    descriptor = os.open(PORT, os.O_RDWR)
    with (
        os.fdopen(os.dup(descriptor), "r", buffering=1) as incoming,
        os.fdopen(descriptor, "w", buffering=1) as outgoing,
    ):

        def send(message):
            outgoing.write(json.dumps(message, separators=(",", ":")) + "\n")
            outgoing.flush()

        try:
            guard_guest()
            guest_role = role()
        except Exception as error:
            # No request or secret has been read at startup. Publish only the
            # failed prerequisite, rather than waiting for a host-side timeout.
            send(
                {
                    "type": "startup-error",
                    "protocol": CONTRACT["protocol"],
                    "error": str(error),
                }
            )
            print(
                f"Integration agent startup failed: {error}",
                file=sys.stderr,
                flush=True,
            )
            return 1
        send({"type": "hello", "protocol": CONTRACT["protocol"], "role": guest_role})
        for line in incoming:
            request = json.loads(line)
            identifier = request["id"]
            command = request["command"]
            try:
                if command == "probe":
                    result = live_probe()
                elif command == "install":
                    result = install(
                        send,
                        request.get("sealed", False),
                        request.get("external_agent", False),
                    )
                elif command == "reseal":
                    result = reseal(
                        request["recovery_key"],
                        request.get("check_trial", False),
                        request.get("password"),
                    )
                elif command == "root-checks":
                    result = root_checks(
                        request["recovery_key"],
                        expect_tpm=request.get("expect_tpm", True),
                        expect_offline=request.get("expect_offline", False),
                    )
                elif command == "create-accounts":
                    result = create_accounts(request["password"])
                elif command == "login-checks":
                    result = login_checks(
                        request["password"],
                        check_wrong_password=request.get("check_wrong_password", False),
                    )
                elif command == "trust-test-repository":
                    require(
                        role() == "payload" and sealed_boot(),
                        "expected sealed test guest",
                    )
                    run(
                        [
                            "python3",
                            "/etc/mertensia-integration/add_test_policy.py",
                            "--image",
                            request["image"],
                            "--public-key-base64",
                            request["public_key"],
                        ]
                    )
                    result = {"test_policy_installed": True}
                elif command == "reject-update":
                    result = reject_wrong_signer(
                        request["image"], automatic=request.get("automatic", False)
                    )
                elif command == "persist-agent":
                    result = persist_agent()
                elif command == "upgrade":
                    result = stage_upgrade(request["image"])
                elif command == "upgrade-candidate":
                    result = stage_candidate(
                        request["image"], request.get("public_key", "")
                    )
                elif command == "automatic-upgrade":
                    result = automatic_upgrade(request["image"])
                elif command == "update-recovery-pause":
                    result = update_recovery_pause()
                elif command == "boot-health":
                    result = boot_health()
                elif command == "brave-checks":
                    result = brave_checks()
                elif command == "recovery-event":
                    result = recovery_event()
                elif command == "set-health-failure":
                    result = set_local_health_failure(request["enabled"])
                elif command == "stage-grub-failure":
                    result = stage_grub_failure(request["image"])
                elif command == "restore-grub-entry":
                    result = restore_grub_entry()
                elif command == "networking":
                    require(
                        role() == "payload" and isinstance(request["enabled"], bool),
                        "invalid network request",
                    )
                    run(["nmcli", "networking", "on" if request["enabled"] else "off"])
                    result = {"networking_enabled": request["enabled"]}
                elif command == "rollback":
                    require(
                        role() == "payload", "rollback requires the installed system"
                    )
                    run(["bootc", "rollback"])
                    result = {"rollback_staged": True}
                elif command == "poweroff":
                    # Queue shutdown outside this service's cgroup and leave
                    # time to acknowledge it over the agent connection.
                    run(
                        [
                            "systemd-run",
                            "--quiet",
                            "--on-active=1s",
                            "--timer-property=AccuracySec=1s",
                            "/usr/bin/systemctl",
                            "poweroff",
                            "--no-block",
                        ],
                        timeout=15,
                    )
                    send(
                        {
                            "type": "result",
                            "id": identifier,
                            "ok": True,
                            "result": {"poweroff": True},
                        }
                    )
                    return
                else:
                    raise RuntimeError(f"unsupported integration operation: {command}")
                send({"type": "result", "id": identifier, "ok": True, "result": result})
            except Exception as error:
                send(
                    {
                        "type": "result",
                        "id": identifier,
                        "ok": False,
                        "error": str(error),
                    }
                )


if __name__ == "__main__":
    sys.exit(health_fixture() if sys.argv[1:] == ["health-fixture"] else main())
