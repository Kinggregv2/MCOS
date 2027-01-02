# shellcheck shell=bash
# MC-OS: settings of a new system, the same on every edition. Loaded while the ISO is built
# (config.sh, editions/debian/configure.sh).

# No KDE Wallet: it would ask for a password of its own, and MC OS only has one, the drive's.
# Everything a wallet would hold is on the encrypted drive anyway.
printf '[Wallet]\nEnabled=false\nFirst Use=false\n' >/etc/xdg/kwalletrc

# Firefox as Mozilla makes it: no bookmarks or start page of the Linux system it's built for
mkdir -p /etc/firefox/policies
cat >/etc/firefox/policies/policies.json <<'POLICIES'
{
  "policies": {
    "NoDefaultBookmarks": true,
    "DontCheckDefaultBrowser": true,
    "OverrideFirstRunPage": "",
    "OverridePostUpdatePage": "",
    "Homepage": { "URL": "about:home", "StartPage": "homepage" }
  }
}
POLICIES
