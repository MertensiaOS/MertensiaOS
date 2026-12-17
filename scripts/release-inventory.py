"""Read the final filesystem inside a trusted, read-only release container."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys


def packages():
    fields = (
        "NAME",
        "EPOCHNUM",
        "VERSION",
        "RELEASE",
        "ARCH",
        "VENDOR",
        "SOURCERPM",
        "URL",
        "LICENSE",
    )
    query = "\x1f".join("%{" + field + "}" for field in fields)
    query += "\x1f[%{PROVIDENAME}\t%{PROVIDEVERSION}\n]\x1e"
    data = subprocess.check_output(["rpm", "-qa", "--qf", query], text=True)
    result = []
    for row in data.removesuffix("\x1e").split("\x1e"):
        *values, provides = row.split("\x1f")
        package = dict(zip(fields, values, strict=True))
        if package["NAME"] == "gpg-pubkey":  # RPM key database records
            continue
        package["bundled"] = sorted(
            line.split("\t")
            for line in provides.splitlines()
            if line.startswith("bundled(")
        )
        result.append(package)
    return sorted(result, key=lambda p: tuple(p[field] for field in fields))


def inventory(request):
    installer = Path("/usr/lib/mertensia-installer/install.conf").is_file()
    if installer != (request["role"] == "installer"):
        raise ValueError("Incorrect payload/installer role")
    rpms = packages()
    names = {p["NAME"] for p in rpms}
    if (
        "plymouth-theme-spinner" not in names
        or ("plasma-desktop" in names) != request["plasma"]
    ):
        raise ValueError("Unexpected desktop package set")

    files = {}
    paths = set(request["paths"])
    firmware = [p["NAME"] for p in rpms if "LicenseRef-Fedora-Firmware" in p["LICENSE"]]
    if firmware:
        paths.update(
            subprocess.check_output(["rpm", "-qL", *firmware], text=True).splitlines()
        )
    if request["plasma"]:
        paths.update(
            str(p)
            for p in Path("/usr/share/wallpapers").glob("mertensia-*/metadata.json")
        )
    for name in sorted(paths):
        root = Path(name)
        if not root.is_absolute():
            raise ValueError(f"Unexpected inventory path {name}")
        if not root.exists():
            raise ValueError(f"Missing inventory path {name}")
        for path in root.rglob("*") if root.is_dir() else [root]:
            if path.is_file() and not path.is_symlink():
                files[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()

    copies = {}
    for original in Path("/usr/share/plymouth/themes/spinner").glob("*.png"):
        target = str(original.parent.parent / "mertensia" / original.name)
        if target not in files:
            raise ValueError(f"Missing theme asset {target}")
        if hashlib.sha256(original.read_bytes()).hexdigest() == files[target]:
            copies[target] = str(original)
    if not copies:
        raise ValueError("Missing Plymouth spinner assets")
    return {"packages": rpms, "files": files, "copies": copies}


if __name__ == "__main__":
    json.dump(inventory(json.load(sys.stdin)), sys.stdout)
