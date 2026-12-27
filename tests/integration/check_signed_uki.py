#!/usr/bin/env python3
"""Check a built UKI and verify that changes to each boot input break its signature."""

import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

import pefile


def check(uki, certificate):
    def verify(path):
        return subprocess.run(
            ["sbverify", "--cert", certificate, path], capture_output=True
        )

    verify(uki).check_returncode()
    with pefile.PE(str(uki), fast_load=True) as image:
        offsets = {
            section.Name.rstrip(b"\0"): section.PointerToRawData
            for section in image.sections
            if section.Misc_VirtualSize and section.SizeOfRawData
        }

    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "test.efi"
        shutil.copyfile(uki, copy)
        with copy.open("r+b", buffering=0) as stream:
            for name in (b".linux", b".initrd", b".cmdline", b".pcrpkey", b".pcrsig"):
                offset = offsets[name]
                stream.seek(offset)
                original = stream.read(1)
                stream.seek(offset)
                stream.write(bytes([original[0] ^ 1]))
                result = verify(copy)
                if result.returncode != 1 or b"Signature verification failed" not in (
                    result.stdout + result.stderr
                ):
                    raise RuntimeError(
                        f"Expected signature rejection for {name!r}: {result}"
                    )
                stream.seek(offset)
                stream.write(original)
                print(f"Rejected modified {name.decode()}")
        verify(copy).check_returncode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("uki", type=Path)
    parser.add_argument("certificate", type=Path)
    args = parser.parse_args()
    check(args.uki, args.certificate)
