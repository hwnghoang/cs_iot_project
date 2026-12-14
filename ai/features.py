"""Window features. Must stay identical to firmware/include/nn.h."""
import numpy as np

WINDOW = 10  # samples at 2 s each
LABELS = ["normal", "heating", "cooling", "humid"]


def extract(t, h):
    t, h = np.asarray(t, float), np.asarray(h, float)
    return np.array([t[-1], h[-1], t[-1] - t[0], h[-1] - h[0], t.std(), h.std()])
