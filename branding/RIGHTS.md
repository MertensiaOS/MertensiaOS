# Artwork and launch rights review

On 17 December 2026 the project owner confirmed that the project branding,
wallpapers and all promotional materials were AI-generated. The two launch cuts
reviewed on 15 December use locally synthesized audio. The production notes
below describe how the designs, soundtracks and videos were rendered.

This statement covers the project's creative work. Third-party inputs such as
Figtree, desktop icons and logos visible in captures retain their own terms. See
the [repository license notes](../THIRD_PARTY.md). The two local cuts still need
the visual checks below before promotional use.

## Artwork inventory

Git revisions identify the imported bytes and contributors. They do not
establish who created the designs or who can license them.

| Material                      | Evidence and downstream use                                                                                                                                                                                                                                                                                                                                                                                        |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Supplied Quiet Bloom v1.0 kit | `c86a6d2` introduced `installer/branding/`, moved in `13ba635`. Both [purple](assets/soft-bloom-purple.svg) and [tint](assets/soft-bloom-tint.svg) marks, [tokens](brand-tokens.json), font and notice match that import. The tokens date the working Soft Bloom B design to 23 September 2026. They also name `assets/lockup-purple.svg`, absent here. No review of that lockup is implied.                       |
| Supplied wallpaper designs    | `9f3839c` records the same date for a **separate** proposal ZIP. The reported masters are [Quiet Bloom light](wallpapers/quiet-bloom-light.svg), [Petal Contours dark](wallpapers/petal-contours-dark.svg) and [Violet Hour dark](wallpapers/violet-hour-dark.svg). Neither original archive was available to compare with the imports.                                                                            |
| Adaptations and renders       | The opposite light/dark SVGs are palette variants. The [wallpaper renderer](../scripts/generate-wallpapers.py) takes the six SVGs to [six PNGs](../system/backgrounds/mertensia/). The installer and first-boot styles use the kit's design. Include adaptations, screen captures and motion uses in the grant review.                                                                                             |
| Local icon designs            | `c86a6d2` includes seven custom symbolic SVGs (check, computer, disk, install, key, pending and warning). [Accounts](icons/org.mertensia.Accounts.svg) entered in `5957830` and [System](icons/org.mertensia.System.svg) in `60aa2e3`. No separate icon grant or upstream source is identified in these files. Confirm original drawing or document traced paths, templates and their terms with the contributors. |
| Local Plymouth renders        | `0ed3b46` added the theme. The [generator](../scripts/generate-plymouth-assets.py) renders the tint bloom as `watermark.png`, recolors the symbolic key for `lock.png`, and draws `entry.png` and `bullet.png` from geometry and palette values. Rendering does not resolve the inputs' rights.                                                                                                                    |

### Third-party components

**Figtree** — Copyright 2022 The Figtree Project Authors. The
[font](fonts/Figtree-Variable.ttf) name table identifies version 2.002, Erik
Kennedy, the [upstream project](https://github.com/erikdkennedy/figtree) and
[SIL OFL 1.1](fonts/OFL.txt). Both [payload](../scripts/payload-files.json) and
[installer](../scripts/installer-files.json) map the font directory, including
the notice, to `/usr/share/fonts/mertensia`. Retain both files. The
[dracut configuration](../system/config/dracut/50-mertensia-plymouth.conf)
explicitly lists only the TTF from that directory. Check for an accessible
notice before distributing a standalone initramfs or separate font bundle. The
font license is specific to the font.

**Plymouth** — The [payload script](../scripts/configure-payload.sh) copies
spinner PNGs without replacing existing files. The staged
`plymouth-theme-spinner-26.134.222-6.fc45.x86_64.rpm` lists 72 PNGs, including
entry, lock and bullet names shared with the local renders. Its header reports
`GPL-2.0-or-later` and source `plymouth-26.134.222-6.fc45.src.rpm`. The matching
base Plymouth RPM lists `/usr/share/licenses/plymouth/COPYING`. Preserve that
notice and track corresponding source with the release. This is package
metadata, not an individual copyright determination for each PNG. Recheck when
the lock changes.

## Launch cuts

The files below are local, outside the tracked source tree. Identify a cut by
SHA-256 before applying these findings. Both are 20 seconds, 1920 × 1080, with
one stereo 48 kHz AAC track. Review used local stream inspection, one frame per
second, a detail check at 00:06 and production files. No exhaustive frame
review, listening test or music recognition search was performed.

### MertensiaOS-launch.mp4 (30 fps)

`60f85b862282440a74f5ac53c73fc2a1b79ea887efbb7a4a6cf0498cad93e325`

- At approximately 00:01–00:04, “A Fedora desktop” sits directly below the
  product name. It can read as an official Fedora® edition. Retire this wording
  from promotion. A neutral description is “An independent Linux distribution
  with a choice of GNOME or KDE Plasma.” For technical lineage use the
  [project introduction and non-endorsement statement](../README.md).
- The local `/tmp/bloomfilm/film.py` draws the bloom and mock desktops with
  Cairo, requests Figtree and loads project wallpapers. Its titles and timing
  correspond to this cut. No production manifest links that script conclusively
  to the export.
- `music.py` in that directory synthesizes notes and noise into `song.wav`. The
  first 20 seconds of decoded mono 12 kHz samples give a normalized dot product
  of 0.99991 between the WAV and MP4 audio. Strong evidence of a common
  recording, without proof of authorship.

### dist/MertensiaOS-Launch-Quiet-Bloom.mp4 (60 fps)

`c3cd64dfc13ac68fab71add39831d70b41f95aabbf0bf5a008463224e0b1d640`

- This matches `.build/bloom-premiere/meet.mp4` byte for byte. In that work
  directory, `intro.py`, `cut.py`, `stage.py` and `sculpture.cpp` document the
  rendered bloom, Figtree titles, Quiet Bloom and Violet Hour backgrounds and
  composited desktops. `capture.py` uses fixture accounts and simulated update
  states. These are illustrations, not production test evidence.
- **00:06, lower left of the right-hand desktop** — `assets/panel.png` visibly
  includes the Fedora logo and Brave lion, alongside application icons. The
  [updated image recipe](../THIRD_PARTY.md#image-redistribution) replaces the
  Fedora logo package. Rebuilding the OS cannot correct the video. Before reuse,
  obtain a representative replacement capture or document authorization for this
  use and verify accuracy. Review the
  [Fedora guidelines](https://gitlab.com/fedora/legal/fedora-legal-docs/-/raw/main/modules/ROOT/pages/trademarks.adoc)
  and [Brave assets and terms](https://brave.com/brave-branding-assets/). Record
  the origin, version and icon licenses of the Plasma panel and
  `assets/dolphin.png` crops. Their appearance alone cannot establish the exact
  theme package or license.
- **Proposed partial credit** — Adwaita symbolic icons by the
  [GNOME Project](https://www.gnome.org/), rendered in white and scaled.
  `stage.py` directly loads `network-wireless-signal-excellent`,
  `audio-volume-high` and `battery-level-100` from the host Adwaita symbolic
  status directory. The capture also requests Adwaita. The review host's
  `adwaita-icon-theme` 48.1-1 notice in
  `/usr/share/doc/adwaita-icon-theme/copyright` describes LGPL v3 or CC BY-SA
  3.0 alternatives and separately lists exceptions including CC BY-SA 4.0.
  Preserve the actual render host's notices, map each icon to the applicable
  terms and document the chosen license, modification credit and any share-alike
  or source obligations before publication. A credit alone does not settle those
  questions.
- `score.py` synthesizes `quiet-bloom.wav` with oscillators and seeded noise.
  `master.sh` specifies filtering and encoding to `stereo.m4a`. `new-finish.sh`
  and `finish-intro.sh` show the audio stream copy chain. Both the M4A and final
  MP4 yield AAC payload SHA-256
  `a3dc03f397c970d483d661aecfe4be89b33036f3f940b19ab26ddb828311e9f5` with
  `ffmpeg -v error -i FILE -map 0:a -c copy -f hash -`. This verifies the
  encoded track match only.

Both cuts label the desktop choices descriptively and end with a GitHub
repository address. Keep project names separate from the product mark and avoid
partner or certification language. Consult the
[GNOME Foundation](https://foundation.gnome.org/legal-and-trademarks/) and
[KDE e.V.](https://ev.kde.org/activities/) for mark use. Check “Signed updates”
and per-user encryption claims against the actual release and account types
before launch. Neither development ISOs nor fixture screenshots substantiate
universal claims.

## Name search

On 15 December 2026, a preliminary **web-index search of public pages** found no
exact software match for `MertensiaOS` or `Mertensia OS` on the USPTO, WIPO,
EUIPO, IPONZ, Canadian ISED, Australian Trade Mark Search or UK IPO domains
searched. Searches also covered `Mertensia` with software or trademark terms,
and selected variants `Mertenzia`, `Mertensya`, `Martensia` and `Mersia` on
subsets of those domains. The
[US board exhibit](https://ttabvue.uspto.gov/ttabvue/ttabvue-91153755-OPP-35.pdf#page=117)
mentions Mertensia in a plant index. It does not identify a software mark.

Two more distant leads from widening the search to MANTIS illustrate why the
goods and actual uses matter.

- The
  [University of Colorado report](https://home.cs.colorado.edu/~rhan/Papers/MANTIS_tech_report_CU_CS_950_03.pdf)
  documents **MANTIS OS** for sensor networks. This is an operating-system name
  in a different segment, with no trademark status inferred.
- [Canadian record 1600436](https://ised-isde.canada.ca/cipo/trademark-search/pdf/1600436?lang=eng#page=1)
  lists **MANTIS & Design**, TMA913856, Mantis Deposition Ltd., registered for
  deposition equipment and associated control software. This is a distinct
  design record, unrelated on the available evidence to that OS.

**No clearance conclusion.** These are indexed results, not live register
queries or exhaustive searches of pending, unregistered, translated or
figurative marks. Indexes may omit or lag records. The intended owner, markets,
launch channels and first-use dates are unknown. No comparison of flower
designs, local trade names, domains or app stores was completed. Once markets
are known, repeat word, sound-alike and image searches in
[WIPO](https://www.wipo.int/en/web/global-brand-database) and the relevant
national or regional registers, for example
[USPTO](https://www.uspto.gov/trademarks/search) or
[IPONZ](https://www.iponz.govt.nz/get-ip/trade-marks/search/). Include
downloadable OS software, distribution and related update/support services. Save
dated results, owners, territories, status and goods for review.

## Evidence to collect before release

- **Generated artwork** — Keep the original exports, generation service and
  applicable terms where available, along with any external reference material
  and later edits. Record third-party credits separately.
- **Video and sound** — Preserve the scripts, score files, mixes, source stills,
  export settings and hashes outside temporary build storage. Neither score
  script imports recorded samples.
- **Release owner** — Record evidence references and approval against each final
  file hash, including the final caption, thumbnail and credits. Keep private
  contracts out of the repository. Decisions about outreach, legal review and
  registration remain with the owner.

Fedora is a registered trademark of Red Hat, Inc., or its subsidiaries in the
United States and other countries.
