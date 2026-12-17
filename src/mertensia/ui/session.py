"""Session handling shared by the two temporary setup desktops."""

import os
import pwd
import subprocess


def _loginctl(*args: str) -> str:
    return subprocess.run(
        ["/usr/bin/loginctl", "--no-ask-password", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()


def foreground_setup() -> None:
    """Recover from GDM opening a greeter while the setup shell starts."""
    try:
        if pwd.getpwuid(os.getuid()).pw_name not in {
            "mertensia-installer",
            "mertensia-setup",
        }:
            return
        active = _loginctl("show-seat", "seat0", "-p", "ActiveSession", "--value")
        if (
            active
            and _loginctl("show-session", active, "-p", "Class", "--value") == "greeter"
        ):
            # Without an ID logind selects the calling account's own display.
            _loginctl("activate")
    except (KeyError, OSError, subprocess.SubprocessError):
        # Setup must still open if logind is unavailable or the greeter exited.
        pass
