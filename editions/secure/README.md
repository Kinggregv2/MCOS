# Secure MC OS

MC OS on Debian where the main system has no internet and no apps. It only shows the desktop and starts
virtual machines ("boxes", [packages/mcos-boxes](../../packages/mcos-boxes)); every program runs in one of them.

It's the Debian edition (`editions/debian`) with other packages:

- `without.txt`: packages of `editions/debian/packages.txt` it leaves out
- `configure.sh`: its own settings, run at the end of `editions/debian/configure.sh`
- `mcos-repo/` gets the three mcos-boxes packages instead of the MC-OS apps

`MCOS_EDITION=secure editions/debian/build-iso.sh` makes the ISO, `.github/workflows/build-secure.yml` builds, tests
and publishes it.
