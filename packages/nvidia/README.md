# NVIDIA drivers for MC OS (Debian)

The driver is NVIDIA's own, as CachyOS packs it: NVIDIA's files unchanged, plus CachyOS's fixes to the
open kernel modules and its settings. Nothing here changes the driver; it's only put into a Debian package.

- `fetch.py` downloads CachyOS's packages and checks their signatures (`cachyos.gpg`; the few packages
  CachyOS takes unchanged from Arch Linux are checked with Arch's keys).
- `build-deb.sh` makes one package of them: `mcos-nvidia` (GTX 16, RTX 20 and newer) or `mcos-nvidia-580`
  (GTX 750 to GTX 10, Titan V).
- `test-deb.sh` installs it on Debian with MC OS's kernel. There's no NVIDIA card in that test.
- `publish.sh` puts it into the release `nvidia`, which is a package source for apt.

`.github/workflows/nvidia.yml` does all of that every 6 hours when CachyOS has something new, or when Debian
has a new kernel series. MC OS gets it with its normal updates. A new kernel series (7.3 to 7.4) waits on
computers with an NVIDIA card until the driver was built for it here.

Left out on purpose: CachyOS's setting `NVreg_InitializeSystemMemoryAllocations=0`, which is a little faster
but lets programs see what others left in memory.
