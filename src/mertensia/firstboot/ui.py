#!/usr/bin/python3
"""First-boot setup for the device and its first administrator."""

from __future__ import annotations

import argparse
import json
import subprocess
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

from mertensia.accounts.validation import (
    HOSTNAME_RE,
    UnlockError,
    account_error,
    recovery_key,
)
from mertensia.ui.branding import load_brand_style
from mertensia.ui.session import foreground_setup
from mertensia.ui.setup import SetupWindowBase, handle_exit, show_exit_dialog
from .picker import RegionalPicker
from .regions import (
    REGIONAL_FIELDS,
    preferred_option,
    regional_choices,
    regional_options,
    timezone_preview,
)


MARKER = Path("/var/lib/mertensia/firstboot-complete")
HELPER = "/usr/libexec/mertensia-accounts-helper"
SEALED = Path("/usr/lib/mertensia/sealed/mok.der")


class SetupError(ValueError):
    """A setup error safe to show to the user."""


class SetupWindow(SetupWindowBase):
    def __init__(self, app: Adw.Application):
        super().__init__(app, "MertensiaOS Setup", 900)
        self.add_css_class("firstboot")
        self.busy = False
        self.entries = {}
        self.selectors = {}
        self.region_choices = {}
        self.selected_regions = {}
        self.unlock_switch = None
        steps = 3 if SEALED.is_file() else 2
        box = self._page(
            "device",
            "Make this computer yours",
            "Choose a device name and the regional settings for your system.",
            f"Step 1 of {steps} · Your computer",
            "mertensia-computer-symbolic",
        )
        group = Adw.PreferencesGroup(
            title="Device",
            description="The name used to identify this computer on your network.",
        )
        self._entry(group, "hostname", "Device name")
        box.append(group)
        group = Adw.PreferencesGroup(
            title="Language and region",
            description="Make yourself at home. You can change these later in Settings.",
        )
        icons = {
            "locale": "preferences-desktop-locale-symbolic",
            "keymap": "input-keyboard-symbolic",
            "timezone": "alarm-symbolic",
        }
        for key, title, _default, _command in REGIONAL_FIELDS:
            row = Adw.ActionRow(
                title=title,
                subtitle="Loading available options…",
                sensitive=False,
                activatable=True,
                subtitle_lines=2,
                use_markup=False,
            )
            row.add_prefix(
                Gtk.Image(icon_name=icons[key], pixel_size=20, css_classes=["accent"])
            )
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _row, key=key: self._choose_region(key))
            self.selectors[key] = row
            group.add(row)
        box.append(group)
        self.time_preview = Gtk.Label(
            xalign=0, wrap=True, visible=False, css_classes=["secondary-text"]
        )
        box.append(self.time_preview)
        self.device_message = self._message(box)
        self.retry_regions = Gtk.Button(
            label="Retry loading settings", visible=False, halign=Gtk.Align.START
        )
        self.retry_regions.connect("clicked", self._load_regions)
        box.append(self.retry_regions)
        self.continue_button = self._actions(
            box, ("Continue", self._next, "suggested-action")
        )[0]
        self.continue_button.set_sensitive(False)
        self._load_regions()
        self.clock_source = GLib.timeout_add_seconds(30, self._update_time_preview)
        self.connect("unrealize", lambda *_: GLib.source_remove(self.clock_source))
        box = self._page(
            "account",
            "Create your account",
            "Your password protects your personal files and unlocks your encrypted home.",
            f"Step 2 of {steps} · Your account",
            "mertensia-key-symbolic",
        )
        group = Adw.PreferencesGroup(title="About you")
        self._entry(group, "real_name", "Full name")
        self._entry(group, "username", "Username")
        box.append(group)
        group = Adw.PreferencesGroup(
            title="Protect your files",
            description="Use at least 8 characters. There is no separate recovery key for your home; keep your password somewhere safe.",
        )
        self._entry(group, "password", "Password", password=True)
        self._entry(group, "confirm", "Confirm password", password=True)
        box.append(group)
        box.append(
            Gtk.Label(
                label="Your first account will be an administrator.",
                xalign=0,
                wrap=True,
                css_classes=["secondary-text"],
            )
        )
        self.message = self._message(box)
        self.submit = self._actions(
            box,
            ("Back", lambda *_: self.stack.set_visible_child_name("device"), "flat"),
            (
                "Continue" if steps == 3 else "Create account",
                self._submit,
                "suggested-action",
            ),
        )[-1]
        if steps == 3:
            self._build_unlock()
        box = self._page(
            "working",
            "Creating your account",
            "Setting up your encrypted home. This may take a little while.",
            "Finishing setup",
            "mertensia-install-symbolic",
        )
        self.spinner = Gtk.Spinner(
            spinning=False, halign=Gtk.Align.START, width_request=32, height_request=32
        )
        box.append(self.spinner)
        box = self._page(
            "complete",
            "You’re all set",
            "Your encrypted account is ready. Use your new password to sign in.",
            "Welcome to MertensiaOS",
            "mertensia-check-symbolic",
        )
        self.completion_message = Gtk.Label(
            label="Opening the sign-in screen…",
            wrap=True,
            xalign=0,
            css_classes=["secondary-text"],
        )
        box.append(self.completion_message)
        self.stack.set_visible_child_name("device")

    def _build_unlock(self):
        box = self._page(
            "unlock",
            "Unlock the system disk",
            "You’ll still use your password to sign in and unlock your files.",
            "Step 3 of 3 · Startup",
            "mertensia-key-symbolic",
        )
        group = Adw.PreferencesGroup()
        self.unlock_switch = Adw.SwitchRow(
            title="Unlock automatically with the TPM",
            active=True,
            subtitle="Use this computer’s security chip to unlock the system disk at startup.",
        )
        group.add(self.unlock_switch)
        box.append(group)
        self.key_group = Adw.PreferencesGroup(
            title="System recovery key",
            description="Enter the key you saved during installation. Hyphens are optional. Keep the key safe for recovery.",
        )
        self.unlock_key = Adw.PasswordEntryRow(title="Recovery key")
        self.key_group.add(self.unlock_key)
        box.append(self.key_group)
        self.manual_note = Gtk.Label(
            label=(
                "Setup will skip TPM enrollment. Keep your recovery key handy for startup.\n\n"
                "An earlier attempt may already have enabled automatic unlock. "
                "To disable it, sign in and run this command in a terminal.\n"
                "sudo mertensia-reseal-root --disable-tpm-unlock"
            ),
            selectable=True,
            visible=False,
            wrap=True,
            xalign=0,
            css_classes=["secondary-text"],
        )
        box.append(self.manual_note)
        self.unlock_message = self._message(box)
        self.unlock_switch.connect("notify::active", self._toggle_unlock)
        self._actions(
            box,
            ("Back", self._back_to_account, "flat"),
            ("Finish setup", self._submit, "suggested-action"),
        )

    def _toggle_unlock(self, *_args):
        active = self.unlock_switch.get_active()
        self.key_group.set_visible(active)
        self.manual_note.set_visible(not active)
        self.unlock_message.set_visible(False)
        if not active:
            self.unlock_key.set_text("")

    def _back_to_account(self, *_args):
        self.unlock_key.set_text("")
        self.unlock_message.set_visible(False)
        self.stack.set_visible_child_name("account")

    def _close_requested(self, *_args) -> bool:
        if self._close_dialog is not None:
            return True
        busy = self.busy
        if busy:
            dialog = Adw.AlertDialog(
                heading="Your account is being created",
                body="Keep setup open until your encrypted account is ready.",
            )
        else:
            dialog = Adw.AlertDialog(
                heading="Leave setup?",
                body="You can return to setup, restart, or shut down this computer. Restarting or shutting down loses any unsaved setup choices.",
            )
        return show_exit_dialog(self, dialog, "Return to setup", busy)

    def _close_response(self, _dialog, response: str) -> None:
        handle_exit(self, response, self.busy)

    def _update_style(self, *_args):
        if self.css_provider:
            Gtk.StyleContext.remove_provider_for_display(
                self.get_display(), self.css_provider
            )
        self.css_provider = load_brand_style(
            self.get_display(),
            self.style_manager.get_dark(),
            self.style_manager.get_high_contrast(),
            stylesheets=("installer.css", "firstboot.css"),
        )

    def _page(self, name, title, body, step, icon):
        scroll = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True
        )
        clamp = Adw.Clamp(
            maximum_size=688, tightening_threshold=520, unit=Adw.LengthUnit.PX
        )
        box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=16,
            margin_top=24,
            margin_bottom=24,
            margin_start=24,
            margin_end=24,
            valign=Gtk.Align.CENTER,
        )
        intro = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        image = Gtk.Image.new_from_icon_name(icon)
        image.set_pixel_size(32)
        image.set_halign(Gtk.Align.START)
        image.add_css_class("page-icon")
        if name == "complete":
            image.add_css_class("success-icon")
        intro.append(image)
        intro.append(Gtk.Label(label=step, xalign=0, css_classes=["step-label"]))
        intro.append(
            Gtk.Label(
                label=title,
                xalign=0,
                wrap=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR,
                css_classes=["page-title"],
                accessible_role=Gtk.AccessibleRole.HEADING,
            )
        )
        intro.append(
            Gtk.Label(label=body, xalign=0, wrap=True, css_classes=["page-description"])
        )
        box.append(intro)
        clamp.set_child(box)
        scroll.set_child(clamp)
        self.stack.add_named(scroll, name)
        return box

    def _entry(self, group, key, title, value="", password=False):
        entry = (
            Adw.PasswordEntryRow(title=title) if password else Adw.EntryRow(title=title)
        )
        entry.set_text(value)
        self.entries[key] = entry
        group.add(entry)

    def _load_regions(self, *_args):
        self.retry_regions.set_visible(False)
        self.device_message.set_visible(False)
        self.continue_button.set_sensitive(False)
        for row in self.selectors.values():
            row.set_sensitive(False)
            row.set_subtitle("Loading available options…")

        def worker():
            try:
                options = regional_options()
            except (OSError, subprocess.SubprocessError, ValueError):
                GLib.idle_add(self._regions_loaded, None)
            else:
                GLib.idle_add(self._regions_loaded, options)

        threading.Thread(target=worker, daemon=True).start()

    def _regions_loaded(self, options):
        if options is None:
            self.continue_button.set_sensitive(False)
            for row in self.selectors.values():
                row.set_sensitive(False)
                row.set_subtitle("Settings unavailable · Retry below")
            self.device_message.set_text(
                "Could not load languages, keyboard layouts and time zones. Try loading them again."
            )
            self.device_message.set_visible(True)
            self.retry_regions.set_visible(True)
            return False
        self.retry_regions.set_visible(False)
        self.device_message.set_visible(False)
        for key, _title, default, _command in REGIONAL_FIELDS:
            choices = regional_choices(key, options[key])
            self.region_choices[key] = choices
            previous = self.selected_regions.get(key)
            preferred = previous.value if previous else default
            choice = choices[
                preferred_option([choice.value for choice in choices], preferred)
            ]
            self._region_selected(key, choice)
            self.selectors[key].set_sensitive(True)
        self.continue_button.set_sensitive(True)
        return False

    def _choose_region(self, key):
        picker = RegionalPicker(
            key,
            self.region_choices[key],
            self.selected_regions[key].value,
            lambda choice: self._region_selected(key, choice),
        )
        picker.present(self)

    def _region_selected(self, key, choice):
        self.selected_regions[key] = choice
        self.selectors[key].set_subtitle(choice.title)
        self._update_time_preview()

    def _update_time_preview(self):
        choice = self.selected_regions.get("timezone")
        if choice:
            self.time_preview.set_text(f"Local time: {timezone_preview(choice.value)}")
            self.time_preview.set_visible(True)
        return True

    def _regional_values(self):
        return {
            key: self.selected_regions[key].value
            if key in self.selected_regions
            else ""
            for key in self.selectors
        }

    def _message(self, box):
        label = Gtk.Label(
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            xalign=0,
            visible=False,
            css_classes=["error"],
        )
        box.append(label)
        return label

    def _actions(self, box, *actions):
        row = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            column_spacing=12,
            row_spacing=12,
            max_children_per_line=len(actions),
            css_classes=["actions"],
        )
        buttons = []
        for title, callback, style in actions:
            button = Gtk.Button(label=title, css_classes=["action-button", style])
            button.connect("clicked", callback)
            row.insert(button, -1)
            buttons.append(button)
        box.append(row)
        return buttons

    def _next(self, *_args):
        hostname = self.entries["hostname"].get_text().strip()
        if not HOSTNAME_RE.fullmatch(hostname):
            self.device_message.set_text(
                "Enter a device name using letters, numbers or hyphens. Start and end each part with a letter or number."
            )
            self.device_message.set_visible(True)
            self.entries["hostname"].grab_focus()
            return
        if not self.continue_button.get_sensitive() or not all(
            self._regional_values().values()
        ):
            self.device_message.set_text(
                "Wait for the regional settings to load, then choose an option in each selector."
            )
            self.device_message.set_visible(True)
            return
        self.device_message.set_visible(False)
        self.stack.set_visible_child_name("account")

    def _submit(self, *_args) -> None:
        if self.busy:
            return
        values = {key: entry.get_text() for key, entry in self.entries.items()}
        for entry in self.entries.values():
            entry.remove_css_class("error")
        error = account_error(values)
        if error:
            key, message = error
            self.message.set_text(message)
            self.message.set_visible(True)
            self.entries[key].add_css_class("error")
            self.entries[key].grab_focus()
            return
        values.pop("confirm")
        values.update(self._regional_values(), firstboot=True, admin=True)
        if self.unlock_switch is not None:
            if self.stack.get_visible_child_name() == "account":
                self.stack.set_visible_child_name("unlock")
                return
            if self.unlock_switch.get_active():
                try:
                    values["recovery_key"] = recovery_key(self.unlock_key.get_text())
                except UnlockError as error:
                    self.unlock_message.set_text(str(error))
                    self.unlock_message.set_visible(True)
                    self.unlock_key.grab_focus()
                    return
                self.unlock_key.set_text("")
            self.unlock_message.set_visible(False)
        self.submit.set_sensitive(False)
        self.busy = True
        self.message.set_visible(False)
        self.spinner.start()
        self.stack.set_visible_child_name("working")

        def worker():
            try:
                data = self._create_account(values)
                if not isinstance(data, dict):
                    raise SetupError(
                        "The account service returned an invalid response."
                    )
            except SetupError as error:
                data = {"event": "error", "message": str(error)}
            except Exception:
                data = {
                    "event": "error",
                    "message": "Could not finish setup. Check your settings and try again.",
                }
            values["password"] = ""
            values.pop("recovery_key", None)
            GLib.idle_add(self._done, data)

        threading.Thread(target=worker, daemon=True).start()

    def _create_account(self, values):
        result = subprocess.run(
            ["pkexec", HELPER],
            input=json.dumps(values) + "\n",
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        responses = result.stdout.splitlines()
        if responses:
            return json.loads(responses[-1])
        if result.returncode == 126:
            raise SetupError(
                "Authentication was cancelled. Try again to create the account."
            )
        if result.returncode == 127:
            raise SetupError(
                "Authorization failed. Sign in as an administrator and try again."
            )
        raise SetupError("The account service returned no response. Please try again.")

    def _done(self, data: dict) -> bool:
        self.busy = False
        self.spinner.stop()
        if data.get("event") == "complete":
            self.entries["password"].set_text("")
            self.entries["confirm"].set_text("")
            warning = data.get("warning")
            if isinstance(warning, str) and warning:
                self.completion_message.set_text(warning)
            self.stack.set_visible_child_name("complete")
        elif data.get("event") == "unlock-error":
            self.submit.set_sensitive(True)
            self.unlock_message.set_text(data["message"])
            self.unlock_message.set_visible(True)
            self.stack.set_visible_child_name("unlock")
            self.unlock_key.grab_focus()
        else:
            self.message.set_text(data.get("message", "Account creation failed."))
            self.message.set_visible(True)
            self.submit.set_sensitive(True)
            self.stack.set_visible_child_name("account")
        return False


class SetupApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.mertensia.Firstboot")

    def do_activate(self):
        if MARKER.exists():
            self.quit()
            return
        if window := self.get_active_window():
            window.present()
            return
        window = SetupWindow(self)
        window.present()
        threading.Thread(target=foreground_setup, daemon=True).start()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--add-user", action="store_true")
    args = parser.parse_args()
    if args.add_user:
        from mertensia.accounts.ui import main as accounts_main

        return accounts_main(["--add-user"])
    return SetupApp().run()


if __name__ == "__main__":
    raise SystemExit(main())
