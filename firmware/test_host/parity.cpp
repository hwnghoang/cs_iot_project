// Reads lines of 2*WINDOW floats (T..., H...), prints "class conf".
// Run through: python -m ai.check_parity
#include <cstdio>
#include "../include/nn.h"
int main() {
  float t[WINDOW], h[WINDOW], f[N_FEATURES], c;
  while (true) {
    for (int i = 0; i < WINDOW; i++) if (scanf("%f", &t[i]) != 1) return 0;
    for (int i = 0; i < WINDOW; i++) if (scanf("%f", &h[i]) != 1) return 1;
    extractFeatures(t, h, f);
    int k = classify(f, &c);
    printf("%d %.5f\n", k, c);
  }
}
