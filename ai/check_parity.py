"""Check that the C++ model gives the same answer as Python. Run on the Pi (needs g++).

    python -m ai.check_parity
"""
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from ai.features import WINDOW, extract

ROOT = Path(__file__).resolve().parent.parent
N = 500  # random windows to compare


def read_header(path=ROOT / "firmware/include/model.h"):
    txt = path.read_text()
    if "MODEL_TRAINED 1" not in txt:
        raise SystemExit("model.h is still the placeholder; run python -m ai.train first")

    def arr(name):
        body = re.search(rf"\b{name}\[[^=]*= \{{(.*?)\}};", txt).group(1)
        return np.array([float(x.strip().rstrip("f")) for x in body.split(",")])

    def scalar(name):
        return float(re.search(rf"\b{name} = (.*?)f;", txt).group(1))

    b1, b2 = arr("BIAS1"), arr("BIAS2")
    return (arr("F_MEAN"), arr("F_STD"), arr("W1").reshape(len(b1), -1) * scalar("W1_SCALE"), b1,
            arr("W2").reshape(len(b2), -1) * scalar("W2_SCALE"), b2)


def predict(model, t, h):
    mean, std, W1, b1, W2, b2 = model
    z = W2 @ np.maximum(0, W1 @ ((extract(t, h) - mean) / std) + b1) + b2
    p = np.exp(z - z.max())
    return int(z.argmax()), float(p.max() / p.sum())


def main():
    model = read_header()
    rng = np.random.default_rng(1)
    T = 28 + np.cumsum(rng.normal(0, 0.4, (N, WINDOW)), 1)
    H = 60 + np.cumsum(rng.normal(0, 1.5, (N, WINDOW)), 1)
    with tempfile.TemporaryDirectory() as d:
        exe = Path(d) / "parity"
        subprocess.run(["g++", "-O2", str(ROOT / "firmware/test_host/parity.cpp"), "-o", str(exe)], check=True)
        text = "\n".join(" ".join(f"{x:.6f}" for x in np.r_[t, h]) for t, h in zip(T, H))
        out = subprocess.run([str(exe)], input=text, capture_output=True, text=True, check=True).stdout
    bad = 0
    for line, t, h in zip(out.splitlines(), T, H, strict=True):
        k, c = line.split()
        pk, pc = predict(model, t, h)
        bad += int(k) != pk or abs(float(c) - pc) > 1e-2
    print(f"{N - bad}/{N} windows match")
    raise SystemExit(bool(bad))


if __name__ == "__main__":
    main()
