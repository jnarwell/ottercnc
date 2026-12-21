#!/bin/sh
# Inside the container: start LinuxCNC's stock AXIS simulator under a virtual display, wait until
# its python interface answers, then run the real-LinuxCNC tests and studio-bridge doctor.
set -eu
CFG=${SIM_CONFIG:-/usr/share/doc/linuxcnc/examples/sample-configs/sim/axis/axis.ini}
[ -f "$CFG" ] || CFG=$(find /usr/share/doc/linuxcnc -name axis.ini -path '*sim/axis*' | head -1)
mkdir -p "$HOME/sim" && cp -r "$(dirname "$CFG")"/. "$HOME/sim/" && CFG="$HOME/sim/$(basename "$CFG")"
xvfb-run -a linuxcnc "$CFG" > "$HOME/linuxcnc.log" 2>&1 &
i=0
until python3 -c "import linuxcnc; s=linuxcnc.stat(); s.poll()" 2>/dev/null; do
  i=$((i+1)); [ $i -gt 90 ] && { echo "LinuxCNC did not come up"; tail -50 "$HOME/linuxcnc.log"; exit 1; }
  sleep 1
done
echo "LinuxCNC is up ($CFG)"
python3 -m studio_bridge doctor || true
python3 -m studio_bridge describe | head -40
STUDIO_BRIDGE_REAL=1 python3 -m pytest -q /home/cnc/studio-bridge/integration/test_real_linuxcnc.py
