# syntax=docker/dockerfile:1
# The sensord service in platform mode (platform/compose.yml): socat from the socket redfishd
# uses to the guest's sensord bridge, which QEMU forwards to 127.0.0.1:7000 in its own network
# namespace (shared through network_mode: service:qemu).
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends socat \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --no-create-home bmc \
 && mkdir -p /run/mini-bmc \
 && chown bmc /run/mini-bmc
# Same fixed UID as redfishd: the socket is created 0755, so only that user can connect.
USER 10001
ENTRYPOINT ["socat", "UNIX-LISTEN:/run/mini-bmc/sensord.sock,fork,unlink-early", "TCP:127.0.0.1:7000"]
