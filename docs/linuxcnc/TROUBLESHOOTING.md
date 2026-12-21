# LinuxCNC + Studio: troubleshooting

Start with `studio-bridge doctor` on the LinuxCNC computer (`--json` for a machine-readable
list). Every check has an id, a status (ok / warn / FAIL) and, when it is not ok, the fix.

## Doctor checks

| id | What it checks | When it fails, do this |
|---|---|---|
| `python` | Python 3.9+ | LinuxCNC 2.8 on Debian 10 has Python 2.7 for its module: upgrade to LinuxCNC 2.9 (Debian 12 packages, or the LinuxCNC ISO). |
| `module` | `import linuxcnc` works in the bridge's Python | Install LinuxCNC on this computer; with a hand-made venv, create it with `--system-site-packages`. RIP (run-in-place) builds: `source scripts/rip-environment` first. |
| `running` | LinuxCNC answers `stat` | Start LinuxCNC. The bridge waits and reconnects by itself (backoff 0.5 s to 5 s). |
| `version` | 2.8 / 2.9 / master | 2.9 is tested. Master: untested, report what breaks. |
| `ini` | the active INI parses (`#INCLUDE`, duplicates, `[SECTION]KEY` substitution) | Warnings list lines the bridge could not read. With LinuxCNC stopped, pass `--ini /path/to/your.ini`. |
| `kinematics` | trivkins coordinates, gantry joints, non-trivial kins | Non-trivial kins (5-axis, scara, genhex) are flagged: Studio shows joints but does not map them to axes and refuses unhomed jogs. |
| `units` | machine units | Informational: Studio always sees mm. Inch machines are converted here. |
| `gui` | which GUI, which deployment | Informational. The bridge works the same under every GUI and survives a GUI change. |
| `pathpilot` | PathPilot detected | PathPilot's UI owns the sliders and may reset feed override. Treat Override level as advisory there and verify on the machine. |
| `ceiling` | the most Studio may do | `studio-bridge allow override` / `allow full`. Default is watch. |
| `ferror` | `[JOINT_n] FERROR` set and at most 5 mm on every joint (real hardware) | Set FERROR on every joint. Without it Studio stays at Watch: an encoder sign error is a runaway only FERROR stops. |
| `tooltable` | the tool table reads | Fix lines doctor names (LinuxCNC #1704: a line starting with `;` corrupted offsets). |
| `config` | `~/.config/studio-bridge` writable, mode 700 | `chmod 700 ~/.config/studio-bridge`; check ownership if the bridge ever ran as root. |
| `hal` | HAL files readable | Needed for closed-loop and hardware detection only. |
| `port` | TCP 7781 free / answering | Another bridge running? `systemctl --user status studio-bridge`. Or `serve --port 7790`. |
| `network` | the LAN address Studio will use; firewall | `sudo ufw allow 7781/tcp && sudo ufw allow 7782/udp`. |
| `clock` | NTP-synchronised clock | `sudo timedatectl set-ntp true`. Studio shows the clock offset; recordings line up better with it in sync. |
| `mdns` | python-zeroconf present | Optional. Without it Studio finds the bridge by UDP broadcast, or you type `host:port`. |
| `update` | a newer bridge exists | Only reports. Re-run the installer to upgrade. |

## Studio says...

| Message | Cause | Fix |
|---|---|---|
| "no bridge answered" in Add machine | bridge not running, other subnet, or firewall | Type the address. Routers often drop broadcasts between Wi-Fi and wired: `host:port` always works. |
| "wrong code (n tries left)" / "cancelled" | typo, or 5 wrong tries | `studio-bridge pair` on the LinuxCNC computer prints a new code. |
| "unknown token: pair this Studio again" | the token was revoked, or the bridge's config folder was reset | Pair again. |
| "this bridge speaks protocol ... Update the older side" | Studio and bridge versions too far apart | Update whichever is older (re-run the installer for the bridge). |
| "the bridge's TLS certificate changed" | new certificate on the bridge | If you replaced it, forget the machine and pair again; if not, find out why. |
| "Studio cannot stop it" / panel says Watch | Studio is at Watch | Use the machine's E-stop. Raise the level for Hold/Stop from Studio. |
| Level request granted lower than asked | owner ceiling, or FERROR rule | `studio-bridge allow <level>`; set FERROR on every joint. |
| Level fell back to Watch by itself | E-stop, power-off, abort or LinuxCNC restart | By design: a person raises it again after the machine is safe. |
| `stale` | the request was planned before an E-stop/abort/restart | Plan again. (LinuxCNC #5004: a queued MDI ran after an E-stop.) |
| `busy` | MDI while motion or the interpreter runs | Wait until idle. The bridge refuses rather than queue behind running motion. |
| `yielded` | the operator moved the feed slider | Studio stays out. Reclaim in Control when the operator agrees. |
| `units` | an MDI line in mm on a machine in G20 (or the reverse) | Start the line with G21 (or G20). |
| "Studio does not send this to LinuxCNC" | G10, G92, G52, G28.1/G30.1, O-call, M100-M199, M61-M66, `#n=` | Persistent-state codes are done at the machine (LinuxCNC #4918, #2908, #4096). |
| Servo lag test: "following error stayed ~0" | step/dir machine: f-error is the stepgen's, not a measurement | Expected. The test needs encoder feedback (`encoders_in_hal`). |
| "is a suite test ... not the LinuxCNC machine" | a Grbl-executor Learn test started on a LinuxCNC profile | Run the steps at the machine and submit the readings. |

## Known LinuxCNC behaviour the bridge guards against

From `docs/prior-art/linuxcnc-failures.md` (entry numbers there):

- **#38, #5004**: a queued MDI runs after an E-stop once the machine is turned back on. The bridge
  refuses MDI unless idle, and the epoch refuses anything planned before an E-stop.
- **#41, #3314**: a second home request mid-homing ran an axis the wrong way. `home` is refused
  while any joint is homing; unhomed jogs are refused on gantry axes and non-trivial kins.
- **#26, #4918**: `G10 L2 P1.6` edits the wrong coordinate system. G10 is never sent.
- **#29-30, #2908, #4096**: G92/G52 hidden after abort, or not reset. Never sent; telemetry
  carries `offsets.g92` so Studio can see one the operator set.
- **#44, #1084**: `interpreter_errcode` sticks. The bridge reads the error channel instead.
- **#47, #2586**: `wait_complete` does not wait for halui. The bridge re-reads status before every
  request rather than trusting it.
- **#25**: double backlash comp. Capabilities carry `backlash_comp` and the INI's BACKLASH /
  COMP_FILE per joint, so Studio does not compensate twice.
- **#4, #4929**: MAX_JERK per machine. Read from the INI into `traj.max_jerk`.

## Real LinuxCNC in Docker

`studio-bridge/integration/run.sh` builds a Debian trixie image with `linuxcnc-uspace`, starts the
stock AXIS simulator under Xvfb, runs `studio-bridge doctor` and `describe`, then
`integration/test_real_linuxcnc.py` (discovery from the real INI, watch never opens the command
channel, a Full-level MDI move, E-stop bumps the epoch). It needs a working Docker daemon.
