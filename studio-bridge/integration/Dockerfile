# Real LinuxCNC (simulator configs, no hardware) + studio-bridge, for the integration test.
# Debian trixie ships linuxcnc-uspace 2.9.x from Debian main (no extra repository needed).
FROM debian:trixie-slim
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        linuxcnc-uspace xvfb xauth python3 python3-pytest procps && rm -rf /var/lib/apt/lists/*
RUN useradd -m cnc
USER cnc
WORKDIR /home/cnc
COPY --chown=cnc:cnc . /home/cnc/studio-bridge
ENV PYTHONPATH=/home/cnc/studio-bridge
CMD ["/home/cnc/studio-bridge/integration/run-in-container.sh"]
