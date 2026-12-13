#!/bin/sh
# Run by Buildroot on the target directory ($1) before the root filesystem is packed
# (BR2_ROOTFS_POST_BUILD_SCRIPT). The directory survives between builds: keep this idempotent.
set -eu

# inittab runs `mount -a`; the mb_psu100 driver's fault_log lives in debugfs.
grep -q '/sys/kernel/debug' "$1/etc/fstab" ||
    printf 'debugfs\t\t/sys/kernel/debug\tdebugfs\tdefaults\t0\t0\n' >> "$1/etc/fstab"
