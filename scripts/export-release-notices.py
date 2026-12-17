#!/usr/bin/env python3
"""Export notice bytes from a trusted local image without following host links."""

from pathlib import Path
import subprocess
import sys

EXPORT = """
from pathlib import Path
import sys
import tarfile

licenses = Path("/usr/share/licenses")
if not licenses.is_dir():
    raise ValueError("Missing license directory")
with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
    for path in (licenses, Path("/opt/brave.com/brave-origin/LICENSE"),
                 Path("/usr/share/fonts/mertensia/OFL.txt")):
        archive.add(path, arcname=path.relative_to("/"))
"""


def export(image, directory):
    directory.mkdir()
    command = [
        "podman",
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--entrypoint",
    ]
    with (directory / "licenses.tar.gz").open("xb") as archive:
        subprocess.run(
            [*command, "/usr/bin/python3", image, "-I", "-c", EXPORT],
            check=True,
            stdout=archive,
        )


if __name__ == "__main__":
    export(sys.argv[1], Path(sys.argv[2]))
