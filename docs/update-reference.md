# Update reference

For day-to-day tasks, see [Automatic updates](updates.md). This reference covers
update authorization, service behavior, diagnostics and rollback.

## Desktop integration

Reading status requires no authentication. Download, resume and timer changes
require an active local administrator's authentication through Polkit. The
desktop app runs without root privileges; its separate helper accepts only these
fixed operations and independently checks the original caller and installed
system. Account management retains its own helper and authorization policy.

Command-line entry points are `mertensia-system --page updates` and
`mertensia-system --page accounts`. The older `mertensia-accounts` and
`mertensia-firstboot --add-user` entry points open the shared app's Accounts
view.

## Application update policy

GNOME Software runs background Flatpak updates on both desktops, except during
setup and live installation. User installations become available when the home
unlocks. Plasma omits Discover's unattended scheduler to avoid duplicate
updates. See [app permissions](updates.md#application-updates-and-permissions)
for review and notification settings.

## OS staging and restart

The `bootc-fetch-apply-updates.timer` runs daily with up to an hour of random
delay and catches up missed runs after boot. Its service calls
`mertensia-update stage`. Users receive one notification per staged digest and
choose when to restart.

Staging requires successful Greenboot checks and completed recovery collection.
It defers on offline, metered or unknown connections, and accepts
NetworkManager's explicit or inferred unmetered state. It preserves existing
staged deployments, queued manual rollbacks and digest pins. Local development
references and references without container signature policy enforcement are
skipped. Live installers and direct development VM images mask the updater.

If a sealed download loses power before bootc records its signed origin, the
next attempt requires a matching saved download intent and authenticates the
exact manifest again under the installed signature policy. This can require
another full image download. A mismatched origin, digest or signature prevents
activation.

Failed checks leave the running deployment in place. Inspect the status and
journal before starting a new attempt.

```sh
mertensia-update status
sudo bootc status
systemctl status bootc-fetch-apply-updates.timer
journalctl -u bootc-fetch-apply-updates.service
sudo systemctl start bootc-fetch-apply-updates.service
```

`status` prints JSON. Desktop users read the public record under
`/var/lib/mertensia/updates/`. Root refreshes it from bootc. The publisher runs
after boot health collection and on `bootc-status-updated.target`. It records
boot and deployment identity, staged updates, queued rollback and recovery
state. `attempt.json` retains the last check, activity and reason for deferral
or failure. Refreshing status alone does not check the channel.

To disable or enable automatic OS staging:

```sh
sudo systemctl disable --now bootc-fetch-apply-updates.timer
sudo systemctl enable --now bootc-fetch-apply-updates.timer
```

Disabling a timer does not cancel an already running download or discard an
already staged deployment. Inspect bootc status before restarting.

## After recovery or manual rollback

A confirmed automatic recovery pauses OS staging until an administrator
acknowledges that recovery event. This prevents downloading the failing image
again. App updates continue independently. After inspecting and addressing the
failure:

```sh
sudo mertensia-update resume
```

This records an acknowledgement; it neither downloads an update nor restarts.
The next scheduled attempt can stage the channel's current image. A later
recovery event pauses staging again. Timer enablement is a separate control.

Before a manual rollback, disable the timer and wait for any running staging
service to finish. Then use `sudo bootc rollback` and restart. Re-enable the
timer when ready to follow the channel again. See [boot health](boot-health.md)
and [recovery](recovery.md) for diagnosis and encryption recovery.

## Official release order

The updater downloads official signed images with finalization locked. It reads
the release order from the downloaded deployment and compares it with the
highest order recorded on disk. For composefs it reads the local OCI config by
digest and requires fs-verity. Older, unnumbered, and conflicting releases stay
locked. An accepted deployment can be finalized without fetching the channel
again. The highest order persists across rollbacks. Manual bootc commands remain
available for explicit recovery.

## Sealed registry origins

bootc 1.17.1 records an unverified origin for composefs deployments even when
signature policy enforcement was requested. The installer preserves the
requested signed registry target. The updater checks the locked download's
registry, reference and manifest digest before correcting that same metadata in
a private mount namespace. It reads bootc status again and refuses activation if
the identity or policy changed. This controls future pulls. It cannot
authenticate an image retroactively.

For a failed trial, inspect `journalctl -b -u greenboot-healthcheck.service` and
`bootc status --json`. Keep the [recovery key](recovery.md) available.
