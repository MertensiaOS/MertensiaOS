# Quiet Bloom boot splash

The installer, installed system and development disk use the `mertensia`
Plymouth theme with the Fedora® spinner.

## Native unlock and messages

When TPM unlock fails, enter the **root recovery key** at the masked prompt.
Press Escape to switch to the console. Check the keyboard layout and Caps Lock
if the key fails. See [recovery](recovery.md).

The native `two-step` plugin uses black text for unmasked answers. Keep the
entry background light and messages clear of the prompt. The initramfs needs
Figtree and the fontconfig alias for the monospace console.

## Assets and image integration

`branding/plymouth/` contains the native theme definition and generated PNGs.
Install `python3-cairo`, `python3-gobject` and `librsvg2`, then regenerate:

```sh
python3 scripts/generate-plymouth-assets.py
# Or render elsewhere to compare without replacing the committed assets:
python3 scripts/generate-plymouth-assets.py --output /tmp/plymouth-assets
```

The payload combines the generated artwork with Fedora's licensed spinner and
prompt assets. Rebuild both images after edits. Compare decoded pixels when
renderers produce different PNG metadata.

New installations use `quiet rhgb`. Updates preserve existing kernel arguments.
Systems without `rhgb` need to opt into graphical boot.

## Native renderer captures

Build the payload first, then run as the owner of its Podman image store:

```sh
python3 scripts/build-inputs.py build payload localhost/mertensiaos:base
bash scripts/test-plymouth.sh localhost/mertensiaos:base /tmp/plymouth-preview
```

Use a new capture directory. Inspect the synthetic prompts for clipping,
readability and overlap on small, HiDPI and mixed displays. Review `result.json`
and the renderer logs for failures.

## Graphical VM acceptance

Run both serial and graphical recovery checks with separate work directories.

```sh
sudo bash scripts/test-iso.sh --build --base-image localhost/mertensiaos:base \
  --work-dir /var/tmp/mertensia-serial
sudo bash scripts/test-iso.sh --build --graphical-boot \
  --base-image localhost/mertensiaos:base \
  --work-dir /var/tmp/mertensia-graphical
```

The graphical run uses a fresh TPM to force the recovery prompt. It checks that
the entry stays visible across two frames before sending the key once through
QMP. The harness sends explicit key presses and releases, including Shift for
uppercase letters. It saves `plymouth-*.ppm` captures. Build any prebuilt
integration ISO with the same flag. The smoke workflow calls this option
`graphical_boot`.

During automatic rollback, a failed desktop can reboot while the splash is still
visible. The harness observes each boot and checks for the graphical handoff on
the healthy deployment after verifying its digest.

On hardware or a graphical VM (`--display gtk`), also check:

1. The ISO reaches the installer and an installed system reaches first setup or
   GDM without waiting for an animation. Restart and shutdown reuse the bloom
   without lingering after the system is ready to exit.
1. With fresh TPM state, an incorrect recovery key is rejected; the next prompt
   remains readable. The correct key unlocks root and continues boot. Verify
   keyboard-layout and Caps Lock indicators with the actual keyboard backend.
1. Escape switches between splash and console while a recovery prompt is open;
   keyboard entry remains usable. Repeat with graphics unavailable to exercise
   native text fallback. The serial integration run independently verifies real
   console recovery.
1. Review the splash, prompt and handoff on small, HiDPI, and mixed-resolution
   outputs. Confirm firmware progress displays the supplied percentage and
   warning, without representing background bootc downloads as offline updates.

## Troubleshooting

Press Escape to inspect console output. For one boot, remove `quiet rhgb` in the
boot menu and add `rd.plymouth=0 plymouth.enable=0` to expose console recovery.
The recovery key and existing TPM token continue to work independently of the
theme. Remove these temporary arguments on the next boot to restore the splash.

Inside a built image, `plymouth-set-default-theme` should print `mertensia` and
`fc-match -f '%{file}' Figtree` should select the bundled font. Inspect the
kernel initramfs with
`mertensia-check-plymouth-initrd /usr/lib/modules/KERNEL/initramfs.img`. Fix
image sources and rebuild both image roles when changing the theme; changing
only the root filesystem's PNGs leaves an old splash embedded in the initramfs.

______________________________________________________________________

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
