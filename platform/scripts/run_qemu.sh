#!/usr/bin/env bash
# Boots the guest on QEMU's ast2600-evb, serial console on this terminal (Ctrl-A X quits).
#   QEMU (default: the platform/qemu/build.sh build), IMAGES (default: the Buildroot output).
#   QMP_SOCKET (default: $PLATFORM_CACHE/qmp.sock): where qmp_inject.py reaches this QEMU. Give
#   each one its own when running several at once.
#   Extra arguments go to QEMU, e.g. `-s -S` to wait for gdb.
set -euo pipefail

CACHE=${PLATFORM_CACHE:-$HOME/.cache/mini-bmc-platform}
QEMU=${QEMU:-$CACHE/qemu/bin/qemu-system-arm}
IMAGES=${IMAGES:-$CACHE/buildroot-output/images}
QMP_SOCKET=${QMP_SOCKET:-$CACHE/qmp.sock}

for file in "$QEMU" "$IMAGES/zImage" "$IMAGES/rootfs.cpio" "$IMAGES/mini-bmc-ast2600.dtb"; do
    if [[ ! -e $file ]]; then
        echo "missing $file: run platform/qemu/build.sh and platform/scripts/build_image.sh" >&2
        exit 1
    fi
done

# No -append: the kernel takes "console=ttyS4,115200n8" from the DTB's /chosen/bootargs, and
# QEMU puts its first serial port on UART5 (ttyS4) for this machine.
# The MB-PSU100 (platform/qemu/patches/) sits where the board DTS puts it: bus 8, 0x58; QMP
# reaches it as /machine/peripheral/psu0.
exec "$QEMU" -M ast2600-evb -nographic \
    -kernel "$IMAGES/zImage" -initrd "$IMAGES/rootfs.cpio" -dtb "$IMAGES/mini-bmc-ast2600.dtb" \
    -device mb-psu100,bus=aspeed.i2c.bus.8,address=0x58,id=psu0 \
    -qmp "unix:$QMP_SOCKET,server=on,wait=off" \
    "$@"
