# LinuxCNC in Studio: the 10-minute path

Works with any LinuxCNC 2.9 machine (stock sim configs, Mesa retrofits, gantries, PathPilot)
and any GUI (AXIS, gmoccapy, QtDragon, Probe Basic, PathPilot). You write no configuration:
studio-bridge reads your INI.

Studio connects at **Watch**: it reads the machine and sends nothing. Your LinuxCNC screen stays
in charge. You raise the level when you want Studio to do more.

## 1. On the LinuxCNC computer: install studio-bridge (3 minutes)

**From Studio, one line.** On the Studio computer, in `tools/`:

```sh
uv run python -m controllers.lcnc_bundle      # shares the installer on your network for 30 minutes
```

It prints a line to type on the LinuxCNC computer:

```sh
curl -fsSL http://192.168.1.20:8848/install.sh | sh
```

**Or from a copied folder** (USB stick, no network to the Studio computer):

```sh
tar xzf studio-bridge.tar.gz && sh studio-bridge/install.sh
```

**Or by hand with pip/venv** (any Python 3.9+, no .deb):

```sh
python3 -m venv --system-site-packages ~/.local/share/studio-bridge/venv   # must see LinuxCNC's module
~/.local/share/studio-bridge/venv/bin/pip install ./studio-bridge          # optional: './studio-bridge[mdns]'
~/.local/share/studio-bridge/venv/bin/studio-bridge doctor
```

The installer needs no root and writes only under your home folder. It checks Python 3.9+
(LinuxCNC 2.9 on Debian 11/12 has 3.9 or 3.11; 2.8 on Debian 10 ships Python 2.7 for its module,
so upgrade LinuxCNC first), checks that Python can `import linuxcnc`, makes a venv that can still
see LinuxCNC's module, puts `studio-bridge` in `~/.local/bin`, and runs `studio-bridge doctor`.

To start it at every login, add `--service` (`curl ... | sh -s -- --service`). That installs a
systemd user service. Otherwise:

```sh
studio-bridge serve
```

It prints:

```
studio-bridge 0.1.0 (protocol 1-1) listening on 192.168.1.40:7781
LinuxCNC: up, 2.9.4
integration ceiling on this computer: watch (change: studio-bridge allow <level>)
discovery: UDP 7782; mDNS: _studio-bridge._tcp

    PAIRING CODE:  720 409    (Studio > Machines > Add a machine; valid 10 min)
```

Start LinuxCNC before or after: the bridge waits for it and survives restarts and GUI changes.

**Firewall.** If `ufw` is on: `sudo ufw allow 7781/tcp && sudo ufw allow 7782/udp`. Doctor says
when it is needed.

## 2. In Studio: add the machine (1 minute)

Machines > **Add a machine** (the first-run wizard opens on *Your machines*). Under *LinuxCNC on
the network* the bridges Studio heard are listed: click **Use this** on yours (or type its address
and port and click **Check**), enter the pairing code, and **Pair and add**.

![Add machine: LinuxCNC](img/01-add-linuxcnc.png)

Studio reads the machine description and creates a machine profile from it. Rates, accelerations,
travel, scales, f-error limits and the axis map carry the source "controller-config:linuxcnc:<INI>".
It joins your machines with connection *LinuxCNC bridge*, and the title-bar machine selector picks
it for Control.

## 3. Watch it (now)

With it selected, the Control tab's right-hand panel shows the LinuxCNC machine: state, commanded and actual position, following error per
joint, overrides, spindle, program line, and LinuxCNC's own messages.

![Watch level](img/02-watch.png)

At Watch, Studio cannot stop the machine. The panel says so, and the title-bar STOP tells you to
use the machine's E-stop.

## 4. Let Studio help (when you want)

Two switches, both needed:

1. **On the LinuxCNC computer**, the owner sets the most Studio may ever do:
   `studio-bridge allow override` or `studio-bridge allow full`.
2. **In Studio**, a person raises the level in Control (Watch / Override / Full).

| Level | Studio may |
|---|---|
| Watch | read everything; command nothing |
| Override | lower feed override (50-100 %, 10 % steps), hold, stop. If the operator moves the slider, Studio stays out until you hand it back. |
| Full | MDI and programs, jog, home. Each goes through Studio's MDI policy (no G10/G92/G52/G28.1/O-calls/M100-M199/parameter writes) and LinuxCNC's own limits. Agents still need a person's approval. |

![Full level, running](img/03-full-running.png)

Any E-stop, power-off, abort or LinuxCNC restart drops Studio back to Watch and invalidates
anything planned before it. Real hardware with any joint missing `[JOINT_n] FERROR` (or above
5 mm) stays at Watch whatever you allow.

## 5. Learn the machine (no extra sensor on a servo machine)

The Machines tab shows the machine's page: what Studio knows, and the tests that fit a LinuxCNC
machine, ranked:

- **Read the LinuxCNC configuration**: already done at pairing.
- **Servo lag and friction from following error**: move each axis back and forth at the machine
  while Studio records (Watch is enough). Needs encoder feedback: on step/dir machines f-error is
  about 0, and the test says so instead of inventing numbers.
- **Which joint drives which axis**: jog each axis in turn; Studio confirms the axis map and how
  closely gantry sides track.
- **Servo loop stiffness**: push the spindle nose with a force gauge, along one axis only.

![Learn for a LinuxCNC machine](img/04-learn.png)

## Keep going

- `studio-bridge doctor`: what is wrong and how to fix it (see TROUBLESHOOTING.md).
- `studio-bridge check-update`: tells you if a newer bridge exists. Nothing updates itself:
  re-run the installer to upgrade.
- `studio-bridge tokens` / `tokens --revoke <id>`: who is paired. `studio-bridge pair`: a new code.
- Log: `~/.config/studio-bridge/bridge.log`.

The screenshots were taken from Studio (`gserve.py --sim`, port 8841) paired with
`studio-bridge serve --fake studio-bridge/tests/configs/servo7i77/servo.ini`: the bridge's
simulated LinuxCNC, driven by a Mesa 7i77 servo-retrofit INI.
