"""Retrain the water-heater draw-prediction NN from home.db history.

Pure-stdlib (sqlite3/json/math), so the identical code runs on the Pi
(32-bit ARM, no ML packages). Same pipeline as the original manual
training:

  data     : samples(device_id="water_heater", metric="tempC"),
             last TRAIN_DAYS days
  buckets  : 15 min (900 s), epoch-aligned
  features : 4 circular — sin/cos(2 pi dow/7), sin/cos(2 pi hour/24),
             dow = Monday=0 (the same convention the inference side,
             water_heater_weekly._DOW_NAMES / the ESP schedule, uses),
             hour = local fractional hour of the bucket start
  label    : 1 if tank temp dropped > DROP_MIN_C within the bucket
             (first sample - last sample), else 0
  model    : MLP [4,32,16,1], tanh hidden, sigmoid out, BCE + SGD,
             full data (no subsampling), chronological 85/15 split,
             early patience — see mlp.fit
  output   : overwrites ml/water_heater_nn.json (atomic replace)

Entry points:
  retrain(db_path, weights_path, days)   — foreground, returns summary
  start_retrain(source, days)            — background thread, singleton
  retrain_status()                       — {status, startedAt, lastRun, model}

CLI:  python3 -m ml.train_water_heater [--db P] [--weights P] [--days N]
"""

import argparse
import json
import math
import os
import sqlite3
import threading
import time

from . import mlp
from .water_heater_nn import nn_profile96

BUCKET_S = 900        # 15-min buckets
DROP_MIN_C = 1.0      # a draw = tank temp drops more than this per bucket
TRAIN_DAYS = 84       # 12 weeks of history (same window as weekly_profile)
VAL_FRAC = 0.15       # chronological train/val split (val = most recent)
SIZES = [4, 32, 16, 1]
SEED = 7
EPOCHS = 60
BATCH = 128
LR = 0.01
PATIENCE = 12

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_WEIGHTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "water_heater_nn.json")
_STATUS_FILE = os.path.join(_REPO_ROOT, "water_heater_nn_retrain.json")
_DEFAULT_DB = os.path.join(_REPO_ROOT, "home.db")


# ---------------------------------------------------------------------------
# dataset
# ---------------------------------------------------------------------------

def _feat(dow, hour):
    return [
        math.sin(2.0 * math.pi * dow / 7.0),
        math.cos(2.0 * math.pi * dow / 7.0),
        math.sin(2.0 * math.pi * hour / 24.0),
        math.cos(2.0 * math.pi * hour / 24.0),
    ]


def _pearson(a, b):
    n = len(a)
    if n < 3:
        return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    da = math.sqrt(sum((x - ma) ** 2 for x in a))
    db = math.sqrt(sum((y - mb) ** 2 for y in b))
    return num / (da * db) if da > 0 and db > 0 else 0.0


def build_dataset(points, now_ts=None, days=TRAIN_DAYS):
    """points: [(ts, value)] ascending -> (X, y, slots).

    slots[i] = h*4+q quarter-hour index of row i (for the pooled profile).
    Buckets with no samples are skipped (the original training did the
    same — 8241 rows out of 8242 slots)."""
    now_ts = int(now_ts or time.time())
    since = now_ts - days * 86400
    per = {}
    for ts, v in points:
        if ts < since:
            continue
        per.setdefault(ts // BUCKET_S, []).append(v)

    X, y, slots = [], [], []
    for b in range(since // BUCKET_S, now_ts // BUCKET_S + 1):
        vals = per.get(b)
        if not vals:
            continue
        yv = 1 if (vals[0] - vals[-1]) > DROP_MIN_C else 0
        lt = time.localtime(b * BUCKET_S)
        hour = lt.tm_hour + lt.tm_min / 60.0 + lt.tm_sec / 3600.0
        X.append(_feat(lt.tm_wday, hour))
        y.append(yv)
        slots.append(lt.tm_hour * 4 + int(round((hour - lt.tm_hour) * 4)))
    return X, y, slots


def retrain(db_path=_DEFAULT_DB, weights_path=_WEIGHTS_PATH,
            days=TRAIN_DAYS, verbose=False, on_progress=None):
    """Train on `days` of tempC history; atomically overwrite the weights.
    Returns a summary dict. Raises on hard failure (bad DB, too little
    data) — the caller decides how to surface that.

    on_progress(phase, pct, epoch, epochs): optional hook for the
    background runner to publish live progress. pct is 0..100: the data
    load takes the first 3%, training 3..100% by epoch (epochs=60 max,
    so an early stop lands below 100 — the run simply ends)."""
    t0 = time.time()
    if on_progress:
        on_progress("loading", 1.0, 0, EPOCHS)
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        points = conn.execute(
            "SELECT ts, value FROM samples "
            "WHERE device_id=? AND metric=? AND ts>=? ORDER BY ts",
            ("water_heater", "tempC",
             int(time.time()) - days * 86400),
        ).fetchall()
    finally:
        conn.close()

    X, y, slots = build_dataset(points, days=days)
    n_pos = sum(y)
    if len(X) < 400 or n_pos < 10:
        raise RuntimeError(
            f"not enough training data: {len(X)} buckets, {n_pos} draws")

    n_val = max(1, int(len(X) * VAL_FRAC))
    X_tr, y_tr, X_v, y_v = X[:-n_val], y[:-n_val], X[-n_val:], y[-n_val:]

    m = mlp.init_mlp(SIZES, seed=SEED)
    cb = None
    if on_progress:
        def cb(ep, total):
            on_progress("training", 3.0 + 97.0 * ep / total, ep, total)
    m = mlp.fit(m, X_tr, y_tr, batch=BATCH, lr=LR, epochs=EPOCHS,
                w_pos=1.0, val_X=X_v, val_y=y_v, patience=PATIENCE,
                seed=SEED, progress_cb=cb)
    val_bce = mlp.batch_loss(m, X_v, y_v, w_pos=1.0)

    # Learned pooled 96-slot profile vs the true pooled draw rate.
    learned = nn_profile96(m)
    true96 = [0.0] * 96
    for i, s in enumerate(slots):
        true96[s] += y[i]
    true96 = [v / 7.0 for v in true96]
    corr = _pearson(learned, true96)

    now = int(time.time())
    profile24 = [sum(learned[h * 4:(h + 1) * 4]) / 4.0 for h in range(24)]
    meta = {
        "granularity": "15min",
        "features": ["dowSin", "dowCos", "hourSin", "hourCos"],
        "profile24": [round(v, 5) for v in profile24],
        "profile96": [round(v, 5) for v in learned],
        "trainPos": n_pos,
        "nBuckets": len(X),
        "valBce": round(val_bce, 4),
        "corr96": round(corr, 3),
        "days": days,
        "seed": SEED,
        "trainedAt": now,
    }

    # Atomic replace so a crash mid-write can't corrupt the weights the
    # running app will load on restart.
    tmp = weights_path + ".tmp-retrain"
    with open(tmp, "w") as f:
        json.dump({"sizes": SIZES, "w": m["w"], "b": m["b"], "meta": meta}, f)
    os.replace(tmp, weights_path)

    result = {
        "ok": True,
        "seconds": round(time.time() - t0, 1),
        "days": days,
        "rows": len(X),
        "positives": n_pos,
        "trainRows": len(X_tr),
        "valRows": len(X_v),
        "valBce": round(val_bce, 4),
        "corr96": round(corr, 3),
        "epochs": EPOCHS,
        "trainedAt": now,
    }
    if verbose:
        print(f"retrained in {result['seconds']} s: {len(X)} buckets "
              f"({n_pos} draws) over {days} d — val BCE {val_bce:.4f}, "
              f"96-slot corr {corr:.3f}; wrote {weights_path}")
    return result


# ---------------------------------------------------------------------------
# background runner (shared by the dashboard button and the weekly cron)
# ---------------------------------------------------------------------------

_state_lock = threading.Lock()


def _read_status_file():
    try:
        with open(_STATUS_FILE) as f:
            st = json.load(f)
        # A "running" flag left behind by a dead process is stale.
        if st.get("status") == "running":
            st["status"] = "idle"
            st["error"] = st.get("error") or "previous run died (app restart?)"
        return st
    except (OSError, ValueError):
        return None


def _default_state():
    return {"status": "idle", "startedAt": None, "finishedAt": None,
            "error": None, "lastRun": None, "phase": None,
            "progress": None, "epoch": None, "epochs": None}


_state = _read_status_file() or _default_state()


def _write_status():
    try:
        tmp = _STATUS_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(_state, f)
        os.replace(tmp, _STATUS_FILE)
    except OSError as exc:
        print(f"[train_water_heater] status write failed: {exc}")


def _model_info():
    """Current weights' meta (the model the dashboard is serving)."""
    try:
        with open(_WEIGHTS_PATH) as f:
            m = json.load(f).get("meta", {})
        return {k: m.get(k) for k in
                ("trainedAt", "valBce", "corr96", "trainPos", "nBuckets",
                 "days", "seed")}
    except (OSError, ValueError):
        return {}


def _run_retrain(source, days):
    t0 = time.time()
    def on_progress(phase, pct, epoch, epochs):
        with _state_lock:
            _state.update(phase=phase, progress=round(pct, 1),
                          epoch=epoch, epochs=epochs)
        _write_status()
    try:
        res = retrain(_DEFAULT_DB, _WEIGHTS_PATH, days=days,
                      on_progress=on_progress)
        run = {"ts": int(time.time()), "ok": True, "source": source,
               "seconds": res["seconds"], "valBce": res["valBce"],
               "rows": res["rows"], "positives": res["positives"],
               "error": None}
        with _state_lock:
            _state.update(status="idle", finishedAt=int(time.time()),
                          error=None, lastRun=run, phase=None,
                          progress=None, epoch=None, epochs=None)
    except Exception as exc:
        with _state_lock:
            _state.update(status="idle", finishedAt=int(time.time()),
                          lastRun={"ts": int(time.time()), "ok": False,
                                   "source": source,
                                   "seconds": round(time.time() - t0, 1),
                                   "error": repr(exc)},
                          phase=None, progress=None, epoch=None,
                          epochs=None)
    _write_status()
    # Make ?basis=nn reflect the fresh weights right away (server keeps a
    # 30-min profile cache).
    try:
        import water_heater_weekly
        water_heater_weekly.invalidate_cache()
    except Exception:
        pass


def start_retrain(source="button", days=TRAIN_DAYS):
    """Start a background retrain. Returns (started, status_snapshot)."""
    with _state_lock:
        if _state.get("status") == "running":
            return False, dict(_state)
        _state.update(status="running", startedAt=int(time.time()),
                      finishedAt=None, error=None, phase="loading",
                      progress=0.0, epoch=0, epochs=EPOCHS)
    _write_status()
    threading.Thread(target=_run_retrain, args=(source, days),
                     daemon=True).start()
    return True, dict(_state)


def retrain_status():
    """Snapshot for the API/UI: run state + current model info."""
    with _state_lock:
        st = dict(_state)
    st["model"] = _model_info()
    return st


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default=_DEFAULT_DB)
    ap.add_argument("--weights", default=_WEIGHTS_PATH)
    ap.add_argument("--days", type=int, default=TRAIN_DAYS)
    args = ap.parse_args()
    res = retrain(args.db, args.weights, days=args.days, verbose=True)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
