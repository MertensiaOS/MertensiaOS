# Shared desktop and installer branding

See the [artwork and launch rights review](RIGHTS.md) for sources, credits,
unresolved permissions and the [preliminary name search](RIGHTS.md#name-search).
Both reviewed launch videos have open branding issues.

GDM shows no distribution logo. The payload installs a GSettings schema override
with an empty `org.gnome.login-screen.logo`, compiled with the other GNOME
defaults during the image build. The live installer inherits this setting.

## Desktop wallpapers

Settings → Appearance includes Quiet Bloom, Petal Contours and Violet Hour,
each with a matching light/dark pair of 3840 × 2160 PNGs. Quiet Bloom is the
desktop default for both themes. These are ordinary GSettings defaults, so an
existing user's chosen background takes precedence. The live installer inherits
the same artwork and defaults from the system image.

The project records the light Quiet Bloom, dark Petal Contours and dark Violet
Hour SVGs as supplied in `MertensiaOS-wallpaper-proposals-4K.zip` (23 September
2026). `wallpapers/` keeps those three masters alongside their
complementary theme variants. The variants change the artwork palette while
retaining the original geometry; the contour flower remains decorative artwork.

Regenerate the checked-in PNGs with `python3 scripts/generate-wallpapers.py`
(requires `python3-cairo`, `python3-gobject`, and `librsvg2`). Image builds use the
PNGs directly and need no artwork rendering dependencies. The payload manifest
installs them in `/usr/share/backgrounds/mertensia`, registers the pairs through
`/usr/share/gnome-background-properties/mertensia-wallpapers.xml`, and installs
the background schema override with the other GNOME defaults. The paired XML
follows [GNOME's background guidance](https://developer.gnome.org/hig/reference/backgrounds.html).

## Shared artwork

The [Quiet Bloom Plymouth theme](../docs/plymouth.md) reuses the same bloom and
palette for system boot and the installer ISO. Regenerate the four local PNGs
with `python3 scripts/generate-plymouth-assets.py` (requires `python3-cairo`,
`python3-gobject`, and `librsvg2`). The SVG masters remain unchanged.
`bash scripts/test-plymouth.sh localhost/mertensiaos:base /tmp/plymouth-preview`
captures the real native theme and synthetic prompts in an isolated container,
including small, HiDPI and mixed-resolution displays. The output directory must
be new. The Plymouth guide distinguishes these previews from real VM boot tests.

The original import records the two Soft Bloom SVGs, variable Figtree font,
font license and `brand-tokens.json` as supplied with the Quiet Bloom v1.0
identity kit (23 September 2026). Soft Bloom B is the working master.

`installer.css` adapts the visual reference to GTK rather than using the kit's web
CSS. The installer reads light/dark semantic colors from `brand-tokens.json`, follows
the desktop theme, and retains native colors in high-contrast mode. Muted text and
border colors are additional UI roles. Status icons and explicit text carry meaning;
native destructive-action styling is retained for disk erasure.

The live-image Containerfile installs the font into the system font directory and
shares the artwork, tokens, and stylesheets with the desktop under
`/usr/share/mertensia/branding`.
Running the Python frontend directly uses this source directory's branding; the
font falls back to the system sans-serif unless Figtree is installed or configured
in fontconfig. [Figtree](https://github.com/erikdkennedy/figtree) is copyright
2022 The Figtree Project Authors. Keep the [SIL Open Font License 1.1](fonts/OFL.txt)
and copyright notice with the font.

The custom 24px symbolic icons use filled paths with approximately 2px outlines.
Keep strokes expanded to paths: GTK's symbolic recoloring can discard SVG stroke
attributes and fill their interiors instead. Check icons in GTK, not just an SVG
viewer, after editing them.

Mertensia System uses `icons/org.mertensia.System.svg`, a purple settings tile.
The compatible Accounts entry uses `icons/org.mertensia.Accounts.svg`,
installed in the hicolor scalable app directory. Its purple tile and two user
silhouettes stay sharp at desktop and HiDPI sizes without a bitmap dependency.

## Visual preview

Run `gtk4-broadwayd --address=127.0.0.1 --port=8087 :7`, open
`http://127.0.0.1:8087`, then run from the repository root:

```sh
GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 GSETTINGS_BACKEND=memory \
  /usr/bin/python3 scripts/previews/installer.py
```

The preview supplies sample disks and a sample recovery key and blocks subprocess
execution, installation, reboot, and key-file writes. Use `--page recovery` to
start on a particular screen, `--theme dark`, or `--width 800 --height 600` to
check a smaller display. `--capture /tmp/installer-preview` renders all eight
pages, including the bottom of any scrollable page, and exits. Keep the browser
viewport larger than the requested window when checking exact dimensions.

First-boot setup and the additional-account window reuse these tokens, icons and
fonts, with native Adwaita entry rows styled by `firstboot.css`. The system image
ships the assets under `/usr/share/mertensia/branding`.

Use `scripts/previews/firstboot.py` with the same Broadway environment for a safe
account-setup preview. It replaces account creation with a sample completion
response and blocks subprocess execution. `--add-user` previews the account
window; `--theme dark --width 800 --height 600 --capture /tmp/firstboot-preview`
captures the device, account, error, working and completion states with scrolling.

The regional selectors show language/country names from `iso-codes`, native language
names from its translations, and keyboard descriptions from `xkeyboard-config` and
systemd's console-keymap mapping. Time zones use the installed zoneinfo country
tables. These packages are included in the system image; an unknown name falls back
to its identifier without hiding a supported option. The account helper always
receives the original system identifier.

The pickers support accent-insensitive search by name or identifier, keep the current
selection first, and show a checkmark. Down moves from search to the results; Enter
selects a single match or focuses the first of several matches. Escape clears search,
then closes without changing the selection. The local-time preview includes the
current UTC offset and refreshes every 30 seconds, using zoneinfo for daylight saving.
Keyboard and language changes take effect after setup.

To check the actual installed lists and exercise search, empty results, selection,
cancel, navigation persistence and retry behavior through GDK Broadway:

```sh
GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 GSETTINGS_BACKEND=memory \
  /usr/bin/python3 scripts/previews/firstboot.py --system-options --check-selectors \
  --capture /tmp/firstboot-regions
```

`--system-options` runs only the read-only listing commands before the preview blocks
subprocesses. Omit it for portable sample data. Captures also include all three
pickers and the no-results state. Repeat with `--theme dark --width 800 --height 600`
to check the smaller layout. The preview never creates an account or applies settings.

The full Accounts manager has its own fixture-backed preview. It renders the
real GTK widgets inside the shared Mertensia System window and exercises password
rejection/retry/change, creation,
typed deletion confirmation and non-administrator access without connecting
to host account services. With the Broadway display connected, run:

```sh
GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 GSK_RENDERER=broadway GTK_A11Y=none \
  /usr/bin/python3 scripts/previews/accounts.py --capture /tmp/accounts-preview
```

Repeat with `--theme dark` to check dark mode. Run without `--capture` to explore
the simulated manager interactively. These users exist only in process memory.

The shared window and OS Updates view also have a fixture-backed preview:

```sh
GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 GSK_RENDERER=broadway GTK_A11Y=none \
  /usr/bin/python3 scripts/previews/system.py --capture /tmp/system-preview
```

It blocks host commands and supplies simulated update status, authentication and
restart callbacks. Captures exercise download/staging, Accounts navigation and
creation dialog, recovery acknowledgement, timer changes, cancelled authorization,
network deferral, failure, interrupted downloads, stale status and unsupported
systems. Use `--theme dark --width 640 --height 600` to check a smaller display.
The preview does not establish that a real signed image downloads or boots.
