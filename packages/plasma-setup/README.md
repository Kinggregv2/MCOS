# plasma-setup (MC-OS patch)

KDE's first-start setup, rebuilt with `mcos-homed.patch`:

- the account page gets an **Encrypt my files** checkbox, on by default
- when it is ticked, the account is created with systemd-homed: the home folder
  is a LUKS2 (AES-256-XTS, Argon2id) volume encrypted with the user's password,
  unlocked when they log in

`.github/build-iso.sh` downloads Fedora's current plasma-setup source package,
adds this patch, rebuilds it and puts it on the ISO in place of Fedora's.

The patch was written against plasma-setup v6.8.4.
