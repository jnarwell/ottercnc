"""Measurement-chain calibration: what the C-tests learned, used by every later reading.

Saved per session (session/calibration.json) and as the latest known values
(../calibration/latest.json) so the next session starts from them.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

NOMINAL_UM_PER_DIV = 0.0005 * 25400  # 12.7 um: the dial's printed value, no cosine correction


@dataclass(frozen=True)
class Calibration:
    settle_s: float = 0.4  # after Idle, before frames count (latency + needle settling)
    n_frames: int = 5  # frames averaged per reading
    noise_div: float | None = None  # 1-sigma of one frame, in contact (C2)
    free_noise_div: float | None = None  # 1-sigma of one frame, tip free (C0)
    um_per_div: float = NOMINAL_UM_PER_DIV
    gain_source: str = "nominal 0.0005 in/div, no cosine correction"
    tick_residual_div: float | None = None
    tilt_ratio: float | None = None
    eye_offset_div: float | None = None  # reader minus eye, change between positions (C4)
    sources: tuple[str, ...] = ()

    def reading_sigma_div(self) -> float | None:
        """1-sigma of an averaged reading."""
        if self.noise_div is None:
            return None
        return self.noise_div / self.n_frames ** 0.5

    def update(self, source: str, **kw) -> "Calibration":
        return replace(self, sources=tuple(dict.fromkeys(self.sources + (source,))), **kw)

    def save(self, *paths: Path) -> None:
        for p in paths:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls, path: Path) -> "Calibration":
        if not path.is_file():
            return cls()
        d = json.loads(path.read_text())
        d["sources"] = tuple(d.get("sources", ()))
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)
