# MC OS art list

Every picture MC OS still needs. Put a file at its path (in this repository), push, and the
next build uses it; nothing else to change. Until then MC OS uses what's in the last column.
PNG unless noted; transparent background where it says "icon".

## Needed most (seen by everyone)

| # | What | Put it at | Size | Until then |
|---|---|---|---|---|
| 1 | Desktop wallpaper (also the lock screen, and the start/unlock screen when #2 is missing) | `root/usr/share/wallpapers/MCOS/contents/images/3840x2160.png` | 3840×2160 | Temporary Asset picture |
| 2 | Start/unlock screen wallpaper, if it should differ from the desktop's (where the drive password is typed) | `root/usr/share/plymouth/themes/mcos/background.png` | 3840×2160, keep the middle calm | #1, else Temporary Asset picture |
| 3 | "Updates available" tray icon (icon) | `root/usr/share/icons/hicolor/256x256/apps/mcos-update-available.png` | 256×256 | KDE's standard update icon |

## Nice to have

| # | What | Put it at | Size | Until then |
|---|---|---|---|---|
| 4 | Password field on the start/unlock screen (the dots are drawn dark on it) | `root/usr/share/plymouth/themes/mcos/box.png` | about 360×44 | plain white rounded field |
| 5 | "Sandboxing failed" wallpaper: shown only if a sandboxed program ever breaks out (see MC-OS Sandbox) | `root/usr/share/mcos/sandbox-failed.png` | 3840×2160 | plain red |
| 6 | MC-OS Update icon (icon) | `root/usr/share/icons/hicolor/256x256/apps/mcos-update.png` | 256×256 | MC OS logo |
| 7 | Own icons for MC-OS Apps, Change Password and MC-OS Sandbox (icon), instead of the MC OS logo | tell me, I'll add a spot | 256×256 | MC OS logo |
| 8 | Wide logo (logo with text side by side), for places shaped like a banner (installer header) | tell me, I'll add a spot | about 600×200 | MC OS logo stretched to fit |
| 9 | Boot menu background (the "Start MC OS" screen) | tell me, I'll add a spot | 1920×1080 | black |

## Other projects

| What | Where | Until then |
|---|---|---|
| MC OS Media Writer: screenshots of MC OS shown before downloading | Kinggregv2/MCOS-media-writer | none shown |
| MC OS launcher: a version of its logo that shows on dark panels (the black "Launcher" text disappears there) | Kinggregv2/MCOS-launcher | current logo |

Wherever base Fedora still has its own pictures (wallpapers, backgrounds), the Temporary
Asset picture (`root/usr/share/mcos/temporary-asset.png`) is shown, stretched to fit; Fedora's
logos are the MC OS logo.

## Done

- MC OS logo: start/unlock screen, menus, MC-OS's own apps, installer, About this System, media writer
- MC OS launcher logo
