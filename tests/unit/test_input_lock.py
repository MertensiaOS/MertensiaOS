import importlib.util
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]


def script(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


inputs = script("build-inputs")
release = script("release-channel")
upstream = script("check-upstream")


class LockTests(unittest.TestCase):
    def test_distribution_policy_covers_build_dependencies_and_inherited_packages(self):
        manifest = inputs.read_lock()["inputs"]
        inputs.check_inputs(manifest)
        for name in (
            "openh264",
            "mozilla-openh264",
            "fedora-logos",
            "fedora-release-identity-basic",
            "fedora-release-notes",
            "plasma-lookandfeel-fedora",
            "other\topenh264-2.6-1.src.rpm",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                inputs.AUDIT["check_packages"]([name])
        inputs.AUDIT["check_packages"](
            ["noopenh264", "fedora-repos", "fedora-gpg-keys"]
        )
        manifest["transactions"]["gnome-control-center-builddep"]["packages"].append(
            {"rpm": "openh264"}
        )
        with self.assertRaisesRegex(ValueError, "openh264"):
            inputs.check_inputs(manifest)

    def test_hidden_layer_assets_must_match_compatibility_rpm_bytes(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name in (
                "usr/lib64/libopenh264.so.2.6.0",
                "usr/share/pixmaps/fedora-logo.png",
            ):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"replacement")
                allowed = {"/" + name: inputs.checksum(path)}
                inputs.AUDIT["audit_layer"](root, allowed)
                path.write_bytes(b"original")
                with self.assertRaisesRegex(
                    ValueError, "Unexpected distribution asset"
                ):
                    inputs.AUDIT["audit_layer"](root, allowed)
                path.unlink()

    def test_bundle_cannot_hide_extra_rpms_under_whiteouts(self):
        audit = script("audit-distribution")
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            good = root / "current/rpms/core/noopenh264.rpm"
            good.parent.mkdir(parents=True)
            good.write_bytes(b"stub")
            tx = {
                "core": {
                    "packages": [{"file": good.name, "sha256": inputs.checksum(good)}]
                }
            }
            old = root / "old/rpms/core/openh264.rpm"
            old.parent.mkdir(parents=True)
            with patch.object(
                audit, "layers", return_value=[root / "current", root / "old"]
            ):
                audit.audit_bundle("test", tx)
                old.write_bytes(b"codec")
                with self.assertRaisesRegex(ValueError, "Unexpected or modified"):
                    audit.audit_bundle("test", tx)

    def test_staged_lock_cannot_build_for_production(self):
        lock = inputs.read_lock() | {"bundle": "local"}
        with (
            patch.object(inputs, "read_lock", return_value=lock),
            self.assertRaisesRegex(ValueError, "Retain"),
        ):
            inputs.normal_build(SimpleNamespace(mode="production"))

    def test_common_inventory_excludes_edition_apps(self):
        manifest = inputs.read_lock()["inputs"]
        self.assertEqual(manifest["recipe"], inputs.recipe())
        names = {row.split("\t")[0] for row in manifest["common_inventory"]}
        self.assertTrue(
            {"gdm", "gnome-shell", "gnome-software", "oo7-daemon", "flatpak"} <= names
        )
        self.assertFalse(
            names
            & {"nautilus", "ptyxis", "gnome-text-editor", "plasma-desktop", "dolphin"}
        )
        self.assertTrue(
            {"nautilus", "ptyxis", "gnome-text-editor"}
            <= {row.split("\t")[0] for row in manifest["payload_inventory"]}
        )

    def test_each_edition_builds_only_from_verified_common_image(self):
        for kind, edition in (("payload", "gnome"), ("plasma", "plasma")):
            with self.subTest(kind=kind):
                lock = inputs.read_lock()
                lock["bundle"] = "retained"
                args = SimpleNamespace(
                    kind=kind,
                    jobs="2",
                    parent=None,
                    mode="production",
                    no_cache=False,
                    image="localhost/test:edition",
                    label=["example=value"],
                    snapshot=None,
                )
                with (
                    patch.object(inputs, "read_lock", return_value=lock),
                    patch.object(inputs, "acquire"),
                    patch.object(inputs, "verify_snapshot"),
                    patch.object(inputs, "build") as build,
                    patch.object(
                        inputs,
                        "get_inventory",
                        side_effect=[
                            lock["inputs"]["common_inventory"],
                            lock["inputs"][kind + "_inventory"],
                        ],
                    ),
                ):
                    inputs.normal_build(args)
                base, final = build.call_args_list
                self.assertEqual(
                    base.args[:3], ("common", args.image + "-common", None)
                )
                self.assertEqual(final.args[:3], (edition, args.image, base.args[1]))
                self.assertIn("example=value", final.kwargs["args"])

    def test_plasma_installer_skips_only_identical_dependencies_without_changing_lock(
        self,
    ):
        transaction = {
            "added": ["kde-filesystem\t1", "other\t2"],
            "packages": [{"rpm": "kde-filesystem\t1"}, {"rpm": "other\t2"}],
        }
        lock = {"transactions": {"installer": transaction}}
        manifest = inputs.installer_manifest(lock, ["kde-filesystem\t1", "other\t1"])
        self.assertEqual(
            manifest["transactions"]["installer"],
            {"added": ["other\t2"], "packages": [{"rpm": "other\t2"}]},
        )
        self.assertEqual(len(transaction["added"]), 2)

    def test_plasma_release_never_resolves_unlocked_packages(self):
        lock = {
            "inputs": json.loads(inputs.CONFIG.read_text())
            | {"recipe": inputs.recipe(), "payload_inventory": ["example"]}
        }
        args = SimpleNamespace(
            kind="plasma", jobs="2", parent="parent", mode="production", no_cache=False
        )
        with (
            patch.object(inputs, "read_lock", return_value=lock),
            patch.object(inputs, "get_inventory", return_value=["example"]),
            patch.object(inputs, "build") as build,
        ):
            with self.assertRaisesRegex(ValueError, "Refresh the input lock"):
                inputs.normal_build(args)
            build.assert_not_called()

    def test_unavailable_base_falls_back_to_the_same_manifest_at_fedora(self):
        manifest = "sha256:" + "a" * 64
        quay = f"quay.io/fedora/fedora-bootc@{manifest}"
        mirror = f"registry.fedoraproject.org/fedora-bootc@{manifest}"
        uncached = SimpleNamespace(returncode=1)
        missing = SimpleNamespace(returncode=125, stderr="manifest unknown")
        available = SimpleNamespace(returncode=0, stderr="")
        with (
            patch.object(
                inputs.subprocess,
                "run",
                side_effect=[uncached, uncached, missing, available],
            ) as podman,
            patch.object(inputs.sys, "stderr"),
        ):
            self.assertEqual(inputs.pull_base(quay), mirror)
        self.assertEqual(
            [call.args[0] for call in podman.call_args_list],
            [
                ("podman", "image", "exists", quay),
                ("podman", "image", "exists", mirror),
                ("podman", "pull", quay),
                ("podman", "pull", mirror),
            ],
        )

    def test_missing_and_modified_cached_artifacts_are_rejected(self):
        data = b"locked bytes"
        package = {"file": "example.rpm", "sha256": inputs.digest(data)}
        lock = {"inputs": {"transactions": {"demo": {"packages": [package]}}}}
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "demo").mkdir()
            with self.assertRaises(FileNotFoundError):
                inputs.verify_snapshot(lock, root)
            rpm = root / "demo" / package["file"]
            rpm.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                inputs.verify_snapshot(lock, root)
            rpm.write_bytes(data)
            inputs.verify_snapshot(lock, root)
            (root / "hidden.rpm").write_bytes(data)
            with self.assertRaisesRegex(ValueError, "Unlisted RPM"):
                inputs.verify_snapshot(lock, root)

    def test_build_recipe_drift_stops_before_materializing_artifacts(self):
        lock = {"inputs": json.loads(inputs.CONFIG.read_text()) | {"recipe": {}}}
        with (
            patch.object(inputs, "read_lock", return_value=lock),
            patch.object(inputs, "acquire") as acquire,
        ):
            with self.assertRaisesRegex(ValueError, "RPM build recipe changed"):
                inputs.normal_build(None)
        acquire.assert_not_called()

    def test_unchanged_resolution_does_not_publish_or_rewrite(self):
        with tempfile.TemporaryDirectory() as work:
            lock = Path(work) / "lock.json"
            lock.write_text("old lock")
            draft = Path(work) / "draft.json"
            draft.write_text('{"inputs":{"base":"same"}}')
            with (
                patch.object(inputs, "LOCK", lock),
                patch.object(
                    inputs, "read_lock", return_value={"inputs": {"base": "same"}}
                ),
                patch.object(inputs, "run") as run,
            ):
                inputs.retain(SimpleNamespace(draft=draft))
            self.assertEqual(lock.read_text(), "old lock")
            run.assert_not_called()


class UpstreamTests(unittest.TestCase):
    def test_authenticates_chunkah_lookup_without_sending_token_to_bodhi(self):
        with tempfile.TemporaryDirectory() as work:
            config = Path(work) / "config.json"
            config.write_text("{}")
            github_reply = BytesIO(
                b'{"tag_name":"v1.2.3","draft":false,"prerelease":false}'
            )
            bodhi_reply = BytesIO(b'{"page":1,"pages":1,"updates":[]}')
            with (
                patch.dict(os.environ, {"GITHUB_TOKEN": "test-token"}),
                patch.object(upstream, "CONFIG", config),
                patch.object(
                    upstream, "registry_pin", return_value="sha256:" + "a" * 64
                ),
                patch.object(
                    upstream, "urlopen", side_effect=[github_reply, bodhi_reply]
                ) as urlopen,
            ):
                upstream.check_tools()
                upstream.bodhi_updates(45, ["kernel"])
        github, bodhi = [call.args[0] for call in urlopen.call_args_list]
        self.assertEqual(
            github.full_url,
            "https://api.github.com/repos/coreos/chunkah/releases/latest",
        )
        self.assertEqual(github.unredirected_hdrs["Authorization"], "Bearer test-token")
        self.assertTrue(bodhi.full_url.startswith(upstream.BODHI))
        self.assertIsNone(bodhi.get_header("Authorization"))

    def test_installed_source_build_matches_advisory_including_inherited_and_rebuilt_packages(
        self,
    ):
        published = upstream.inventory(
            [
                "kernel-core\t0\t1\t1.fc45\tx86_64\tkernel-1-1.fc45.src.rpm",
                "skopeo\t1\t1\t1.fc45.mertensia1\tx86_64\tskopeo-1-1.fc45.mertensia1.src.rpm",
            ]
        )
        current = upstream.inventory(
            [
                "kernel-core\t0\t2\t1.fc45\tx86_64\tkernel-2-1.fc45.src.rpm",
                "skopeo\t1\t2\t1.fc45.mertensia1\tx86_64\tskopeo-2-1.fc45.mertensia1.src.rpm",
            ]
        )
        update = {
            "alias": "FEDORA-2026-abcd",
            "type": "security",
            "builds": [{"nvr": "kernel-2-1.fc45"}, {"nvr": "skopeo-2-1.fc45"}],
        }
        fixed, pending = upstream.correlate(published, current, [update])
        self.assertEqual(set(fixed), {update["alias"]})
        self.assertEqual(pending, {})
        fixed, pending = upstream.correlate(published, {}, [update])
        self.assertEqual(fixed, {})
        self.assertEqual(set(pending), {update["alias"]})

    def test_unavailable_bodhi_is_an_error(self):
        with patch.object(
            upstream, "get_json", side_effect=OSError("Bodhi unavailable")
        ):
            with self.assertRaisesRegex(OSError, "Bodhi unavailable"):
                upstream.bodhi_updates(45, ["kernel"])

    def test_unresolved_security_advisory_is_flagged_without_marking_candidate_as_a_fix(
        self,
    ):
        brave = "brave-origin\t0\t1\t1\tx86_64\tbrave-origin-1-1.src.rpm"
        tuned = "tuned\t0\t2.28.0\t1.fc45\tnoarch\ttuned-2.28.0-1.fc45.src.rpm"
        update = {
            "alias": "FEDORA-2026-54a029080c",
            "type": "security",
            "builds": [{"nvr": "tuned-2.29.0-1.fc45"}],
        }
        locked = {
            "fedora": 45,
            "base": "base",
            "chunkah": "chunkah",
            "image_builder": "builder",
            "transactions": {},
            "payload_inventory": [brave, tuned],
        }
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            args = SimpleNamespace(
                draft=root / "draft",
                published=root / "published",
                baseline="latest@sha256:" + "a" * 64,
                report=root / "report",
                body=root / "body",
            )
            lock = root / "lock"
            lock.write_text(json.dumps({"inputs": locked}))
            args.published.write_text("\n".join(locked["payload_inventory"]) + "\n")
            for expected_count, candidate_tuned in (
                (1, tuned),
                (0, tuned.replace("2.28.0", "2.29.0")),
            ):
                with self.subTest(pending=expected_count):
                    candidate = locked | {"payload_inventory": [brave, candidate_tuned]}
                    args.draft.write_text(json.dumps({"inputs": candidate}))
                    stdout = StringIO()
                    with (
                        patch.object(upstream, "LOCK", lock),
                        patch.object(upstream, "bodhi_updates", return_value=[update]),
                        redirect_stdout(stdout),
                    ):
                        upstream.compare(args)
                    self.assertEqual(
                        dict(
                            line.split("=") for line in stdout.getvalue().splitlines()
                        ),
                        {
                            "security": "false" if expected_count else "true",
                            "pending_security": str(expected_count),
                            "changed": "false" if expected_count else "true",
                        },
                    )
                    summary = args.report.read_text()
                    if expected_count:
                        self.assertLess(
                            summary.index("### Unresolved security advisories"),
                            summary.index("### Container inputs"),
                        )
                    else:
                        self.assertNotIn("### Unresolved security advisories", summary)


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.stable = "sha256:" + "a" * 64
        self.candidate = "sha256:" + "b" * 64
        self.other = "sha256:" + "c" * 64
        self.configs = {
            self.stable: {release.PREFIX + "release-order": "3.1"},
            self.candidate: {
                release.PREFIX + "release-order": "4.1",
                release.PREFIX + "upgrade-baseline": f"latest@{self.stable}",
            },
            self.other: {release.PREFIX + "release-order": "5.1"},
        }

        trust = {
            release.PREFIX + k: v
            for k, v in {
                "desktop": "gnome",
                "boot-layout": "sealed-composefs",
                "mok-certificate": "cert",
                "pcr-public-sha256": "pin",
            }.items()
        }
        for config in self.configs.values():
            config.update(trust)

    def test_sealed_promotion_binds_edition_keys_order_and_baseline(self):
        with (
            patch.object(release, "resolve", return_value=self.stable) as resolve,
            patch.object(release, "labels", side_effect=self.configs.get),
            patch.object(release, "verify") as verify,
        ):
            with (
                patch.dict(
                    self.configs[self.candidate],
                    {release.PREFIX + "upgrade-baseline": "latest@initial"},
                ),
                self.assertRaisesRegex(ValueError, "baseline"),
            ):
                release.promote("testing", self.candidate)
            for label, value in (
                ("desktop", "plasma"),
                ("boot-layout", "ostree"),
                ("mok-certificate", "other"),
                ("pcr-public-sha256", "other"),
                ("release-order", "3.1"),
            ):
                with (
                    self.subTest(label=label),
                    patch.dict(
                        self.configs[self.candidate], {release.PREFIX + label: value}
                    ),
                ):
                    with self.assertRaises(ValueError):
                        release.promote("testing", self.candidate)
            self.assertFalse(any(len(call.args) > 1 for call in verify.call_args_list))
            for current in (self.stable, None):
                resolve.side_effect = [current, self.candidate, self.candidate]
                self.configs[self.candidate][release.PREFIX + "upgrade-baseline"] = (
                    "latest@" + (current or "initial")
                )
                release.promote("latest", self.candidate)
                verify.assert_called_with(
                    f"{release.REPO}@{self.candidate}",
                    f"docker://{release.REPO}:latest",
                )

    def test_plasma_promotes_only_to_its_own_channel(self):
        self.configs[self.stable][release.PREFIX + "desktop"] = "plasma"
        self.configs[self.candidate].update(
            {
                release.PREFIX + "desktop": "plasma",
                release.PREFIX + "upgrade-baseline": f"plasma-latest@{self.stable}",
            }
        )
        with (
            patch.object(
                release,
                "resolve",
                side_effect=[self.stable, self.candidate, self.candidate],
            ) as resolve,
            patch.object(release, "labels", side_effect=self.configs.get),
            patch.object(release, "verify") as verify,
        ):
            with self.assertRaisesRegex(ValueError, "desktop"):
                release.promote("latest", self.candidate)
            resolve.assert_not_called()
            release.promote("latest", self.candidate, "plasma")
            self.assertEqual(
                [call.args[0] for call in resolve.call_args_list],
                ["plasma-latest", "plasma-testing", "plasma-latest"],
            )
            verify.assert_called_with(
                f"{release.REPO}@{self.candidate}",
                f"docker://{release.REPO}:plasma-latest",
            )

    def test_first_release_does_not_use_another_edition_or_legacy_root(self):
        with patch.object(release, "resolve", return_value=None) as resolve:
            self.assertEqual(release.baseline("plasma"), ("plasma-latest", "initial"))
            resolve.assert_called_once_with("plasma-latest", optional=True)
        with (
            patch.object(release, "resolve", return_value=self.stable),
            patch.object(release, "labels", return_value={}),
            patch.object(release, "verify") as verify,
        ):
            self.assertEqual(release.baseline(), ("latest", "initial"))
            verify.assert_called_once_with(f"{release.REPO}@{self.stable}")

    def test_failed_gate_cannot_be_promoted_to_latest(self):
        with (
            patch.object(release, "resolve", side_effect=[self.stable, self.other]),
            patch.object(release, "labels", side_effect=self.configs.get),
            patch.object(release, "verify") as verify,
        ):
            with self.assertRaisesRegex(ValueError, "current passing testing digest"):
                release.promote("latest", self.candidate)
            self.assertTrue(all(len(call.args) == 1 for call in verify.call_args_list))

    def test_older_candidate_cannot_replace_newer_testing(self):
        with (
            patch.object(release, "resolve", side_effect=[self.stable, self.other]),
            patch.object(release, "labels", side_effect=self.configs.get),
            patch.object(release, "verify") as verify,
        ):
            with self.assertRaisesRegex(ValueError, "older than the testing release"):
                release.promote("testing", self.candidate)
            self.assertTrue(all(len(call.args) == 1 for call in verify.call_args_list))

    def test_promote_the_exact_passing_testing_digest(self):
        with (
            patch.object(
                release,
                "resolve",
                side_effect=[self.stable, self.candidate, self.candidate],
            ),
            patch.object(release, "labels", side_effect=self.configs.get),
            patch.object(release, "verify") as verify,
        ):
            release.promote("latest", self.candidate)
            verify.assert_called_with(
                f"{release.REPO}@{self.candidate}", f"docker://{release.REPO}:latest"
            )

    def test_registry_outage_does_not_select_bootstrap_baseline(self):
        with patch.object(
            release, "resolve", side_effect=ValueError("registry unavailable")
        ) as resolve:
            with self.assertRaisesRegex(ValueError, "registry unavailable"):
                release.baseline()
            resolve.assert_called_once_with("latest", optional=True)


class ProposalTests(unittest.TestCase):
    def test_refreshes_keep_one_open_pr_under_protected_branch_rules(self):
        with tempfile.TemporaryDirectory() as work:
            base = Path(work)
            checkout = base / "checkout"
            checkout.mkdir()
            log = base / "log"
            report = base / "report"
            report.write_text("Updated dependency report.\n")

            def git(*args):
                return subprocess.check_output(
                    ["git", *args], cwd=checkout, text=True, stderr=subprocess.PIPE
                ).strip()

            git("init", "-q", "-b", "main")
            git("init", "-q", "--bare", str(base / "upstream"))
            git(
                "-C",
                str(base / "upstream"),
                "config",
                "receive.denyNonFastForwards",
                "true",
            )
            git("-C", str(base / "upstream"), "config", "receive.denyDeletes", "true")
            git("remote", "add", "origin", str(base / "upstream"))
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.com")
            lock = checkout / "build-inputs"
            lock.mkdir()
            (lock / "config.json").write_text("{}")
            (lock / "lock.json").write_text("original")
            git("add", ".")
            git("commit", "--no-gpg-sign", "-qm", "Start")
            main = git("rev-parse", "HEAD")
            git("push", "origin", "main")
            gh = base / "gh"
            gh.write_text("""#!/usr/bin/env python3
import base64
import json
import os
from pathlib import Path
import subprocess
import sys

def git(*args):
    return subprocess.check_output(["git", *args])

def field(name):
    return next(arg.split("=", 1)[1] for arg in args if arg.startswith(name + "="))

args = sys.argv[1:]
if args == ["auth", "setup-git"]:
    sys.exit()
if "--paginate" in args:
    args.remove("--paginate")
method, route = (args[2], args[3]) if args[1] == "--method" else ("GET", args[1])
api = "repos/example/project"
with open(os.environ["PR_LOG"], "a") as log:
    print(method, route, file=log)
if route == f"{api}/git/refs" and method == "POST":
    git("push", "origin", f"{field('sha')}:{field('ref')}")
elif route == "graphql":
    request = json.load(sys.stdin)["variables"]["input"]
    branch = "refs/heads/" + request["branch"]["branchName"]
    assert request["branch"]["repositoryNameWithOwner"] == "example/project"
    parent = request["expectedHeadOid"]
    if os.environ.get("MOVE_REFRESH_BRANCH"):
        prior_tree = git("rev-parse", f"{parent}^{{tree}}").decode().strip()
        competing = git("commit-tree", "--no-gpg-sign", prior_tree, "-p", parent,
                        "-m", "Concurrent update").decode().strip()
        git("push", "origin", f"{competing}:{branch}")
    if git("ls-remote", "origin", branch).split()[0].decode() != parent:
        sys.exit("expected head mismatch")
    additions = request["fileChanges"]["additions"]
    assert [entry["path"] for entry in additions] == ["build-inputs/lock.json"]
    for entry in additions:
        assert base64.b64decode(entry["contents"]) == Path(entry["path"]).read_bytes()
    tree = git("write-tree").decode().strip()
    commit = git("commit-tree", "--no-gpg-sign", tree, "-p", parent,
                 "-m", request["message"]["headline"]).decode().strip()
    git("push", "origin", f"{commit}:{branch}")
    print(commit)
elif route.startswith(f"{api}/commits/"):
    print(os.environ.get("SIGNATURE_VERIFIED", "true"))
elif route == f"{api}/pulls" or route.startswith(f"{api}/pulls/"):
    state = Path(os.environ["PR_STATE"])
    proposals = json.loads(state.read_text()) if state.exists() else []
    if method == "GET":
        for proposal in proposals:
            if proposal["open"]:
                print(proposal["ref"], proposal["number"], sep=chr(9))
    elif method == "POST":
        assert not any(proposal["open"] for proposal in proposals)
        number = 16 + len(proposals)
        proposals.append({"ref": field("head"), "number": number, "open": True})
        state.write_text(json.dumps(proposals))
        print(number)
    elif method == "PATCH" and "state=closed" in args:
        proposal = next(proposal for proposal in proposals if route.endswith("/" + str(proposal["number"])))
        assert proposal["open"]
        proposal["open"] = False
        state.write_text(json.dumps(proposals))
elif method != "GET" or not route.endswith("/labels"):
    sys.exit(f"Unexpected API request: {method} {route}")
""")
            gh.chmod(0o755)
            env = os.environ | {
                "PATH": str(base) + os.pathsep + os.environ["PATH"],
                "GITHUB_REPOSITORY": "example/project",
                "GITHUB_OUTPUT": str(base / "outputs"),
                "PR_LOG": str(log),
                "PR_STATE": str(base / "state"),
            }

            def propose(value, **overrides):
                git("reset", "--hard", main)
                (lock / "lock.json").write_text(value)
                return subprocess.run(
                    [
                        "bash",
                        str(ROOT / "scripts/propose-input-refresh.sh"),
                        str(report),
                        "false",
                    ],
                    cwd=checkout,
                    env=env | {"GITHUB_SHA": main} | overrides,
                    text=True,
                    capture_output=True,
                )

            def refresh_ref():
                return f"automation/refresh-build-inputs-{main}"

            def refresh_head(ref):
                return git("ls-remote", "--heads", "origin", ref).split()[0]

            first_ref = refresh_ref()

            heads = []
            for value in ("updated", "updated", "updated again"):
                result = propose(value)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                heads.append(refresh_head(first_ref))
            self.assertEqual(heads[0], heads[1])
            self.assertNotEqual(heads[1], heads[2])
            self.assertEqual(git("rev-parse", f"{heads[2]}^"), heads[1])

            result = propose("updated again", SIGNATURE_VERIFIED="false")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("refresh commit is unverified", result.stderr)
            self.assertEqual(refresh_head(first_ref), heads[2])

            result = propose("concurrent update", MOVE_REFRESH_BRANCH="1")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("expected head mismatch", result.stderr)
            competing = refresh_head(first_ref)
            self.assertEqual(git("rev-parse", f"{competing}^"), heads[2])

            old_main = main
            git("reset", "--hard", main)
            git("commit", "--no-gpg-sign", "--allow-empty", "-qm", "Advance main")
            main = git("rev-parse", "HEAD")
            git("push", "origin", "main")
            result = propose("resolved on old main", GITHUB_SHA=old_main)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("main moved during upstream resolution", result.stderr)

            result = propose("resolved on new main")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            second_ref = refresh_ref()
            self.assertNotEqual(first_ref, second_ref)
            self.assertEqual(git("rev-parse", f"{refresh_head(second_ref)}^"), main)
            self.assertEqual(refresh_head(first_ref), competing)
            proposals = json.loads((base / "state").read_text())
            self.assertEqual(
                [proposal["ref"] for proposal in proposals if proposal["open"]],
                [second_ref],
            )

            result = propose("original")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(
                any(
                    proposal["open"]
                    for proposal in json.loads((base / "state").read_text())
                )
            )
            self.assertTrue(refresh_head(second_ref))
            calls = log.read_text().splitlines()
            self.assertEqual(calls.count("POST repos/example/project/pulls"), 2)
            self.assertEqual(calls.count("PATCH repos/example/project/pulls/16"), 3)
            self.assertEqual(calls.count("GET graphql"), 4)
