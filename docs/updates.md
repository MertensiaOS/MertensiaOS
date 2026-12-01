# Automatic updates

Use **Mertensia System → OS Updates** for MertensiaOS itself and **Software**
for apps you installed. The preinstalled Brave Origin browser updates with
MertensiaOS. Open **Firmware** separately to check for device firmware updates.

## Desktop controls

1. Open **Mertensia System → OS Updates**. You can also get there from
   **Settings → System → OS Updates** or by clicking an OS update notification.
2. Select **Check and Download** and authenticate as an administrator. You can
   close the window while the download runs.
3. When the update is ready, save your work and select **Restart…** or restart
   as you normally would. The new system version starts on that boot.

Use the automatic-download switch in **OS Updates** to choose whether the
system downloads updates in the background. Turning it off keeps any update
already downloaded for the next restart. A download already in progress can
still finish.

## Application updates and permissions

Open **Software → Updates**. Software can update apps in the background by
default. Apps use their new version the next time you open them.

If an update requests additional permissions, open its details and review the
new access before updating. Check flagged apps before selecting **Update All**,
since it can approve those permission changes. Use Software's preferences to
change automatic app updates and notifications.

## OS staging and restart

Automatic OS updates check daily on unmetered connections. An update can wait
if you're offline or your connection is metered. MertensiaOS tells you when
the download is ready. You choose when to restart.

If a download fails, open **Update details** for the last attempt. Once
you're on an unmetered connection and have enough free space, try
**Check and Download** again. **No update staged** means nothing is waiting
for your next restart.

## After recovery or manual rollback

If MertensiaOS restores a previous system version, it pauses automatic OS
downloads to avoid downloading the same problematic update again. Your app
updates continue through Software.

Open the recovery notification to see what happened. Once you've addressed
the problem, an administrator can select **Resume Updates…**. This clears
the pause. Your download setting still applies, and you still choose when to
restart.

See [Recovery and backups](recovery.md) if you need help starting the computer.
For service diagnostics, CLI controls or a manual rollback, see the
[update reference](update-reference.md).
