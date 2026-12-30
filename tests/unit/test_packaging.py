"""Exercise the application files assembled by the image COPY instructions."""

import configparser
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import tomllib
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
MODULE_ROOT = "/usr/lib/mertensia/python"
SPEC = importlib.util.spec_from_file_location(
    "install_image_files", ROOT / "scripts/install-image-files.py"
)
image_files = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(image_files)


class ApplicationPackagingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.image = Path(self.temporary.name) / "image"
        self.image.mkdir()
        self.stage("Containerfile")

    def stage(self, filename):
        # Follow scratch staging and final COPY --from instructions. RPM outputs
        # are built externally, but all source application/config files are real.
        stages = {}
        image = self.image
        for line in (ROOT / filename).read_text().splitlines():
            if line.startswith("FROM "):
                fields = shlex.split(line)
                if "AS" in fields:
                    name = fields[fields.index("AS") + 1]
                    image = Path(self.temporary.name) / (filename + "-" + name)
                    image.mkdir(exist_ok=True)
                    stages[name] = image
                else:
                    image = self.image
                continue
            if (
                line.startswith("RUN --mount=type=bind,from=")
                and "-files,target=" in line
            ):
                role = "payload" if filename == "Containerfile" else "installer"
                image_files.install(
                    ROOT / f"scripts/{role}-files.json", stages[f"{role}-files"], image
                )
            if not line.startswith("COPY "):
                continue
            fields = shlex.split(line)
            if fields[1].startswith("--from="):
                name = fields.pop(1).split("=", 1)[1]
                if name in {"accountsservice-build", "gnome-control-center-build"}:
                    continue  # Compiled RPMs, not source application files.
                source_root = stages[name]
            else:
                source_root = ROOT
            for source_name in fields[1:-1]:
                source = source_root / source_name.lstrip("/")
                target = image / fields[-1].lstrip("/")
                if len(fields) > 3:
                    target /= source.name
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, target, dirs_exist_ok=True)
                else:
                    shutil.copy2(source, target)

    def launcher(self, installed_path, *arguments, input_text=None):
        executable = self.image / installed_path.lstrip("/")
        # Relocate only the image's absolute module root into this fixture;
        # execute the real shebang so Python's isolation flags are exercised.
        source = executable.read_text()
        self.assertTrue(source.startswith("#!/usr/bin/python3 -I\n"))
        executable.write_text(
            source.replace(MODULE_ROOT, str(self.image / MODULE_ROOT.lstrip("/")))
        )
        executable.chmod(0o755)
        poison = Path(self.temporary.name) / "poison"
        poison.mkdir(exist_ok=True)
        (poison / "mertensia.py").write_text(
            'raise RuntimeError("untrusted module imported")\n'
        )
        return subprocess.run(
            [str(executable), *arguments],
            input=input_text,
            text=True,
            capture_output=True,
            timeout=15,
            cwd=poison,
            env=dict(os.environ, PYTHONPATH=str(poison), PYTHONDONTWRITEBYTECODE="1"),
        )

    def test_payload_launchers_import_the_installed_packages_in_isolated_mode(self):
        self.assertFalse((self.image / "build").exists())
        self.assertFalse((self.image / "configure-payload.sh").exists())
        self.assertTrue((self.image / "usr/lib/pam.d/mertensia-password").is_file())
        result = self.launcher("/usr/bin/mertensia-firstboot", "--help")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--add-user", result.stdout)
        result = self.launcher("/usr/bin/mertensia-accounts", "--help")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Manage encrypted MertensiaOS user accounts", result.stdout)
        result = self.launcher("/usr/bin/mertensia-system", "--help")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("--page {updates,accounts}", result.stdout)
        result = self.launcher("/usr/libexec/mertensia-update-helper", "download")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("untrusted module", result.stderr)
        result = self.launcher("/usr/libexec/mertensia-boot-health", "--help")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("collect", result.stdout)
        result = self.launcher("/usr/bin/mertensia-update", "--help")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("resume", result.stdout)
        result = self.launcher(
            "/usr/libexec/mertensia-accounts-helper", input_text="{}\n"
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["event"], "error")
        self.assertNotIn("untrusted module", result.stderr)
        self.assertFalse(
            (self.image / MODULE_ROOT.lstrip("/") / "mertensia/installer").exists()
        )

    def test_system_app_entry_points_and_update_policy_are_installed(self):
        applications = self.image / "usr/share/applications"
        system = configparser.ConfigParser(interpolation=None)
        system.read(applications / "org.mertensia.System.desktop")
        self.assertEqual(system["Desktop Entry"]["Exec"], "/usr/bin/mertensia-system")
        self.assertEqual(
            system["Desktop Action Accounts"]["Exec"],
            "/usr/bin/mertensia-system --page accounts",
        )
        self.assertEqual(
            system["Desktop Action Updates"]["Exec"],
            "/usr/bin/mertensia-system --page updates",
        )
        accounts = configparser.ConfigParser(interpolation=None)
        accounts.read(applications / "org.mertensia.Accounts.desktop")
        self.assertEqual(accounts["Desktop Entry"]["NoDisplay"], "true")
        self.assertTrue(
            (
                self.image
                / "usr/share/icons/hicolor/scalable/apps/org.mertensia.System.svg"
            ).is_file()
        )
        policy = ET.parse(
            self.image / "usr/share/polkit-1/actions/org.mertensia.Updates.policy"
        )
        action = policy.find("action")
        self.assertEqual(action.attrib["id"], "org.mertensia.updates.manage")
        self.assertEqual(
            action.find("annotate").text, "/usr/libexec/mertensia-update-helper"
        )
        self.assertEqual(action.find("defaults/allow_any").text, "no")

    def test_installer_overlay_imports_its_helper_and_uses_shared_branding(self):
        self.stage("Containerfile.installer")
        result = self.launcher("/usr/libexec/mertensia-installer-helper", "--help")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("discard-prepared", result.stdout)
        self.assertTrue(
            (self.image / "usr/share/mertensia/branding/installer.css").is_file()
        )
        self.assertTrue(
            (self.image / "usr/share/mertensia/branding/firstboot.css").is_file()
        )
        self.assertFalse(
            (self.image / "usr/share/mertensia-installer/branding").exists()
        )

    def test_wallpaper_catalogue_and_theme_defaults_resolve_to_installed_images(self):
        import cairo

        catalogue = ET.parse(
            self.image
            / "usr/share/gnome-background-properties/mertensia-wallpapers.xml"
        )
        wallpapers = catalogue.findall("wallpaper")
        self.assertEqual(len(wallpapers), 3)
        installed = set()
        for wallpaper in wallpapers:
            self.assertEqual(wallpaper.get("deleted"), "false")
            self.assertEqual(wallpaper.findtext("options"), "zoom")
            for tag in ("filename", "filename-dark"):
                path = wallpaper.findtext(tag)
                with self.subTest(wallpaper=wallpaper.findtext("name"), theme=tag):
                    image = cairo.ImageSurface.create_from_png(
                        str(self.image / path.lstrip("/"))
                    )
                    self.assertEqual(
                        (image.get_width(), image.get_height()), (3840, 2160)
                    )
                    self.assertEqual(image.get_format(), cairo.FORMAT_RGB24)
                    installed.add(path)
        self.assertEqual(len(installed), 6)

        schemas = Path(self.temporary.name) / "wallpaper-schemas"
        schemas.mkdir()
        for source in Path("/usr/share/glib-2.0/schemas").glob("*.xml"):
            shutil.copy2(source, schemas / source.name)
        for source in (self.image / "usr/share/glib-2.0/schemas").glob(
            "*.gschema.override"
        ):
            shutil.copy2(source, schemas / source.name)
        subprocess.run(["glib-compile-schemas", "--strict", str(schemas)], check=True)
        for key, filename in (
            ("picture-uri", "quiet-bloom-light.png"),
            ("picture-uri-dark", "quiet-bloom-dark.png"),
        ):
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.background", key],
                check=True,
                text=True,
                capture_output=True,
                env=dict(
                    os.environ,
                    GSETTINGS_SCHEMA_DIR=str(schemas),
                    GSETTINGS_BACKEND="memory",
                ),
            )
            path = f"/usr/share/backgrounds/mertensia/{filename}"
            self.assertEqual(result.stdout.strip(), f"'file://{path}'")
            self.assertIn(path, installed)

    def test_accounts_icon_is_discoverable_after_rebuilding_inherited_cache(self):
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        desktop = configparser.ConfigParser(interpolation=None)
        desktop.read(
            self.image / "usr/share/applications/org.mertensia.Accounts.desktop"
        )
        icon_name = desktop["Desktop Entry"]["Icon"]
        icon_root = self.image / "usr/share/icons"
        theme = icon_root / "hicolor"
        apps = theme / "scalable/apps"
        icon = apps / f"{icon_name}.svg"
        artwork = icon.read_bytes()
        shutil.copy2("/usr/share/icons/hicolor/index.theme", theme / "index.theme")
        # Model an inherited RPM cache that predates our source-installed icon.
        icon.unlink()
        (apps / "existing-app.svg").write_bytes(artwork)
        subprocess.run(
            ["gtk-update-icon-cache", "--force", str(theme)],
            check=True,
            capture_output=True,
        )
        directory_stat = apps.stat()
        icon.write_bytes(artwork)
        # Image layers may retain directory timestamps older than the cache.
        os.utime(apps, ns=(directory_stat.st_atime_ns, directory_stat.st_mtime_ns))

        def lookup():
            icons = Gtk.IconTheme.new()
            icons.set_search_path([str(icon_root)])
            icons.set_theme_name("hicolor")
            return icons.has_icon(icon_name)

        self.assertFalse(lookup())
        configuration = (ROOT / "scripts/configure-payload.sh").read_text()
        command = next(
            line.strip()
            for line in configuration.splitlines()
            if line.strip().startswith("gtk-update-icon-cache ")
        )
        arguments = shlex.split(command)
        self.assertEqual(arguments[-1], "/usr/share/icons/hicolor")
        arguments[-1] = str(theme)
        subprocess.run(arguments, check=True, capture_output=True)
        self.assertTrue(lookup())

    def test_configuration_keeps_the_system_paths_used_by_services_and_policies(self):
        for name in (
            "usr/lib/tmpfiles.d/mertensia.conf",
            "usr/lib/tmpfiles.d/mertensia-firstboot.conf",
            "usr/lib/sysusers.d/mertensia-firstboot.conf",
            "usr/lib/systemd/system/mertensia-firstboot-retire.path",
            "usr/lib/systemd/system/mertensia-firstboot-retire.service",
            "usr/lib/systemd/system/mertensia-firstboot-finish.timer",
            "usr/lib/systemd/system/mertensia-firstboot-finish.service",
            "usr/libexec/mertensia-home-storage",
            "usr/lib/systemd/system/mertensia-home-storage.service",
            "usr/lib/systemd/system/mertensia-home-storage.timer",
            "usr/lib/systemd/system/mertensia-login-users.path",
            "usr/lib/systemd/system/mertensia-login-users.service",
            "usr/lib/systemd/system/bootc-fetch-apply-updates.service.d/50-mertensia-stage.conf",
            "usr/lib/systemd/system/bootc-fetch-apply-updates.timer.d/50-mertensia-daily.conf",
            "usr/lib/systemd/system/mertensia-update-status.service",
            "usr/lib/tmpfiles.d/mertensia-updates.conf",
            "usr/share/glib-2.0/schemas/zz-mertensia-software.gschema.override",
            "usr/lib/systemd/user/gnome-software.service.d/50-mertensia-session.conf",
            "usr/lib/systemd/system/mertensia-boot-health-status.service",
            "usr/lib/systemd/system/greenboot-healthcheck.service.d/50-mertensia-desktop.conf",
            "usr/lib/systemd/system/greenboot-set-rollback-trigger.service.d/50-mertensia-installed.conf",
            "usr/lib/greenboot/check/required.d/50-mertensia-desktop.sh",
            "usr/lib/systemd/journald.conf.d/50-mertensia-boot-health.conf",
            "usr/lib/tmpfiles.d/mertensia-boot-health.conf",
            "etc/greenboot/greenboot.conf",
            "etc/xdg/autostart/org.mertensia.BootHealth.desktop",
            "usr/share/applications/org.mertensia.BootHealth.desktop",
            "usr/share/flatpak/remotes.d/flathub.flatpakrepo",
            "usr/share/polkit-1/actions/org.mertensia.Accounts.policy",
            "usr/share/mertensia/homed-accounts-only",
            "etc/containers/policy.json",
            "usr/lib/os-release",
        ):
            with self.subTest(path=name):
                self.assertTrue((self.image / name).is_file())

    def test_only_live_installer_disables_locking_and_sleep(self):
        override = "usr/share/glib-2.0/schemas/zz-mertensia-installer.gschema.override"
        sleep_config = "etc/systemd/sleep.conf.d/90-mertensia-installer.conf"
        self.assertFalse((self.image / override).exists())
        self.assertFalse((self.image / sleep_config).exists())
        self.stage("Containerfile.installer")

        # Compile against real GNOME schemas and read the effective defaults.
        schemas = Path(self.temporary.name) / "schemas"
        schemas.mkdir()
        for source in Path("/usr/share/glib-2.0/schemas").glob("*.xml"):
            shutil.copy2(source, schemas / source.name)
        shutil.copy2(self.image / override, schemas)
        subprocess.run(["glib-compile-schemas", "--strict", str(schemas)], check=True)
        for schema, key, expected in (
            ("org.gnome.desktop.lockdown", "disable-lock-screen", "true"),
            ("org.gnome.desktop.screensaver", "lock-enabled", "false"),
        ):
            with self.subTest(schema=schema, key=key):
                result = subprocess.run(
                    ["gsettings", "get", schema, key],
                    check=True,
                    text=True,
                    capture_output=True,
                    env=dict(
                        os.environ,
                        GSETTINGS_SCHEMA_DIR=str(schemas),
                        GSETTINGS_BACKEND="memory",
                    ),
                )
                self.assertEqual(result.stdout.strip(), expected)
        config = configparser.ConfigParser()
        config.read(self.image / sleep_config)
        for setting in (
            "AllowSuspend",
            "AllowHibernation",
            "AllowHybridSleep",
            "AllowSuspendThenHibernate",
        ):
            self.assertFalse(config.getboolean("Sleep", setting))

    def test_setup_protections_are_limited_to_the_disposable_session(self):
        shell = self.image / "usr/share/mertensia/setup-shell.conf"
        self.assertIn("TimeoutStartSec=180s", shell.read_text().splitlines())
        self.assertNotIn("ExecStartPost=", shell.read_text())
        commands = [
            shlex.split(line.split("=", 1)[1])
            for line in shell.read_text().splitlines()
            if line.startswith("ExecStartPre=")
        ]
        # Exercise the actual pre-start commands in an isolated account store.
        environment = dict(
            os.environ,
            GSETTINGS_BACKEND="keyfile",
            XDG_CONFIG_HOME=str(Path(self.temporary.name) / "setup-config"),
        )
        for command in commands:
            subprocess.run(command, env=environment, check=True, capture_output=True)
        for schema, key, expected in (
            ("org.gnome.desktop.lockdown", "disable-lock-screen", "true"),
            ("org.gnome.desktop.screensaver", "lock-enabled", "false"),
        ):
            result = subprocess.run(
                ["gsettings", "get", schema, key],
                env=environment,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.stdout.strip(), expected)
        unit = configparser.ConfigParser()
        unit.read(self.image / "usr/lib/systemd/user/mertensia-setup-awake.service")
        self.assertEqual(unit["Unit"]["ConditionUser"], "mertensia-setup")
        self.assertEqual(unit["Unit"]["PartOf"], "gnome-session.target")
        self.assertEqual(unit["Install"]["WantedBy"], "gnome-session.target")
        self.assertIn(
            "--what=sleep:handle-lid-switch:handle-suspend-key:handle-hibernate-key",
            unit["Service"]["ExecStart"],
        )
        self.assertIn("--mode=block", unit["Service"]["ExecStart"])
        for account in (
            "system/config/tmpfiles.d/mertensia-firstboot-tmpfiles.conf",
            "installer/config/tmpfiles.d/mertensia-installer-tmpfiles.conf",
        ):
            self.assertIn(
                "/usr/share/mertensia/setup-shell.conf", (ROOT / account).read_text()
            )
        self.assertIn(
            "systemctl --global enable mertensia-setup-awake.service",
            (ROOT / "scripts/configure-payload.sh").read_text(),
        )

    def test_native_splash_and_install_defaults_are_shared_with_the_live_image(self):
        theme = self.image / "usr/share/plymouth/themes/mertensia"
        config = configparser.ConfigParser()
        config.read(theme / "mertensia.plymouth")
        self.assertEqual(config["Plymouth Theme"]["ModuleName"], "two-step")
        self.assertEqual(
            config["two-step"]["ImageDir"], "/usr/share/plymouth/themes/mertensia"
        )
        for filename in ("entry.png", "watermark.png"):
            self.assertEqual((theme / filename).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        daemon = self.image / "etc/plymouth/plymouthd.conf"
        config.read(daemon)
        self.assertEqual(config["Daemon"]["Theme"], "mertensia")
        defaults = self.image / "usr/lib/bootc/install/20-mertensia-plymouth.toml"
        self.assertEqual(
            tomllib.loads(defaults.read_text())["install"]["kargs"], ["quiet", "rhgb"]
        )
        self.assertFalse(
            (self.image / "usr/lib/bootc/kargs.d/20-mertensia-plymouth.toml").exists()
        )
        before = {
            str(path.relative_to(theme)): path.read_bytes() for path in theme.iterdir()
        }
        self.stage("Containerfile.installer")
        self.assertEqual(
            before,
            {
                str(path.relative_to(theme)): path.read_bytes()
                for path in theme.iterdir()
            },
        )
        self.assertTrue(
            (
                self.image / "usr/lib/dracut/dracut.conf.d/50-mertensia-plymouth.conf"
            ).is_file()
        )
        self.assertTrue(
            (self.image / "usr/libexec/mertensia-check-plymouth-initrd").is_file()
        )

    def test_updates_are_staged_without_reboots_and_disabled_in_disposable_images(self):
        units = ROOT / "system/config/systemd"
        service = (
            units / "bootc-fetch-apply-updates.service.d/50-mertensia-stage.conf"
        ).read_text()
        self.assertIn("ExecStart=\nExecStart=/usr/bin/mertensia-update stage", service)
        self.assertNotIn("--apply", service)
        timer = (
            units / "bootc-fetch-apply-updates.timer.d/50-mertensia-daily.conf"
        ).read_text()
        for setting in (
            "OnBootSec=\n",
            "OnUnitInactiveSec=\n",
            "OnCalendar=daily",
            "Persistent=true",
            "RandomizedDelaySec=1h",
        ):
            self.assertIn(setting, timer)
        for name in ("Containerfile.installer", "Containerfile.dev"):
            text = (ROOT / name).read_text()
            if name == "Containerfile.installer":
                text += (ROOT / "scripts/configure-installer.sh").read_text()
            self.assertIn(
                "bootc-fetch-apply-updates.timer bootc-fetch-apply-updates.service mertensia-update-status.service",
                text,
            )
        session = (
            units / "user/gnome-software.service.d/50-mertensia-session.conf"
        ).read_text()
        self.assertIn("WantedBy=gnome-session.target", session)
        self.assertIn("ConditionUser=!mertensia-setup", session)
        self.assertIn(
            "systemctl --global mask gnome-software.service",
            (ROOT / "scripts/configure-installer.sh").read_text(),
        )

    def test_only_supported_installed_payload_enables_recovery(self):
        payload = (ROOT / "scripts/configure-payload.sh").read_text()
        self.assertIn(
            "systemctl enable greenboot-healthcheck.service mertensia-boot-health-status.service",
            payload,
        )
        self.assertIn(
            "systemctl --global mask grub-boot-success.timer grub-boot-success.service",
            payload,
        )
        self.assertIn("! rpm -q greenboot-default-health-checks", payload)
        for name in ("Containerfile.installer", "Containerfile.dev"):
            text = (ROOT / name).read_text()
            if name == "Containerfile.installer":
                text += (ROOT / "scripts/configure-installer.sh").read_text()
            self.assertIn(
                "systemctl mask greenboot-healthcheck.service greenboot-set-rollback-trigger.service",
                text,
            )
            self.assertIn("/etc/xdg/autostart/org.mertensia.BootHealth.desktop", text)
        self.stage("Containerfile.installer")
        for name in (
            "usr/lib/image-builder/bootc/iso.yaml",
            "usr/share/polkit-1/actions/org.mertensia.Installer.policy",
        ):
            with self.subTest(path=name):
                self.assertTrue((self.image / name).is_file())
        self.assertFalse((self.image / "etc/systemd/system/var-tmp.mount").exists())

    def test_brave_policies_and_default_handlers(self):
        root = self.image / "etc/brave/policies"
        self.assertEqual(
            json.loads((root / "managed/mertensia.json").read_text()),
            {
                "SitePerProcess": True,
            },
        )
        self.assertEqual(
            json.loads((root / "recommended/mertensia.json").read_text()),
            {
                "SafeBrowsingProtectionLevel": 1,
                "BackgroundModeEnabled": False,
                "SearchSuggestEnabled": False,
                "NetworkPredictionOptions": 2,
                "SpellCheckServiceEnabled": False,
            },
        )
        defaults = configparser.ConfigParser()
        defaults.read(self.image / "usr/share/applications/gnome-mimeapps.list")
        self.assertEqual(
            dict(defaults["Default Applications"]),
            {
                mime: "brave-origin.desktop;"
                for mime in (
                    "x-scheme-handler/http",
                    "x-scheme-handler/https",
                    "text/html",
                    "application/xhtml+xml",
                )
            },
        )


if __name__ == "__main__":
    unittest.main()
