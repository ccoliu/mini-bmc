#!/usr/bin/env bash
# Builds qemu-system-arm at QEMU_REF with platform/qemu/patches/*.patch applied, in order.
#   PLATFORM_CACHE (default ~/.cache/mini-bmc-platform), JOBS (default 4: the WSL machine has
#   5 GB of RAM). Result: $PLATFORM_CACHE/qemu/bin/qemu-system-arm, where run_qemu.sh looks.
# Needs: ninja-build pkg-config libglib2.0-dev libpixman-1-dev libslirp-dev python3-venv flex bison
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=QEMU_REF
. "$HERE/QEMU_REF"
CACHE=${PLATFORM_CACHE:-$HOME/.cache/mini-bmc-platform}
SRC=$CACHE/qemu-src
JOBS=${JOBS:-4}

if [[ ! -d $SRC/.git ]]; then
    git clone --depth 1 --branch "$QEMU_TAG" https://gitlab.com/qemu-project/qemu.git "$SRC"
fi
# Back to pristine upstream every time, so the patches are the only difference.
git -C "$SRC" reset --quiet --hard "$QEMU_TAG"
git -C "$SRC" clean --quiet -fd --exclude=build
if [[ $(git -C "$SRC" rev-parse HEAD) != "$QEMU_COMMIT" ]]; then
    echo "$QEMU_TAG is not $QEMU_COMMIT: the tag moved, refusing to build" >&2
    exit 1
fi
for patch in "$HERE"/patches/*.patch; do
    [[ -e $patch ]] || continue
    echo "applying $(basename "$patch")"
    git -C "$SRC" apply "$patch"
done

cd "$SRC"
# Only the ARM system emulator, and nothing a headless, scripted run does not use. slirp is the
# user networking run_qemu.sh needs: without --enable, a missing libslirp-dev goes unnoticed here.
./configure --prefix="$CACHE/qemu" --target-list=arm-softmmu --enable-slirp --disable-docs \
    --disable-gtk --disable-sdl --disable-opengl
make -j"$JOBS"
make install
"$CACHE/qemu/bin/qemu-system-arm" --version | head -n 1
