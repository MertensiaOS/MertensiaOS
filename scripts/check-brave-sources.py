"""Online source checks for check-brave.py --online. Never execute downloaded code."""
import base64
import json
import subprocess

TAG = "v1.101.63"
BROWSER = "17fc6e07a12b735e3948597f5172b0c296da2ea1"
RUST = "2449f95940a399df7dc6369b71341b7588dfda8c"
KEYRING = "ccb3c6240cbf88a157b0f3e1efa3cce087c03fba"
API = "https://api.github.com/repos/brave"
RAW = "https://raw.githubusercontent.com/brave"
GIT = "https://chromium.googlesource.com"


def fetch(url):
    return subprocess.check_output(["curl", "-q", "--fail", "--silent", "--show-error", "--retry", "2",
                                    "--max-time", "30", "--proto", "=https", url])


def match(actual, expected, label):
    if actual != expected:
        raise ValueError(f"Upstream mismatch for {label}")


def project(repo, commit):
    api = f"{API}/{repo}"
    ref = json.loads(fetch(f"{api}/git/ref/tags/{TAG}"))["object"]
    match(ref["type"], "tag", repo)
    tag = json.loads(fetch(f"{api}/git/tags/{ref['sha']}"))
    match(tag["tag"], TAG, repo)
    match(tag["verification"]["verified"], True, repo)
    match(tag["object"]["sha"], commit, repo)
    package = json.loads(fetch(f"{RAW}/{repo}/{commit}/package.json"))
    match(package["version"], TAG[1:], repo)
    return package["config"]["projects"]


def verify(core, chromium, packages, directory, output):
    release = json.loads(fetch(f"{API}/brave-browser/releases/tags/{TAG}"))
    match(release["tag_name"], TAG, "release")
    assets = {a["name"]: a["digest"] for a in release["assets"]}
    for name, digest in packages.items():
        if name.startswith("brave-origin-"):
            match(assets.get(name), "sha256:" + digest, name)
    match(project("brave-browser", BROWSER)["brave-core"]["tag"], TAG, "brave-core tag")
    version = project("brave-core", core)["chrome"]["tag"]
    match(fetch(f"{RAW}/brave-core/{core}/LICENSE"), output["LICENSE"], "MPL")
    src = f"{GIT}/chromium/src/+/refs/tags/{version}"
    match(json.loads(fetch(src + "?format=JSON").removeprefix(b")]}'\n"))["commit"], chromium, "Chromium")
    fields = base64.b64decode(fetch(src + "/chrome/VERSION?format=TEXT")).decode().splitlines()
    match(".".join(row.split("=")[1] for row in fields), version, "chrome/VERSION")
    deps = base64.b64decode(fetch(src + "/DEPS?format=TEXT"))
    for repo, revision, file in (
        ("chromium/third_party/ffmpeg", "50888952b9399d6f95316f19916d1a8ba31765d5", "chromium/config/Chrome/linux/x64/config_components.h"),
        ("external/github.com/cisco/openh264", "1bca62311e447fd9c39fc93de2c4b96cd5ce971c", "LICENSE"),
        ("chromium/third_party/openh264rs", RUST, "README.md"),
    ):
        match(revision.encode() in deps, True, repo)
        data = base64.b64decode(fetch(f"{GIT}/{repo}/+/{revision}/{file}?format=TEXT"), validate=True)
        match(bool(data), True, file)
    rust = f"{GIT}/chromium/third_party/openh264rs/+/{RUST}"
    for name in ("LICENSE_CHROMIUM", "LICENSE_CISCO"):
        notice = base64.b64decode(fetch(f"{rust}/{name}?format=TEXT"), validate=True)
        match(notice.rstrip() in output["brave-openh264rs.txt"], True, name)
    rpm = f"{RAW}/brave-release/{KEYRING}/rpm"
    spec = fetch(rpm + "/brave-keyring.spec").decode().splitlines()
    for line in ("Version:    1.19", "Release:    1", "License:    MPL-2.0"):
        match(line in spec, True, line)
    source = rpm + "/brave-keyring-1.19/"
    updater = fetch(source + "bin/brave-key-updater").replace(b"#!/bin/sh\n", b"#!/usr/bin/sh\n", 1)
    match(updater, (directory / "usr/libexec/brave-key-updater").read_bytes(), "key updater")
    sysctl = "usr/lib/sysctl.d/53-brave.conf"
    match(fetch(source + sysctl), (directory / sysctl).read_bytes(), sysctl)
