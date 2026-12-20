# syntax=docker/dockerfile:1
# Runs the platform guest for Compose (platform/compose.yml). QEMU and the guest image are not
# built here: they come from platform/qemu/build.sh and platform/scripts/build_image.sh, bind-
# mounted read-only at /platform. QEMU is linked against the build machine's libraries, so BASE
# must be that machine's distribution: Ubuntu 22.04 by default, 24.04 in CI (PLATFORM_BASE in
# platform/compose.yml).
ARG BASE=ubuntu:22.04
FROM ${BASE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        libglib2.0-0 libpixman-1-0 libslirp0 zlib1g python3 \
 && rm -rf /var/lib/apt/lists/*
COPY scripts/run_qemu.sh scripts/qmp_inject.py /usr/local/bin/
ENV QEMU=/platform/qemu/bin/qemu-system-arm \
    IMAGES=/platform/buildroot-output/images \
    QMP_SOCKET=/run/qemu/qmp.sock
RUN mkdir -p /run/qemu
# The serial console goes to the container log; faults go in with
#   docker compose exec qemu qmp_inject.py temperature 110000
ENTRYPOINT ["run_qemu.sh"]
