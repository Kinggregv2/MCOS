# plasma-setup (MC-OS patch)

KDE's first-start setup, rebuilt with `mcos-encryption.patch`. When the drive
is encrypted (the installer does this by default):

- the account password must be the encryption password chosen in the
  installer; the account page checks it against the drive as it is typed, and
  the "Confirm password" field is hidden (the check catches typos)
- the user is logged in automatically after the drive is unlocked at start-up,
  so the unlock screen is the only password prompt

`.github/build-iso.sh` downloads Fedora's current plasma-setup source package,
adds this patch, rebuilds it and puts it on the ISO in place of Fedora's.

The patch was written against plasma-setup v6.8.4.
