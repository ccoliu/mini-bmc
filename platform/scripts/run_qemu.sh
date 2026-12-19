#!/usr/bin/env bash
# Boots the guest on QEMU's ast2600-evb, serial console on this terminal (Ctrl-A X quits).
#   QEMU (default: the platform/qemu/build.sh build), IMAGES (default: the Buildroot output).
#   QMP_SOCKET (default: $PLATFORM_CACHE/qmp.sock): where qmp_inject.py reaches this QEMU. Give
#   each one its own when running several at once.
#   SENSORD_PORT (default 7000): host port, on 127.0.0.1 only, forwarded to the guest's port 7000,
#   where socat bridges to sensord's socket. Give each QEMU its own too.
#   Extra arguments go to QEMU, e.g. `-s -S` to wait for gdb.
set -euo pipefail

CACHE=${PLATFORM_CACHE:-$HOME/.cache/mini-bmc-platform}
QEMU=${QEMU:-$CACHE/qemu/bin/qemu-system-arm}
IMAGES=${IMAGES:-$CACHE/buildroot-output/images}
QMP_SOCKET=${QMP_SOCKET:-$CACHE/qmp.sock}
SENSORD_PORT=${SENSORD_PORT:-7000}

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
# User networking (slirp, no root needed): the first NIC is the SoC's MAC0, the guest's eth0,
# which gets its address by DHCP. hostfwd listens on loopback only: the sensord protocol has
# no authentication.
exec "$QEMU" -M ast2600-evb -nographic \
    -kernel "$IMAGES/zImage" -initrd "$IMAGES/rootfs.cpio" -dtb "$IMAGES/mini-bmc-ast2600.dtb" \
    -device mb-psu100,bus=aspeed.i2c.bus.8,address=0x58,id=psu0 \
    -qmp "unix:$QMP_SOCKET,server=on,wait=off" \
    -nic "user,model=ftgmac100,hostfwd=tcp:127.0.0.1:$SENSORD_PORT-:7000" \
    "$@"
