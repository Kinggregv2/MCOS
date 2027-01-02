# Dolphin: Delete erases for good

`mcos-secure-delete.patch` makes Dolphin's **Delete** (Shift+Delete, and Delete in the
right-click menu, which MC-OS shows by default) hand local files to
`/usr/bin/mcos-secure-delete` (in mcos-core). That asks once, overwrites what the drive
keeps in place, deletes, and has SSDs/USB sticks erase the freed space (TRIM).

**Move to Trash** (the Delete key) is unchanged. Emptying the Trash, and moving something to
another drive, overwrite the files too: Dolphin starts itself with `libmcos-erase.so`
(`packages/mcos-erase/`), which does that for everything KIO deletes. Files on network shares
use KIO's normal delete. Without
`mcos-secure-delete` installed, Dolphin behaves as before.

`.github/build-iso.sh` rebuilds Fedora's newest Dolphin with the patch for every ISO.
The workflow also attaches the `dolphin` and `dolphin-libs` RPMs to the `core-*`
release, where MC-OS Update picks them up (`root/usr/share/mcos/github-apps.json`);
MC-OS Update leaves Dolphin out of Fedora's updates so the patched one stays.
The patch applies to Dolphin 26.08 through master (Dec 2026).
