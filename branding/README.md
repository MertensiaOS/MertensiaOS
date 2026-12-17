# Shared desktop and installer branding

The project branding and wallpapers were AI-generated. Figtree is distributed
under the [SIL Open Font License](fonts/OFL.txt). For upstream assets see
[third-party notices](../THIRD_PARTY.md).

## Desktop wallpapers

Quiet Bloom is the default. Edit the light and dark SVGs in `wallpapers/`.
Install `python3-cairo`, `python3-gobject` and `librsvg2`, then run
`python3 scripts/generate-wallpapers.py`. The build installs the generated PNGs.

## Shared artwork

Edit colors in `brand-tokens.json` and styles in `installer.css` and
`firstboot.css`. Check light, dark and native high-contrast modes. Keep symbolic
icons under `icons/hicolor/scalable/actions/` and expand strokes to paths so GTK
can recolor them. See the [Plymouth guide](../docs/plymouth.md) for boot artwork
and recovery prompts.

[Figtree](https://github.com/erikdkennedy/figtree) is copyright 2022 The Figtree
Project Authors. Keep the [SIL Open Font License 1.1](fonts/OFL.txt) and
copyright notice with the font.

## Visual preview

From the repository root, run
`gtk4-broadwayd --address=127.0.0.1 --port=8087 :7` and open
`http://127.0.0.1:8087`. In a second terminal, run any of these previews with
sample data.

```sh
export GDK_BACKEND=broadway BROADWAY_DISPLAY=:7 GSETTINGS_BACKEND=memory
export GSK_RENDERER=broadway GTK_A11Y=none
python3 scripts/previews/installer.py --page recovery
python3 scripts/previews/firstboot.py --check-selectors
python3 scripts/previews/accounts.py
python3 scripts/previews/system.py
```

Add `--theme dark` to switch themes or `--capture /tmp/preview` to save PNGs and
exit. Installer, first boot and System accept `--width` and `--height`. Keep the
browser viewport larger than the requested window.

First boot accepts `--system-options` to read installed regional settings before
blocking subprocesses. Use `--add-user` for the System account dialog. Previews
use simulated accounts, disks and updates. See [VM tests](../docs/testing.md)
for installation and login checks.
