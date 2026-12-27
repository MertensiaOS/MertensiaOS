"""Keep bootc's registry verification policy across sealed deployments."""

import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def require_signed_origin(sysroot, verity, reference, digest=None):
    # bootc 1.17.1 writes ostree-unverified-image for every composefs
    # deployment, including --enforce-container-sigpolicy installations.
    # Only repair the exact origin we asked bootc to create. This sets the
    # policy for future pulls. Authentication of the current image is separate.
    if not re.fullmatch("[0-9a-f]{128}", verity) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9_./:@-]*", reference
    ):
        raise ValueError("Invalid deployment or registry reference")
    path = sysroot / "state/deploy" / verity / (verity + ".origin")
    if path.resolve() != path or not path.is_file():
        raise ValueError("Unexpected composefs origin path")
    text = path.read_text()
    matches = re.findall(r"^container-image-reference[ \t]*=[ \t]*(.*)$", text, re.M)
    if len(matches) != 1 or not text.startswith("[origin]\n"):
        raise ValueError("Ambiguous composefs origin")
    if digest and re.findall(r"^manifest_digest[ \t]*=[ \t]*(.*)$", text, re.M) != [
        digest
    ]:
        raise ValueError("Composefs origin manifest changed")
    signed = "ostree-image-signed:docker://" + reference
    if matches[0] == signed:
        return
    if matches[0] != "ostree-unverified-image:docker://" + reference:
        raise ValueError("Unexpected composefs registry target")
    # Preserve the policy label and permissions of bootc's metadata.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        replacement = Path(tmp) / path.name
        subprocess.run(["cp", "-a", path, replacement], check=True)
        with replacement.open("w") as stream:
            stream.write(text.replace(matches[0], signed, 1))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(replacement, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def set_staged_policy(deployment, reference):
    # Only this short-lived child needs a writable view of the physical root.
    subprocess.run(
        [
            "unshare",
            "--mount",
            "--propagation",
            "private",
            sys.executable,
            "-I",
            __file__,
            deployment["composefs"]["verity"],
            reference,
            deployment["image"]["imageDigest"],
        ],
        timeout=30,
        check=True,
    )


if __name__ == "__main__":
    _, verity, reference, digest = sys.argv
    subprocess.run(["mount", "-o", "remount,bind,rw", "/sysroot"], check=True)
    require_signed_origin(Path("/sysroot"), verity, reference, digest)
