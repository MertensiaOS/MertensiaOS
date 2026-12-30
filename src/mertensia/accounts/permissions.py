"""Resolve the role and sign-in settings homed applies on this machine."""

from pathlib import Path
import socket

from .validation import RequestError


def _applies(entry, machine_id, hostname):
    # systemd's JSON User Records spec combines selectors with OR.
    for key, local in (
        ("matchMachineId", machine_id),
        ("matchNotMachineId", machine_id),
        ("matchHostname", hostname),
        ("matchNotHostname", hostname),
    ):
        if key not in entry:
            continue
        values = entry[key]
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise RequestError("Cannot verify machine-specific account permissions.")
        if (local in values) != key.startswith("matchNot"):
            return True
    return False


def local_permissions(record, *, updating=None):
    """Later matching entries replace whole fields, including the group list."""
    groups = record.get("memberOf", [])
    locked = record.get("locked", False)
    if record.get("perMachine"):
        machine_id = Path("/etc/machine-id").read_text().strip()
        hostname = socket.gethostname()
        for entry in record["perMachine"]:
            if not isinstance(entry, dict):
                raise RequestError(
                    "Cannot verify machine-specific account permissions."
                )
            if _applies(entry, machine_id, hostname):
                # homectl update edits the global field. It cannot change a
                # local override, and copying local groups could export them.
                if updating is not None and updating in entry:
                    raise RequestError(
                        "This setting is controlled by a machine-specific account rule."
                    )
                groups = entry.get("memberOf", groups)
                locked = entry.get("locked", locked)
    if (
        not isinstance(groups, list)
        or not all(isinstance(g, str) for g in groups)
        or not isinstance(locked, bool)
    ):
        raise RequestError("Cannot verify account permissions.")
    return groups, locked
