"""Resolve the role and sign-in settings homed applies on this machine."""

from pathlib import Path
import socket
from uuid import UUID

from .validation import RequestError


def _machine_ids():
    # sd_id128_from_string accepts plain hex, UUIDs and UUID URNs, in either
    # case. Compare only those spellings so malformed selectors cannot match.
    try:
        machine = UUID(Path("/etc/machine-id").read_text().strip())
    except (OSError, ValueError) as error:
        raise RequestError("Cannot verify the local machine ID.") from error
    return {machine.hex, str(machine), machine.urn}


def _applies(entry, machine_ids, hostname):
    # systemd's JSON User Records spec combines selectors with OR.
    for key in (
        "matchMachineId",
        "matchNotMachineId",
        "matchHostname",
        "matchNotHostname",
    ):
        if key not in entry:
            continue
        values = entry[key]
        if isinstance(values, str):
            values = [values]
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise RequestError("Cannot verify machine-specific account permissions.")
        matched = (
            any(value.lower() in machine_ids for value in values)
            if key.endswith("MachineId")
            else hostname in values
        )
        if matched != key.startswith("matchNot"):
            return True
    return False


def _groups(record):
    groups = record.get("memberOf", [])
    if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
        raise RequestError("Cannot verify account permissions.")
    return groups


def local_permissions(record, *, updating=None):
    """Mirror homed's group accumulation and last matching lock setting."""
    groups = _groups(record).copy()
    locked = record.get("locked", False)
    if record.get("perMachine"):
        machine_ids = _machine_ids()
        hostname = socket.gethostname()
        for entry in record["perMachine"]:
            if not isinstance(entry, dict):
                raise RequestError(
                    "Cannot verify machine-specific account permissions."
                )
            if _applies(entry, machine_ids, hostname):
                # homectl update edits the global field. It cannot change a
                # local override, and copying local groups could export them.
                if updating is not None and updating in entry:
                    raise RequestError(
                        "This setting is controlled by a machine-specific account rule."
                    )
                # systemd 262's json_dispatch_user_group_list appends unique
                # memberships even when several perMachine entries match.
                groups.extend(_groups(entry))
                locked = entry.get("locked", locked)
    if not isinstance(locked, bool):
        raise RequestError("Cannot verify account permissions.")
    return list(dict.fromkeys(groups)), locked
