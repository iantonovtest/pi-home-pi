"""Tiny pure-Python MLP. No dependencies — runs on the 32-bit Pi as-is.
Architecture: tanh hidden layers, sigmoid output, binary cross-entropy.
SGD with momentum. Weights are plain nested lists -> JSON-serializable.
"""
import json
import math
import random


def sigmoid(z):
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def init_mlp(sizes, seed=7):
    rnd = random.Random(seed)
    w, b = [], []
    for a, n in zip(sizes, sizes[1:]):
        s = 1.0 / math.sqrt(a)
        w.append([[rnd.gauss(0.0, s) for _ in range(a)] for _ in range(n)])
        b.append([0.0] * n)
    return {"sizes": list(sizes), "w": w, "b": b}


def forward(m, x):
    """acts[0]=x, acts[-1]=output logits (pre-sigmoid)."""
    acts = [x]
    z = x
    for L in range(len(m["sizes"]) - 1):
        wL, bL = m["w"][L], m["b"][L]
        out = []
        for i in range(len(bL)):
            wi = wL[i]
            acc = bL[i]
            for j in range(len(z)):
                acc += wi[j] * z[j]
            out.append(acc)
        if L < len(m["sizes"]) - 2:
            z = [math.tanh(v) for v in out]
        else:
            z = out
        acts.append(z)
    return acts


def predict_proba(m, x):
    return sigmoid(forward(m, x)[-1][0])


def batch_loss(m, X, y, w_pos=1.0):
    tot = 0.0
    for x, lab in zip(X, y):
        p = predict_proba(m, x)
        p = max(1e-6, min(1.0 - 1e-6, p))
        wt = w_pos if lab == 1 else 1.0
        tot -= wt * (lab * math.log(p) + (1 - lab) * math.log(1.0 - p))
    return tot / max(1, len(X))


def _deep_w(w):
    return [[row[:] for row in layer] for layer in w]


def _deep_b(b):
    return [row[:] for row in b]


def fit(m, X, y, batch=128, lr=0.01, epochs=60, w_pos=1.0,
        val_X=None, val_y=None, patience=12, seed=7, verbose=False,
        progress_cb=None):
    rnd = random.Random(seed)
    n = len(X)
    nw = len(m["w"])
    v_w = [[[0.0] * len(m["w"][L][0]) for _ in m["w"][L]] for L in range(nw)]
    v_b = [[0.0] * len(m["b"][L]) for L in range(nw)]
    mu = 0.9
    best_val, best_w, best_b, bad = float("inf"), None, None, 0
    idx = list(range(n))
    for ep in range(epochs):
        rnd.shuffle(idx)
        if progress_cb:
            progress_cb(ep, epochs)
        for s in range(0, n, batch):
            bidx = idx[s:s + batch]
            gw = [[[0.0] * len(m["w"][L][0]) for _ in m["w"][L]] for L in range(nw)]
            gb = [[0.0] * len(m["b"][L]) for L in range(nw)]
            for k in bidx:
                x, lab = X[k], y[k]
                acts = forward(m, x)
                p = sigmoid(acts[-1][0])
                wt = w_pos if lab == 1 else 1.0
                err = (lab - p) * wt / len(bidx)
                # dL/dlogit = (y - p) * wt / batch  (sigmoid derivative folded in)
                delta = [err]
                for L in range(nw - 1, -1, -1):
                    aL = acts[L]          # input to this layer
                    zL = acts[L + 1]      # post-activation output
                    for i in range(len(m["w"][L])):
                        wrow = m["w"][L][i]
                        for j in range(len(aL)):
                            gw[L][i][j] += delta[i] * aL[j]
                        gb[L][i] += delta[i]
                    if L > 0:
                        up = [0.0] * len(aL)
                        for i in range(len(m["w"][L])):
                            wrow = m["w"][L][i]
                            for j in range(len(aL)):
                                up[j] += delta[i] * wrow[j]
                        delta = [up[j] * (1.0 - aL[j] * aL[j]) for j in range(len(aL))]
            for L in range(nw):
                for i in range(len(m["w"][L])):
                    wrow = m["w"][L][i]
                    vrow = v_w[L][i]
                    for j in range(len(wrow)):
                        vrow[j] = mu * vrow[j] + lr * gw[L][i][j]
                        wrow[j] += vrow[j]
                    vbi = v_b[L][i]
                    vbi = mu * vbi + lr * gb[L][i]
                    m["b"][L][i] = m["b"][L][i] + vbi
        if val_X:
            vl = batch_loss(m, val_X, val_y, w_pos)
            if verbose and (ep % 5 == 0 or ep == epochs - 1):
                tr = batch_loss(m, X, y, w_pos)
                print(f"  ep {ep:3d}  train {tr:.4f}  val {vl:.4f}")
            if vl < best_val - 1e-5:
                best_val, bad = vl, 0
                best_w, best_b = _deep_w(m["w"]), _deep_b(m["b"])
            else:
                bad += 1
                if bad >= patience:
                    break
    if best_w is not None:
        m["w"], m["b"] = best_w, best_b
    return m


def save_model(m, path, meta=None):
    blob = dict(m)
    blob["meta"] = meta or {}
    with open(path, "w") as f:
        json.dump(blob, f)


def load_model(path):
    with open(path) as f:
        blob = json.load(f)
    meta = blob.pop("meta", {})
    return blob, meta
