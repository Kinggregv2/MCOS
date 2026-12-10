# MC-OS

A user-friendly KDE desktop based on Fedora Kinoite (Fedora Atomic), built with
[BlueBuild](https://blue-build.org). Every image is rebuilt daily on top of Fedora's
latest, so MC-OS gets Fedora's updates automatically.

## Images

| Image | For |
|---|---|
| `mc-os` | AMD / Intel graphics (everyone installs this one) |
| `mc-os-nvidia` | NVIDIA GTX 16xx / RTX 20xx and newer |
| `mc-os-nvidia-legacy` | NVIDIA GTX 750 – 1080 (driver 580) |

There is one installer. On first boot, `mc-os-gpu-check` looks for an NVIDIA GPU
and, if it finds one, switches the machine to the right NVIDIA image in the
background, then asks the user to restart.

## Layout

- `recipes/common.yml`: apps, Flatpaks and settings shared by all images
- `recipes/mc-os*.yml`: the three images
- `files/system/`: copied into the image's `/` (branding, wallpapers, scripts)

## Licence

GPL-3.0-or-later. See `LICENSE`.
