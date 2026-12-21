# studio-bridge protocol, version 1

studio-bridge runs on the LinuxCNC computer, reads LinuxCNC through its Python interface and
speaks this protocol to Studio. Studio never imports LinuxCNC's `linuxcnc` module (GPL-2.0-only,
see `docs/prior-art/licences-linuxcnc.md`): this document is the whole interface between them.
Anyone may write another client from it.

Implementations: `studio-bridge/studio_bridge/server.py` + `control.py` (bridge),
`tools/controllers/linuxcnc.py` + `wsock.py` (Studio). Tests on both sides speak it over a real
socket: `studio-bridge/tests/test_server.py`, `tools/test_linuxcnc_adapter.py`.

## Transport

| What | Where |
|---|---|
| WebSocket (RFC 6455, text frames, JSON) | `ws://<host>:7781/ws` (or `wss://` with `--tls-cert/--tls-key`) |
| Health, plain HTTP | `GET /health` |
| Pairing, plain HTTP | `POST /pair` |
| New pairing code, loopback only | `GET /local/pair-code` (answers only to 127.0.0.1 / ::1) |
| LAN discovery | UDP 7782: send `STUDIO-BRIDGE-DISCOVER v1`, the bridge answers with its announce JSON |
| mDNS (optional, if python-zeroconf is installed on the bridge) | `_studio-bridge._tcp.local.`, TXT `v=<bridge version>`, `tls=0/1` |

Every length is capped: messages 8 MB, HTTP bodies 64 kB, MDI lines 254 characters, program
uploads 20 MB. Units on the wire are **millimetres, mm/s and seconds**, whatever the machine's
own units (the bridge converts at the boundary). Rotary axes stay in degrees.

## Health and discovery

`GET /health` and the UDP answer carry no secret:

```json
{"ok": true, "service": "studio-bridge", "bridge_version": "0.1.0", "name": "mill-pc",
 "protocol": {"min": 1, "max": 1}, "tls": false,
 "linuxcnc": {"up": true, "version": "2.9.4", "series": "2.9", "reason": ""},
 "pairing": {"active": true, "expires_in_s": 512}, "requires_token": true}
```

The UDP announce is `{"service", "name", "port", "tls", "bridge_version", "protocol"}`; the
sender's IP is the bridge's address.

## Pairing

The bridge prints a 6-digit code when it starts with no Studio paired (or on `studio-bridge pair`).
A code lives 10 minutes and allows 5 wrong tries, then it is cancelled.

```
POST /pair  {"code": "720409", "client": "Studio"}
200 {"token": "<43 characters, url-safe>", "bridge_version": "0.1.0", "name": "mill-pc",
     "protocol": {"min": 1, "max": 1}, "fingerprint": "<sha256 of the TLS cert, or null>"}
403 {"error": "wrong code (4 tries left)"}
```

The bridge stores only the SHA-256 of the token (`~/.config/studio-bridge/tokens.json`, 0600).
Studio stores the token in a 0600 file outside the machine profile
(`~/.config/studio/bridges/<machine>.token`). With TLS, Studio pins `fingerprint` and refuses a
changed certificate. Revoke on the bridge with `studio-bridge tokens --revoke <id>`.

## Session

Client to bridge, first message within 10 s:

```json
{"type": "hello", "protocol": [1], "token": "...", "client": "Studio", "level": "watch"}
```

`protocol` lists every version the client speaks; the bridge picks the highest it shares. Then:

| Bridge answer | Meaning |
|---|---|
| `{"type": "welcome", "protocol": 1, "bridge_version", "session", "client", "level", "ceiling", "epoch", "machine", "version", "linuxcnc": "up"/"down", "reason"}` | in |
| `{"type": "error", "code": "auth", ...}` then close 4401 | unknown token: pair again |
| `{"type": "error", "code": "version", "message": "... Update the older side"}` then close 4400 | no shared version |

`machine` is the description in the next section. The bridge pings every 10 s.

### Messages after the welcome

| Client sends | Bridge answers |
|---|---|
| `{"type": "subscribe", "rate_hz": 20}` | `{"type": "subscribed", "rate_hz": 20}` then `telemetry` frames at that rate (0.2 to `telemetry_max_hz`, default 50) |
| `{"type": "unsubscribe"}` | frames stop |
| `{"type": "level", "level": "override"}` | `{"type": "level", "level": <granted>, "requested", "ceiling"}` |
| `{"type": "request", "id": 7, "op": "...", "args": {...}}` | `{"type": "reply", "id": 7, "ok": true, "result": {...}}` or `{"type": "reply", "id": 7, "ok": false, "error": {"code", "message", "hint"}}` |

Unprompted, the bridge also sends:

- `{"type": "machine", "machine", "version", "epoch", "level"}` after LinuxCNC restarts (a new
  INI may mean a new machine: clients re-read everything);
- `{"type": "level", "level": "watch", "reason": "epoch", "ceiling"}` when the epoch changes (see
  below) while the session is above watch. A person must raise it again. A client should then
  stop asking for more on reconnect.

## Integration levels

| Level | The bridge allows |
|---|---|
| `watch` (default) | reads only. The bridge never opens LinuxCNC's command channel for a watch session. |
| `override` | `hold`, `stop`, `feed_override` 0.5..1.0 in 0.1 steps, `feed_100`, `reclaim`, `jog_stop` |
| `full` | everything above, plus `mdi`, `program.upload`, `program.run`, `resume`, `jog`, `home`; feed override 0..MAX_FEED_OVERRIDE |

Granted = min(requested, the owner's ceiling, what the machine allows):

- the owner's ceiling is set on the LinuxCNC computer (`studio-bridge allow watch|override|full`,
  default watch); `ceiling` = `{"level", "why": [...]}` explains it;
- on real hardware (not a simulator HAL), every joint needs `[JOINT_n] FERROR` set and at most 5 mm,
  else watch only: an encoder sign error is a runaway only FERROR stops.

Never, at any level: releasing E-stop or turning the machine on (`machine_on`, `estop_reset`
answer `never`). Those happen at the machine.

**Operator yield.** If the feed override moves to a value Studio did not set (the operator's
slider), the bridge marks it `yielded` and refuses Studio's `feed_override` until `reclaim`.

**Epoch.** A counter that goes up on E-stop, power-off, abort (including Studio's own `stop`) and
LinuxCNC restart. Motion requests carry the `epoch` they were planned in; an older epoch is refused
with `stale`, so nothing planned before an E-stop runs after it (LinuxCNC #5004). Making things
safer (`hold`, `stop`, `jog_stop`) needs no epoch.

## Ops

| op | level | args | result |
|---|---|---|---|
| `ping` | any | | `{"pong": true, "t"}` |
| `describe` | any | | `{"machine", "version", "up", "ceiling", "reason"}` |
| `status` | any | | one telemetry frame |
| `errors` | any | `last` (default 100) | `{"errors": [...]}` |
| `sample` | any | `seconds` (≤60), `rate_hz` (≤500) | `{"t": [...], "joint_pos": [[...]], "ferror": [[...]], "joint_axis", "requested_hz", "effective_hz"}` |
| `hold` | override | `source` | `{"held": true}` |
| `stop` | override | `source` | `{"aborted": true, "epoch"}` |
| `feed_override` | override | `value` | `{"feed"}` |
| `feed_100` | override | | `{"feed": 1.0}` |
| `reclaim` | override | | `{"yielded": false}` |
| `jog_stop` | override | | `{"stopped": true}` (every axis) |
| `resume` | full | `epoch` | `{"resumed": true}` |
| `mdi` | full | `line`, `units` ("mm"/"inch"), `epoch`, `timeout`, `since_err` | `{"sent", "rc", "errors"}` |
| `program.upload` | full | `name` (`*.ngc/.nc/.tap/.gcode`), `text` | `{"path", "bytes"}` (into `<PROGRAM_PREFIX>/studio/`) |
| `program.run` | full | `name`, `start_line`, `epoch` | `{"running": "<path>"}` |
| `jog` | full | `axis`, `distance_mm`, `feed_mm_min`, `epoch` | `{"jogging": "<axis>", "joint_mode"}` |
| `home` | full | `joint` (-1 = all), `epoch` | `{"homing": <joint>}` |

`sample` polls a stat object of its own on the LinuxCNC computer (user space: the effective rate
is reported, not assumed; it sees servo lag and friction, not chatter). `mdi` needs the machine on,
homed (unless NO_FORCE_HOMING) and idle: a line is refused while motion runs rather than queued
behind it. If the machine's program units differ from `units`, the line must carry G20/G21.

Error codes: `level`, `bounds`, `busy`, `not_ready`, `stale`, `yielded`, `units`, `never`,
`linuxcnc_down`, `bad_request`, `internal`. Each error has a human `message` and a `hint` saying
what to do.

## The machine description

From the INI (with `#INCLUDE`, duplicates and `[SECTION]KEY` substitution), the HAL files, the
tool table and live stat. Abridged:

```json
{"name": "Studio test 7i77 servo retrofit", "ini_path": "/home/cnc/linuxcnc/configs/mill/mill.ini",
 "linuxcnc": {"version": "2.9.4", "source": "module"},
 "units": {"machine": "mm", "mm_per_unit": 1.0, "angular": "degree"},
 "kinematics": {"module": "trivkins", "coordinates": "XYZ", "trivial": true, "joints": 3,
                "joint_axis": ["X", "Y", "Z"], "gantry": {}, "flags": []},
 "axes": {"X": {"min_limit": -1.0, "max_limit": 760.0, "max_velocity": 100.0, "max_acceleration": 600.0,
                "rotary": false, "joints": [0]}},
 "joints": [{"index": 0, "axis": "X", "ferror": 1.0, "min_ferror": 0.1, "backlash": 0.012, "comp_file": null,
             "scale": {"key": "STEP_SCALE", "per_unit": 1000.0, "per_mm": 1000.0}, "home_sequence": "1"}],
 "spindles": [{"index": 0, "max_rpm": 6000.0, "min_rpm": 100.0}],
 "traj": {"max_linear_velocity": 100.0, "planner_type": 0, "max_jerk": null, "servo_period_ns": 1000000},
 "kind_hint": "mill", "gui": {"name": "QtDragon", "raw": "qtvcp qtdragon"},
 "deployment": {"kind": "mesa-retrofit", "evidence": ["Mesa boards 5i25, 7i77"]},
 "mode": {"kind": "real", "evidence": ["Mesa hostmot2 driver: hm2_pci, hostmot2"]},
 "hardware": {"mesa": {"drivers": ["hm2_pci", "hostmot2"], "boards": ["5i25", "7i77"]},
              "encoders_in_hal": true, "stepgen_in_hal": false, "probe_wired": true},
 "probe": {"wired": true, "gcodes": ["G38.2", "G38.3", "G38.4", "G38.5"]},
 "tool_table": {"path": "...", "tools": [...]}, "display": {"program_prefix": "...", "max_feed_override": 1.2},
 "ferror_limits_set": true, "warnings": []}
```

Gantry: `coordinates=XYYZ` gives `"gantry": {"Y": [1, 2]}`. Non-trivial kinematics set
`"trivial": false` and `flags` (Studio then refuses unhomed jogs and does not map joints to axes).
`deployment.kind` is `stock`, `pathpilot` or `mesa-retrofit`; `mode.kind` is `sim`, `real` or
`unknown`. `encoders_in_hal` is true when a joint's `motor-pos-fb` is netted to a device position
(encoder, resolver, drive) rather than a stepgen or the command: only then is following error a
measurement.

## Telemetry frame

```json
{"type": "telemetry", "t": 1234.5, "wall": 1766236534.2, "epoch": 3, "linuxcnc": "up", "level": "watch",
 "state": "idle",
 "task": {"state": "STATE_ON", "mode": "MODE_MANUAL", "interp": "INTERP_IDLE", "estop": false},
 "homed": [true, true, true],
 "pos": {"cmd": {"X": 0.0, "Y": 0.0, "Z": 0.0}, "act": {...}, "work": {...}},
 "offsets": {"g5x_index": 1, "g5x": {...}, "g92": {...}, "tool": {...}}, "tool": 0,
 "joints": [{"index": 0, "axis": "X", "homed": true, "homing": false, "fault": false,
             "pos": 0.0, "ferror": 0.0, "ferror_high": 0.0, "vel": 0.0}],
 "velocity": 0.0,
 "overrides": {"feed": 1.0, "rapid": 1.0, "max_velocity": 100.0, "studio_set": null, "yielded": false},
 "spindles": [{"index": 0, "speed_cmd_rpm": 0.0, "direction": 0, "enabled": false, "override": 1.0,
               "speed_fb_rpm": 0.0, "load": 12.0}],
 "program": {"file": "", "line": 0, "motion_line": 0, "queue": 0}, "program_units": "mm",
 "probe": {"tripped": false, "value": false, "position": {...}}, "hal": {},
 "errors": [{"seq": 4, "t": 1766236530.1, "kind": "error", "text": "joint 0 following error"}]}
```

`state` is one of `offline`, `estop`, `off`, `homing`, `paused`, `running`, `jogging`, `idle`.
When LinuxCNC is not running the frame is `{"state": "offline", "reason", "errors"}` and the bridge
keeps retrying (0.5 s doubling to 5 s). `speed_fb_rpm` and `load` appear only when the owner
names HAL pins in `~/.config/studio-bridge/config.json`:
`"hal_pins": {"spindle_speed_rps": "spindle.0.speed-in", "spindle_load": "<your pin>"}`.
`errors` carries only messages newer than the last frame the session saw.

## Versioning

The protocol version changes only when a message changes meaning or a field is removed; adding a
field or an op does not change it, and clients ignore what they do not know. A bridge speaks a
range (`protocol.min..max`); Studio sends every version it speaks and the highest shared one is
used. With no overlap the bridge says which side to update. `studio-bridge check-update` (and the
`update` doctor check) only tells you a newer bridge exists; nothing updates itself.

## Sources

Written from the LinuxCNC documentation, not from its code: `docs/src/config/python-interface.adoc`
(stat fields, command, error channel), `docs/src/config/ini-config.adoc` (INI sections and keys),
`docs/src/motion/kinematics.adoc` (trivkins coordinates, gantry joints),
`docs/src/hal/basic-hal.adoc` (net syntax). Failure history that shaped the rules: issues #5004
(queued MDI after E-stop), #3314 (home during homing), #4918 (G10 L2 P), #2908/#4096 (G92 after
abort), see `docs/prior-art/linuxcnc-failures.md`.
