# shellcheck shell=bash
# The virtual computer the ISO tests use (boot-test.sh, install-test.sh source this), for the
# processor of the machine they run on: Intel/AMD or ARM.
#   accel        kvm, or tcg (everything emulated, much slower: GitHub's ARM machines have no KVM)
#   slow         how many times longer to wait for things
#   serial       the kernel's name for the serial port
#   uefi_vars    template for the UEFI settings file
#   machine      QEMU command: machine, processor, UEFI, screen, keyboard
#   nic          its network card
#   cdrom ISO    sets cd_args: QEMU arguments that put the ISO in the drive
# With MCOS_TEST_IOMMU=1 (Secure MC OS, Intel/AMD): a computer whose network card can be given to a virtual machine.
nic=(-nic user,model=virtio-net-pci)
accel=tcg; [ -e /dev/kvm ] && accel=kvm
slow=1
if [[ $(uname -m) == aarch64 ]]; then
    serial=ttyAMA0
    uefi_vars=/usr/share/AAVMF/AAVMF_VARS.fd
    cpu=host; [[ $accel == tcg ]] && cpu=cortex-a72 slow=5  # "max" is much slower to imitate
    machine=(qemu-system-aarch64 -machine "virt,gic-version=max,accel=$accel" -cpu "$cpu" -smp 4 -m 6144
        -drive if=pflash,format=raw,readonly=on,file=/usr/share/AAVMF/AAVMF_CODE.no-secboot.fd
        -device virtio-gpu-pci -device qemu-xhci -device usb-kbd -device usb-tablet -display none)
    cdrom() { cd_args=(-device virtio-scsi-pci -drive "if=none,id=cd,media=cdrom,readonly=on,file=$1" -device scsi-cd,drive=cd); }
else
    serial=ttyS0
    uefi_vars=/usr/share/OVMF/OVMF_VARS_4M.fd
    machine=(qemu-system-x86_64 -machine "q35,accel=$accel" -cpu max -smp 4 -m 6144
        -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd
        -vga virtio -display none)
    cdrom() { cd_args=(-cdrom "$1"); }
    if [[ ${MCOS_TEST_IOMMU:-} ]]; then
        machine=(qemu-system-x86_64 -machine "q35,accel=$accel,kernel-irqchip=split" -cpu max -smp 4 -m 10000
            -device intel-iommu,intremap=on,caching-mode=on,device-iotlb=on
            -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd
            -vga virtio -display none)
        nic=(-netdev user,id=n -device pcie-root-port,id=rp1,slot=1 -device e1000e,netdev=n,bus=rp1,romfile=)
    fi
fi
