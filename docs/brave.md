# Brave Origin

MertensiaOS ships the stable Brave Origin RPM. Desktop launchers pass
`--skip-origin-startup-dialog`. Profiles live in
`~/.config/BraveSoftware/Brave-Origin` inside each encrypted home.

## System H.264 support

Both desktops use Fedora® `noopenh264`, which provides a library interface
without the codec. Apps that rely on it may fail to play or record H.264.
Hardware and bundled codecs vary by application.

## Policies

Root-owned JSON under `/etc/brave/policies/` configures the browser:

| Policy                        | Value          | Enforcement |
| ----------------------------- | -------------- | ----------- |
| `SitePerProcess`              | `true`         | Mandatory   |
| `SafeBrowsingProtectionLevel` | `1` (standard) | Recommended |
| `BackgroundModeEnabled`       | `false`        | Recommended |
| `SearchSuggestEnabled`        | `false`        | Recommended |
| `NetworkPredictionOptions`    | `2` (disabled) | Recommended |
| `SpellCheckServiceEnabled`    | `false`        | Recommended |

Open `brave://policy` to see effective policy values and errors. Brave's managed
indicator reflects the local OS policies. Open `brave://sandbox` to check
namespace and seccomp protections, and `brave://process-internals` to check site
isolation. Brave Shields and Brave's other browser features use upstream
defaults. For protected media, use Brave's
[opt-in Widevine download](https://support.brave.app/hc/en-us/articles/360023851591-How-do-I-view-DRM-protected-content).

## Updates and rollback

Brave updates with the [OS](updates.md) and requires a restart. Rolling back
restores the older executable but keeps the newer browser profile. Return to a
patched release before resuming browsing.

## Source and redistribution

Use `rpm -q brave-origin brave-keyring` and `brave://version` to identify the
installed build. The [RPM installer](../scripts/locked-rpms.py) verifies both
packages with [Brave's signing key](https://brave.com/signing-keys/). The build
lock records the RPM hashes. The upstream check rejects downgrades.

See [Brave releases](https://github.com/brave/brave-browser/releases),
[packaging sources](https://github.com/brave/brave-release),
`/opt/brave.com/brave-origin/LICENSE` and `brave://credits`. The
[source notes for 1.101.63](brave-sources.md) include component revisions and
notices for that build. Permission to redistribute the branded browser and
modified launchers remains unconfirmed. See
[Brave’s terms](https://brave.com/terms-of-use/#brave-browser-license).

## Acceptance checks

The [ISO tests](testing.md) check policies, sandboxing, site isolation,
rendering, storage and default handlers. They save site data, close Brave, write
a different value in a fresh profile on the same local site and reopen the
original profile to verify its data survived. Both profiles belong to one
disposable user. In a logged-in session, also check

- Links, local HTML, normal and private windows, downloads and uploads.
- Password retrieval after sign-in, extensions, calls, screen-sharing approval
  and cancellation, and H.264/AAC and Widevine playback.
- Separate profiles across two accounts after restart, and persistence of
  default browser changes after updates.
- Database refresh in `brave://safe-browsing` and warnings on the official
  [Safe Browsing test pages](https://support.brave.app/hc/en-us/articles/15222663599629-Safe-Browsing-in-Brave).
  On a fresh profile, record the initial database size and check again after the
  first successful update. Reload the Database Manager before reading the update
  status and size. Check both the phishing and malware examples for the browser
  warning without proceeding past it. Record the RPM version, the time until the
  lists are ready and any difference in behavior before and after the update.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
