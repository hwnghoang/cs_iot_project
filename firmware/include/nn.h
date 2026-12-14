// Feature extraction + small neural network (int8 weights). No Arduino
// dependency, so test_host/parity.cpp can check it against ai/features.py.
#pragma once
#include <math.h>
#include "model.h"

#define WINDOW 10  // samples; 10 x 2 s = 20 s. Must equal WINDOW in ai/features.py

// features: last T, last H, change of T, change of H, std of T, std of H
inline void extractFeatures(const float* t, const float* h, float* f) {
  float mt = 0, mh = 0, vt = 0, vh = 0;
  for (int i = 0; i < WINDOW; i++) { mt += t[i]; mh += h[i]; }
  mt /= WINDOW; mh /= WINDOW;
  for (int i = 0; i < WINDOW; i++) {
    vt += (t[i] - mt) * (t[i] - mt);
    vh += (h[i] - mh) * (h[i] - mh);
  }
  f[0] = t[WINDOW - 1];
  f[1] = h[WINDOW - 1];
  f[2] = t[WINDOW - 1] - t[0];
  f[3] = h[WINDOW - 1] - h[0];
  f[4] = sqrtf(vt / WINDOW);
  f[5] = sqrtf(vh / WINDOW);
}

// Returns the class index and writes its softmax probability to conf.
inline int classify(const float* f, float* conf) {
  float a[N_HIDDEN], z[N_CLASSES];
  for (int i = 0; i < N_HIDDEN; i++) {
    float s = 0;
    for (int j = 0; j < N_FEATURES; j++)
      s += W1[i * N_FEATURES + j] * ((f[j] - F_MEAN[j]) / F_STD[j]);
    s = s * W1_SCALE + BIAS1[i];
    a[i] = s > 0 ? s : 0;  // ReLU
  }
  int best = 0;
  for (int i = 0; i < N_CLASSES; i++) {
    float s = 0;
    for (int j = 0; j < N_HIDDEN; j++) s += W2[i * N_HIDDEN + j] * a[j];
    z[i] = s * W2_SCALE + BIAS2[i];
    if (z[i] > z[best]) best = i;
  }
  float sum = 0;
  for (int i = 0; i < N_CLASSES; i++) sum += expf(z[i] - z[best]);
  *conf = 1.0f / sum;
  return best;
}
