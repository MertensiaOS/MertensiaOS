"""Foreground recovery for the temporary desktop sessions."""

import subprocess
import unittest
from unittest.mock import call, patch

from mertensia.ui import session


@patch.object(session, "_loginctl")
@patch.object(session.pwd, "getpwuid")
class SetupSessionTests(unittest.TestCase):
    def test_only_temporary_accounts_recover_from_a_greeter(self, user, loginctl):
        for name in ("mertensia-installer", "mertensia-setup"):
            with self.subTest(name=name):
                user.return_value.pw_name = name
                loginctl.reset_mock()
                loginctl.side_effect = ["c7", "greeter", ""]
                session.foreground_setup()
                self.assertEqual(
                    loginctl.call_args_list,
                    [
                        call("show-seat", "seat0", "-p", "ActiveSession", "--value"),
                        call("show-session", "c7", "-p", "Class", "--value"),
                        call("activate"),
                    ],
                )

    def test_normal_user_never_switches(self, user, loginctl):
        user.return_value.pw_name = "alice"
        session.foreground_setup()
        loginctl.assert_not_called()

    def test_leave_other_sessions_and_empty_seats_alone(self, user, loginctl):
        user.return_value.pw_name = "mertensia-setup"
        for results in (
            [""],
            ["2", "user"],
            ["c3", subprocess.TimeoutExpired("loginctl", 10)],
        ):
            loginctl.reset_mock()
            loginctl.side_effect = results
            session.foreground_setup()
            self.assertNotIn(call("activate"), loginctl.call_args_list)
