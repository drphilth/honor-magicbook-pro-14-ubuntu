# Changelog

User-facing history of the `honor-fmbp` packages (installed via
`ppa:drphilth/honor-fmbp` / `apt install honor-magicbook-pro-14`). The
authoritative, per-package detail lives in
[`honor-fmbp/debian/changelog`](honor-fmbp/debian/changelog); this file is the
readable summary.

The format is based on [Keep a Changelog](https://keepachangelog.com/).

## [Unreleased]

### Fixed
- **Touchpad no longer makes the screen jump between dark and full brightness.**
  The touchpad sends phantom brightness-key presses that never release; a new
  hwdb rule drops them in the kernel. The same rule stops the microphone
  toggling on and off by itself after resume (the real F7 mic-mute key is
  unaffected).
- No more "Unknown key pressed" log spam for Fn+F1–F11 (scancode `f8`).
- The keyboard quirk now applies only to the FMB-P instead of every HONOR
  laptop.
- **Fn+Space keyboard-backlight changes now show up in GNOME** (OSD and Quick
  Settings slider follow), and a race between the backlight `mode` setting and
  brightness changes is fixed.

- **The battery charge limit is applied even if the WMI driver loads late** in
  boot (previously it could be skipped for that boot).
- The touchscreen udev rules no longer log errors on every boot.
- Installing no longer risks corrupting a custom `/etc/dconf/profile/user`
  that lacks a trailing newline.
- Fan RPM readings no longer spike by 256 RPM now and then (the two bytes of
  a reading could come from different EC updates).

### Changed
- `sensors` labels the two fans.
- The metapackage no longer pulls in `acpi-call-dkms`, which nothing uses any
  more and which can fail to build on new kernels. If it was only installed for
  this package, `sudo apt autoremove` removes it.

### Documentation
- Battery charge-limit presets work on BIOS 1.13 too, not only 1.16+.
- BIOS 1.17/1.18 notes: they fix the NVMe/touchpad DSDT bug in firmware (confirmed
  on 1.18 hardware), but the touchscreen still needs this package's DSDT. On these
  BIOS versions the stock Ubuntu ISO installs fine; the remastered ISO is optional.
- `dsdt/build.sh` handles BIOS 1.17 tables and future OEM revision bumps, reads
  the live table from `/sys` by default (`--table`/`--dsl`/`--out` for saved
  inputs), accepts a Chinese-SKU table as input, and has `--help`.

## [1.0.5] — 2026-07-11

### Fixed
- **Fan RPM sensors and the GNOME keyboard-backlight control now work on a clean
  boot.** The `honor-fmbp-hwmon` and `honor-fmbp-kbdlight` kernel modules have no
  device modalias, so nothing was loading them automatically — on a fresh install
  the fan sensors and backlight control were silently absent until a manual
  `modprobe`. Each DKMS package now ships a `modules-load.d` drop-in so the driver
  loads at every boot.

### Documentation
- Battery Health Charging extension setup now documents the **enable** step (a
  reinstall or home restore can leave it installed but disabled).

## [1.0.4] — 2026-07-07

### Fixed
- **`honor-fmbp-dsdt` now supports both dracut and initramfs-tools** and no longer
  forces a generator swap. Ubuntu 26.04 defaults to dracut; the old
  `Depends: initramfs-tools` pulled initramfs-tools over the network and removed
  dracut on a fresh install, breaking the offline pre-first-boot DSDT bake. The
  boot-critical DSDT override is now applied by whichever generator is present.

## [1.0.3] — 2026-07-04

### Added
- **`honor-fmbp-archive-keyring`** — adds the PPA (deb822 `.sources` + signing key)
  purely by dropping files, so it can be applied from the installer chroot with no
  network. The metapackage depends on it.

### Changed
- Clarified that Intel SOF audio firmware comes from the Ubuntu archive
  (`firmware-sof-signed`), not from this package.

## [1.0.2] — 2026-07-03

### Added
- **Dual-SKU DSDT support.** Ships the corrected DSDT for both the global and
  Chinese FMB-P BIOS variants and auto-selects the right one at install by matching
  the live firmware's GNVS signature. Override with `/etc/honor-fmbp/dsdt-force`.
  (The Chinese AML is derived from the same fixes but is **untested on real Chinese
  hardware** — see `README.Debian`.)
- **Battery charge-limit preset** restored at boot via
  `honor-battery-thresholds.service`, configurable in `/etc/default/honor-fmbp-battery`
  (default 70–90%).
- Pre-seeded correct presets for the maniacx "Battery Health Charging" GNOME
  extension so its Quick Settings panel matches what the firmware enforces.
- Metapackage `Recommends: gnome-shell-extension-manager`.

## [1.0.1] — 2026-07-03

### Fixed
- Restored per-package payload wiring accidentally dropped in 1.0.0, which had
  produced empty (docs-only) packages whose reinstall removed the DSDT override and
  DKMS sources — leaving an unbootable system with no NVMe. The build now fails
  unless every payload file is present, so an empty package can never ship silently.

## [1.0.0] — 2026-07-02

### Added
- Initial packaging: `honor-fmbp-hwmon` + `honor-fmbp-kbdlight` DKMS modules, the
  corrected DSDT as an initramfs early ACPI override, udev/hwdb input quirks, and the
  `honor-magicbook-pro-14` metapackage.

[Unreleased]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
[1.0.5]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
[1.0.4]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
[1.0.3]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
[1.0.2]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
[1.0.1]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
[1.0.0]: https://github.com/drphilth/honor-magicbook-pro-14-ubuntu/commits/main
