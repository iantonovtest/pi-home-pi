"""Learned water-heater demand model (pure-Python NN) + schedule derivation.

The model (water_heater_nn.json) is a tiny MLP trained on historic tank
temperature: for every 15-min (weekday, hour) bucket it predicts the
probability that a hot-water draw happened there (label = tank temp fell
> 1.0 C over the 15 min). Inference is a pure function of (weekday, hour)
— no database access — so it runs identically on the PC and the 32-bit Pi.

  nn_model()            -> (model, meta)          load weights
  nn_grid(model)        -> [[p]*24 for 7 dows]    hourly draw probability
  nn_profile96(model)   -> [p]*96                 pooled daily profile
  nn_schedule(model)    -> [[h, m, setpoint], x6] 6-slot ESP daily schedule

Setpoint policy matches water_heater_weekly.py: eco 45 C, boost 55 C,
heavy 60 C. Boosts start HEAT_LEAD min before the demand peak (heating
lead time) and run WINDOW_TAIL min past it.
"""
import json
import math
import os

from .mlp import load_model, predict_proba

_WEIGHTS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "water_heater_nn.json")

ECO = 45.0
BOOST = 55.0
HEAVY_BOOST = 60.0
HEAT_LEAD = 60          # min before the peak a boost must start
WINDOW_TAIL = 90        # min after the peak a boost stays active
BOOST_MIN_SEP = 120     # min between two boost starts
PEAK_BOOST = 0.024      # peak prob to count as a demand window at all
PEAK_HEAVY = 0.045      # peak prob -> 60 C, else 55 C


def nn_model(path=None):
    return load_model(path or _WEIGHTS)


def _feat(dow, hour):
    return [math.sin(2 * math.pi * dow / 7.0),
            math.cos(2 * math.pi * dow / 7.0),
            math.sin(2 * math.pi * hour / 24.0),
            math.cos(2 * math.pi * hour / 24.0)]


def nn_grid(model):
    """7x24 hourly draw probability (mean of the 4 quarter-hours)."""
    grid = [[0.0] * 24 for _ in range(7)]
    for dow in range(7):
        for slot in range(96):
            h = slot // 4
            hh = float(h) + (slot % 4) * 0.25
            grid[dow][h] += predict_proba(model, _feat(dow, hh)) / 4.0
    return grid


def nn_profile96(model):
    """Pooled (weekday-averaged) 96-slot daily predicted profile."""
    p = [0.0] * 96
    for dow in range(7):
        for slot in range(96):
            hh = float(slot // 4) + (slot % 4) * 0.25
            p[slot] += predict_proba(model, _feat(dow, hh))
    return [v / 7.0 for v in p]


def nn_schedule(model):
    """Derive the fixed 6-slot daily ESP schedule from the pooled profile.

    Returns [[hour, minute, setpoint], ...] with 00:00/45 eco first."""
    prof = nn_profile96(model)
    sm = [sum(prof[(i + k) % 96] for k in range(-2, 3)) / 6.0 for i in range(96)]
    peaks = []
    for i in range(96):
        if sm[i] >= sm[(i - 1) % 96] and sm[i] >= sm[(i + 1) % 96] \
                and sm[i] >= PEAK_BOOST:
            peaks.append((sm[i], i))
    peaks.sort(reverse=True)
    merged = []
    for v, i in peaks:
        if all(min(abs(i - j), 96 - abs(i - j)) >= 8 for _, j in merged):
            merged.append((v, i))
    merged.sort(key=lambda t: t[1])

    wins = []
    for v, i in merged:
        peak = i * 15
        start = (peak - HEAT_LEAD) % 1440
        end = (peak + WINDOW_TAIL) % 1440
        # Setpoint from the RAW peak (smoothing only locates the window).
        inten = max(prof[(i + k) % 96] for k in (-1, 0, 1))
        sp = HEAVY_BOOST if inten >= PEAK_HEAVY else BOOST
        if all(min(abs(start - w[0]), 1440 - abs(start - w[0])) >= BOOST_MIN_SEP
               for w in wins):
            wins.append((start, end, sp))
    wins.sort()

    slots = [[0, 0, ECO]]
    for start, end, sp in wins:
        if len(slots) >= 6:
            break
        slots.append([start // 60, start % 60, sp])
        if len(slots) < 6:
            slots.append([end // 60, end % 60, ECO])
    return slots


if __name__ == "__main__":
    m, meta = nn_model()
    print("layers", m["sizes"])
    prof = nn_profile96(m)
    print("pooled 96-slot profile (hourly):")
    for h in range(24):
        print(f"{h:02d}:00 {prof[4*h]:.4f} " + "#" * int(prof[4*h] * 900))
    print("derived 6-slot schedule:")
    for h, mn, sp in nn_schedule(m):
        print(f"  {h:02d}:{mn:02d} -> {sp:.0f}C")
