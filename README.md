# MC-OS

MC-OS is Fedora KDE Plasma Desktop with a few extras, for people who just want
to play Minecraft. This repository is a fork of Fedora's own image build files
(`kiwi-descriptions`, branch `f45`); MC-OS changes are kept small so Fedora's
updates can be merged in easily.

MC-OS changes:

- `teams/mcos.xml`: extra packages (apps go here)
- `root/`: files added to the system (NVIDIA first-boot setup)
- `config.sh`: enables the NVIDIA first-boot setup
- `.github/workflows/build-iso.yml`: builds the installer ISO on GitHub
- `root/usr/bin/mcos-update`: the MC-OS Update tray icon, which updates apps,
  drivers, the kernel and Flatpaks in one click
- `root/usr/libexec/mcos-minecraft-updater`: the Minecraft updater, run at every login
  by a user service. It's part of the MCOS launcher: it checks every instance's mods on
  Modrinth (and whether they're all out for a newer Minecraft), tests the updates in a
  hidden offline game through Prism Launcher, and keeps them only if the game doesn't crash
- `root/usr/libexec/mcos-minecraft-run`: the "MC OS (Minecraft)" session's start menu
  (Play, Run Minecraft server, Desktop, Shut down). Run Minecraft server opens MC OS Server
- MC OS Server (`mcos-server`, also in the app menu) is its own app now:
  [MCOperatingSystem/MCOS-server](https://github.com/MCOperatingSystem/MCOS-server). The ISO
  preinstalls the .rpm of its newest release and MC-OS Update keeps it up to date. It gets
  playit.gg by itself (no longer preinstalled)
- Faster downloads for every app (`root/usr/lib/sysctl.d/60-mcos-network.conf`): bigger TCP
  windows (Fedora's cap one download at ~600 Mbit/s to a server 40 ms away), BBR, no slow
  restart after pauses, MTU probing. Also 10 parallel dnf downloads
  (`root/usr/share/dnf5/libdnf.conf.d/`) and Wi-Fi power saving off
  (`root/usr/lib/NetworkManager/conf.d/`). In mcos-core, so MC-OS Update brings it to every MC-OS
- Delete for good (`root/usr/bin/mcos-secure-delete`, `packages/dolphin/`): in Dolphin,
  Shift+Delete and right-click > Delete erase files so they can't be recovered (contents
  overwritten where the drive keeps them in place, then TRIM so SSDs erase the freed
  space). The Delete key still moves to the Trash. Emptying the Trash and moving something to
  another drive overwrite the files as well (`packages/mcos-erase/`, for everything Dolphin and the
  desktop delete; Setup turns copy-on-write off in the home folder so that reaches the old data).
  Dolphin is rebuilt with a small patch for this; MC-OS Update installs it from the
  `core-*` release instead of Fedora's
- Double-clicking a .zip extracts it next to the zip (`root/usr/bin/mcos-extract`, uses Ark).
  Loose files get their own folder and nothing is overwritten; a zip on a read-only drive goes to
  Downloads. To look inside without extracting: right-click > Open With > Ark
- MC OS Setup (`root/usr/bin/mcos-install`, `root/usr/libexec/mcos-install-backend`): the
  USB stick starts straight into one full-screen setup, no desktop and no boot menu:
  Welcome (English, international keyboard, time zone from the internet; "Change" to pick) > one
  password >
  "everything will be erased" warning > install > Restart. The whole drive is erased and
  encrypted; the password unlocks it at start-up, then the desktop opens by itself (one
  built-in account, no name to pick; root has the same password). Runs in the `cage` kiosk
  compositor (`mcos-installer.service`). The workflow's install test installs into a QEMU
  machine with it (`.github/install-test.sh`) and starts the result
- Few apps: MC-Browser (the default), Firefox, VLC and KDE's basic ones. Everything else is in the MCOS Store
- Programming languages installed with rustup, nvm, uv, pipx, Bun, Deno, SDKMAN and the like are
  updated by MC-OS Update too (`root/usr/libexec/mcos-update-languages`), each within its version line
- Alt+F4 kills the program in front at once (`root/usr/share/kwin/scripts/mcos-kill`,
  `root/usr/libexec/mcos-kill-program`); the desktop's own windows are only closed
- `version.json`: the Fedora version the newest MC-OS is based on. Raise it
  (for example to `46`) once MC-OS has been tested on the new Fedora; every
  MC-OS computer is then offered the upgrade through MC-OS Update.

The ISO is built with the `KDE-Desktop-Live` profile. Download it with
MCOS Media Writer, or from the repository's [iso release](https://github.com/Kinggregv2/MCOS/releases/tag/iso).

MC-OS is not affiliated with or endorsed by the Fedora Project.

---


# Fedora KIWI image descriptions

This project is used to manage the Fedora KIWI image descriptions used in composing Fedora release images.

The `rawhide` branch is used for Fedora Rawhide images and each release branch is used by that release.

All changes should be made via the PR workflow.

## Image variants

Please look at [`VARIANTS`](VARIANTS.md) for details on the available
configurations that can be built.

## Image build quickstart

This is generally tested and expected to run on the latest stable release of Fedora Linux.
Other distributions may work, but there are no guarantees.

Set up your development environment and run the image build (substitute `<image_type>` and `<image_profile>` for the appropriate settings):

```bash
# Install kiwi
[]$ sudo dnf --assumeyes install kiwi kiwi-systemdeps distribution-gpg-keys
# Run the image build
[]$ sudo ./kiwi-build --kiwi-file=Fedora.kiwi --image-type=<image_type> --image-profile=<image_profile> --output-dir ./outdir
```

## CI information

This project is tested using the [Software Factory Zuul CI instance](https://fedora.softwarefactory-project.io/zuul/project/pagure.io/fedora-kiwi-descriptions)
using the [Test Management Tool](https://tmt.readthedocs.io/).

The Zuul configuration is generated from the Jinja2 template `.zuul.yaml.j2`.
When adding or removing a tmt plan, please run the following command to regenerate the Zuul configuration:

```bash
[]$ make generate-zuul-config
```

## Affiliation

We are not affiliated with mojang or microsoft, this is simply a OS made for minecraft players, not one made by the minecraft development team

## Licensing

This is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, under version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program. If not, see <http://www.gnu.org/licenses/>.
