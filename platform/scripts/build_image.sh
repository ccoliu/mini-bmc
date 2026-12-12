#!/usr/bin/env bash
# Builds the guest image: Buildroot at BUILDROOT_REF with this repo's BR2_EXTERNAL tree.
#   PLATFORM_CACHE (default ~/.cache/mini-bmc-platform): sources, downloads and output live
#   there, outside the repo (several GB). Keep it on the Linux filesystem, not under /mnt/c.
# Result: $PLATFORM_CACHE/buildroot-output/images/{zImage,rootfs.cpio,mini-bmc-ast2600.dtb}
# Arguments are Buildroot targets run before the full build, for what Buildroot does not notice
# changed: `build_image.sh linux-reconfigure` after editing the kernel config fragment or the
# board DTS, `build_image.sh mb-psu100-rebuild` after editing the driver.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
EXTERNAL=$ROOT/platform/br2-external
# shellcheck source=../br2-external/BUILDROOT_REF
. "$EXTERNAL/BUILDROOT_REF"
CACHE=${PLATFORM_CACHE:-$HOME/.cache/mini-bmc-platform}
SRC=$CACHE/buildroot
OUT=$CACHE/buildroot-output

# Build in a clean environment: whatever the developer's shell carries leaks into host tools.
# Seen on WSL: the Windows PATH (Buildroot refuses a PATH with spaces) and Anaconda (host-cmake
# picked up its Qt and failed). Keep only what the build needs, plus proxy settings if any.
clean_env=(env -i "HOME=$HOME" "TERM=${TERM:-dumb}" "LANG=C.UTF-8"
    "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    "BR2_DL_DIR=$CACHE/dl")  # shared download cache: a rebuild from scratch fetches nothing
for var in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY SSL_CERT_FILE; do
    if [[ -n ${!var:-} ]]; then
        clean_env+=("$var=${!var}")
    fi
done

if [[ ! -d $SRC/.git ]]; then
    git clone --depth 1 --branch "$BUILDROOT_TAG" https://gitlab.com/buildroot.org/buildroot.git "$SRC"
fi
git -C "$SRC" reset --quiet --hard "$BUILDROOT_TAG"
if [[ $(git -C "$SRC" rev-parse HEAD) != "$BUILDROOT_COMMIT" ]]; then
    echo "$BUILDROOT_TAG is not $BUILDROOT_COMMIT: the tag moved, refusing to build" >&2
    exit 1
fi

# The defconfig is the source of truth: regenerate .config from it on every build.
"${clean_env[@]}" make -C "$SRC" O="$OUT" BR2_EXTERNAL="$EXTERNAL" mini_bmc_ast2600_defconfig
if (($#)); then
    "${clean_env[@]}" make -C "$SRC" O="$OUT" "$@"
fi
"${clean_env[@]}" make -C "$SRC" O="$OUT"
ls -l "$OUT/images"
