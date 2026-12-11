# MC OS art list

Every picture MC OS still needs. Put a file at its path (in this repository), push, and the
next build uses it; nothing else to change. Until then MC OS uses what's in the last column.
PNG unless noted; transparent background where it says "icon".

## Needed most (seen by everyone)

| # | What | Put it at | Size | Until then |
|---|---|---|---|---|
| 1 | Desktop wallpaper (also the lock screen, and the start/unlock screen when #2 is missing) | `root/usr/share/wallpapers/MCOS/contents/images/3840x2160.png` | 3840×2160 | your forest screenshot (1920×1022); desert and End ones are extra choices (`MCOS-Desert`, `MCOS-End`) |

## Nice to have

| # | What | Put it at | Size | Until then |
|---|---|---|---|---|
| 2 | Start/unlock screen wallpaper, if it should differ from the desktop's (where the drive password is typed) | `root/usr/share/plymouth/themes/mcos/background.png` | 3840×2160, keep the middle calm | #1, else Temporary Asset picture |
| 5 | "Sandboxing failed" wallpaper: shown only if a sandboxed program ever breaks out (see MC-OS Sandbox) | `root/usr/share/mcos/sandbox-failed.png` | 3840×2160 | plain red |
| 9 | Boot menu background (the "Start MC OS" screen) | tell me, I'll add a spot | 1920×1080 | black |

## Other projects

| What | Where | Until then |
|---|---|---|
| MC OS Media Writer: screenshots of MC OS shown before downloading | Kinggregv2/MCOS-media-writer | none shown |

Wherever base Fedora still has its own pictures (wallpapers, backgrounds), the Temporary
Asset picture (`root/usr/share/mcos/temporary-asset.png`) is shown, stretched to fit; Fedora's
logos are the MC OS logo.

## Done

- Start/unlock screen password field: KDE Breeze's, with the MC OS logo
  (`root/usr/share/plymouth/themes/mcos/box.png`)
- "Updates available" tray icon: KDE Breeze's, with the MC OS logo
  (`root/usr/share/icons/hicolor/scalable/apps/mcos-update-available.svg`)
- MC-OS Update, MC-OS Apps, Change Password, MC-OS Sandbox icons: KDE Breeze's, with the MC OS logo
  (`root/usr/share/icons/hicolor/<size>/apps/mcos-update.png`, `mcos-apps.png`, `mcos-password.png`, `mcos-sandbox.png`)
- Wide logo: installer header and other banner-shaped installer pictures (`root/usr/share/mcos/wide-logo.png`)
- Credits and licenses of the KDE artwork used above: `root/usr/share/licenses/mcos-art/`

- MC OS logo: start/unlock screen, menus, MC-OS's own apps, installer, About this System, media writer
- MC OS launcher logo, and its version for dark panels (white "Launcher" text, in Kinggregv2/mcos-launcher)
