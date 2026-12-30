"""Exercise the installed desktop notifier on a private container session bus."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Thread
import time

import dbus
from dbus.mainloop.glib import DBusGMainLoop
import dbus.service
from gi.repository import GLib


SERVICE = "org.freedesktop.Notifications"
STATE = Path("/var/lib/mertensia")
HOMES = Path("/var/home")


class Notifications(dbus.service.Object):
    def __init__(self):
        name = dbus.service.BusName(SERVICE, bus=dbus.SessionBus(), do_not_queue=True)
        super().__init__(name, "/org/freedesktop/Notifications")
        self.available = False
        self.rejected = False
        self.accepted = []

    @dbus.service.method(SERVICE, in_signature="susssasa{sv}i", out_signature="u")
    def Notify(self, app, replaces, icon, summary, body, actions, hints, expiry):
        if not self.available:
            self.rejected = True
            raise dbus.DBusException("Notification service temporarily unavailable")
        self.accepted.append((summary, body, actions, hints))
        return len(self.accepted)


def publish(path, data):
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data))
    temporary.replace(path)


def check(home, service):
    event = STATE / "boot-health/recovery.json"
    status = STATE / "updates/status.json"
    seen = home / "mertensia/boot-health-notification.json"
    update_seen = home / "mertensia/update-notification.json"
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    recovery = {
        "version": 1,
        "event_id": "rollback-test",
        "restored_image_digest": "a" * 64,
    }
    staged = {"version": 1, "boot_id": boot, "staged_digest": "b" * 64}
    paused = staged | {"recovery_pending": recovery["event_id"]}
    # Clearing an older notice proves the notifier processed the paused status.
    # An absent file alone could also mean it has not read that status yet.
    previous = {"staged_digest": "c" * 64}
    publish(update_seen, previous)
    publish(event, recovery)
    publish(status, paused)

    # Model two pre-upgrade sparse images without writing personal data.
    for name in ("alice.home", "bob.home"):
        with (HOMES / name).open("xb") as image:
            image.truncate(32 * 1024**3)

    process = subprocess.Popen(
        ["/usr/libexec/mertensia-boot-health-notify"],
        env=dict(
            os.environ, HOME=str(home), XDG_STATE_HOME=str(home), GIO_USE_VFS="local"
        ),
    )

    def wait_for(condition, description):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(
                    f"Notifier exited early with status {process.returncode}"
                )
            if condition():
                return
            time.sleep(0.05)
        raise RuntimeError(f"Timed out waiting for {description}")

    def restart_record():
        return json.loads(update_seen.read_text())

    try:
        wait_for(lambda: service.rejected, "initial delivery attempt")
        if seen.exists():
            raise AssertionError("Failed delivery was recorded as successful")
        service.available = True
        publish(status, paused)
        wait_for(seen.exists, "recovery retry")
        wait_for(lambda: restart_record() != previous, "paused status")
        if restart_record() != {}:
            raise AssertionError("Restart notice sent while updates were paused")
        publish(status, staged)
        wait_for(
            lambda: restart_record() == {"staged_digest": staged["staged_digest"]},
            "restart notice",
        )
        publish(status, {"version": 1, "boot_id": boot})
        wait_for(lambda: restart_record() == {}, "restart notice reset")

        warning = "Low space for encrypted homes"
        wait_for(
            lambda: any(item[0] == warning for item in service.accepted),
            "home storage warning",
        )
        warnings = [item for item in service.accepted if item[0] == warning]
        if len(warnings) != 1 or "Sign out" not in warnings[0][1] or warnings[0][2]:
            raise AssertionError(
                "Expected one storage warning without an update action"
            )
        updates = [item for item in service.accepted if item[0] != warning]
        if [item[0] for item in updates] != [
            "OS update recovery",
            "OS update ready",
        ]:
            raise AssertionError(
                f"Missing, duplicate or out-of-order notices: {service.accepted}"
            )
        if "paused" not in updates[0][1]:
            raise AssertionError("Recovery notice did not explain the pause")
        for _, _, actions, hints in updates:
            if (
                actions != ["default", "Open OS Updates"]
                or hints.get("desktop-entry") != "org.mertensia.System"
            ):
                raise AssertionError("Incorrect desktop identity or action")
    finally:
        process.terminate()
        process.wait(timeout=10)


def main():
    if (
        os.getuid() == 0
        or not Path("/run/.containerenv").exists()
        or not STATE.is_mount()
        or not HOMES.is_mount()
    ):
        raise RuntimeError(
            "Use the disposable notifier container with private state and home mounts"
        )
    DBusGMainLoop(set_as_default=True)
    service = Notifications()
    loop = GLib.MainLoop()
    worker = Thread(target=loop.run, daemon=True)
    worker.start()
    try:
        with tempfile.TemporaryDirectory() as directory:
            check(Path(directory), service)
    finally:
        loop.quit()
        worker.join(timeout=5)
    print(
        "Private session bus: storage warning, recovery retry, pause, restart and duplicate suppression passed"
    )


if __name__ == "__main__":
    main()
