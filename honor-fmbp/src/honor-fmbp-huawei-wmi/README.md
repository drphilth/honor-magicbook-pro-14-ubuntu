# huawei-wmi with HONOR FMB-P hotkeys (DKMS)

One source per supported kernel series; the `Makefile` picks the one matching the kernel
it builds for, and `dkms.conf` (`BUILD_EXCLUSIVE_KERNEL`) skips every other series.

| File | Kernel | Contents |
|---|---|---|
| `huawei-wmi-7.0.c` | 7.0 (Ubuntu 26.04) | mainline v7.0 + [`fmbp-keymap.patch`](fmbp-keymap.patch) |
| `huawei-wmi-7.3.c` | 7.3 (Ubuntu 26.10) | mainline v7.3 + [`platform-profile-v5/`](platform-profile-v5) + `fmbp-keymap.patch` |

The keymap additions come from colorcube's Fedora collection
([fixes/huawei-wmi-dkms](https://github.com/colorcube/Linux-on-Honor-Magicbook-14-Pro/tree/main/fixes/huawei-wmi-dkms)),
based on egormanga's assignments (aymanbagabas/Huawei-WMI#93) and tsukasagenesis' port.

| WMI code | Effect |
|---|---|
| `0x283` / `0x2a3` | F3: `KEY_TOUCHPAD_ON` / `KEY_TOUCHPAD_OFF` |
| `0x288` | F8: `KEY_CAMERA_ACCESS_TOGGLE` |
| `0x2a0` / `0x2a1` / `0x2a6` | Fn+P (balanced / performance / rejected): `KEY_PROG1` on 7.0; on 7.3 a `platform_profile` update instead (below) |
| `0x2a7` | Fn+R: `KEY_REFRESH_RATE_TOGGLE` |
| `0x2e0` / `0x2e1` | camera module enable / disable |
| `0x2b1`–`0x2b4`, `0x2e5`–`0x2e8` | EC notifications (keyboard backlight, auto-backlight), ignored instead of logged as "Unknown key pressed" |

## Performance mode (`platform_profile`, 7.3 only)

`platform-profile-v5/` is Fuwei Xie's series
"[PATCH v5 0/3] platform/x86: huawei-wmi: native firmware power profiles"
([lore](https://lore.kernel.org/all/C155DF63B372E25F+20261201144116.357623-1-12313607@mail.sustech.edu.cn/),
[patchwork](https://patchwork.kernel.org/project/platform-driver-x86/list/?series=1228244)),
unmodified. It is **under review, not merged**. It exposes the firmware's Smart Mode and
High Performance (`\GTUB` / `\STUB`) as the `balanced` and `performance` platform profiles,
so the desktop power mode (power-profiles-daemon) switches the EC directly, Fn+P and the
EC falling back to Smart Mode (unplugging AC, refusal below 20 %) are reported back, and
none of it needs debugfs, so it works with Secure Boot. Power Saver maps to `balanced`.
The driver detects `\GTUB` / `\STUB` itself; without them no profile is registered.

v5 doesn't apply to v7.0 (it builds on fn-lock changes from 7.1–7.3), so the 7.0 build
keeps the plain keymap. RFC v2 of the series was tested on an FMB-P (225H, BIOS 1.16) by
yhshzh; v5 is a reworked version that has not been tested on an FMB-P yet.

```sh
cat /sys/firmware/acpi/platform_profile_choices   # balanced performance
powerprofilesctl set performance                  # or the GNOME power mode menu
```

## Regenerate

For a new kernel series X.Y, add `huawei-wmi-X.Y.c` and extend `BUILD_EXCLUSIVE_KERNEL`:

```sh
mkdir -p t/drivers/platform/x86
curl -o t/drivers/platform/x86/huawei-wmi.c \
  https://raw.githubusercontent.com/torvalds/linux/vX.Y/drivers/platform/x86/huawei-wmi.c
# 7.3 and later, while the series is not in mainline (its Kconfig hunk is skipped):
git -C t apply --include=drivers/platform/x86/huawei-wmi.c "$PWD"/platform-profile-v5/*.patch
mv t/drivers/platform/x86/huawei-wmi.c huawei-wmi-X.Y.c
patch huawei-wmi-X.Y.c < fmbp-keymap.patch
```

The Kconfig hunk only adds `select ACPI_PLATFORM_PROFILE`; Ubuntu kernels already have it built
in (`CONFIG_ACPI_PLATFORM_PROFILE=y`).

Once the series is in mainline, drop `platform-profile-v5/` and regenerate from that release.
