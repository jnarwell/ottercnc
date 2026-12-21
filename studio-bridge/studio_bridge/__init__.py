"""studio-bridge: runs on the LinuxCNC computer, reads LinuxCNC through its Python module and
speaks Studio's documented JSON protocol (docs/linuxcnc/PROTOCOL.md) over WebSocket + HTTP.

This is the only part of Studio that imports `linuxcnc` (GPL-2.0-only). It is a separate
program; Studio talks to it over the network and never imports it (docs/prior-art/
licences-linuxcnc.md). No LinuxCNC source was copied here: behaviour comes from the LinuxCNC
documentation (python-interface.adoc, ini-config.adoc, hal docs) and the issues cited inline.

Python 3.9+ and the standard library only (LinuxCNC 2.9 on Debian 11 ships 3.9). `zeroconf`
is used for mDNS when it is installed, and is optional.
"""

VERSION = "0.1.0"
PROTOCOL_MIN = 1
PROTOCOL_MAX = 1
DEFAULT_PORT = 7781
DISCOVERY_PORT = 7782
MDNS_TYPE = "_studio-bridge._tcp.local."
