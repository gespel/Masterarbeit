/* Netz und Messschleife aus experiments/rpc_dpa_bench/device/kernel.c (nn_thread).
 * a[0] = Inferenzen, a[1] = Seed, a[2..3] = Klassenzähler, a[4..5] = rdcycle vor und nach der Schleife */
#include <dpaintrin.h>
#include <stdint.h>
#define NN_IN		10
#define NN_H1		16
#define NN_H2		16
#define NN_H3		8
#define NN_OUT		1
#define NN_SHIFT	7
#define NN_ITERS	10000
static uint32_t xorshift32(uint32_t *s) {
	uint32_t x = *s;
	x ^= x << 13;
	x ^= x >> 17;
	x ^= x << 5;
	return *s = x;
}

static void fill_rand(int8_t *buf, int n, uint32_t *seed) {
	for (int i = 0; i < n; i++)
		buf[i] = (int8_t)(xorshift32(seed) & 0xFF);
}

/* out = act(W * in + b); W is [rows][cols], row-major */
static void layer(const int8_t *in, const int8_t *w, const int32_t *b, int8_t *out, int rows, int cols, int relu) {
	for (int r = 0; r < rows; r++) {
		int32_t acc = b[r];
		for (int c = 0; c < cols; c++)
			acc += (int32_t)w[r * cols + c] * (int32_t)in[c];
		acc >>= NN_SHIFT;
		if (relu && acc < 0)
			acc = 0;
		if (acc > 127)
			acc = 127;
		if (acc < -128)
			acc = -128;
		out[r] = (int8_t)acc;
	}
}

void nn(uint64_t *a){
	uint64_t iters=a[0];
	int8_t w1[NN_H1 * NN_IN], w2[NN_H2 * NN_H1], w3[NN_H2 * NN_H3], w4[NN_OUT * NN_H3];
	int32_t b1[NN_H1] = {0}, b2[NN_H2] = {0}, b3[NN_H3]= {0}, b4[NN_OUT] = {0};
	int8_t x[NN_IN], h1[NN_H1], h2[NN_H2], h3[NN_H3], y[NN_OUT];
	uint32_t seed = (uint32_t)a[1];
	fill_rand(w1, sizeof(w1), &seed); fill_rand(w2, sizeof(w2), &seed);
	fill_rand(w3, sizeof(w3), &seed); fill_rand(w4, sizeof(w4), &seed);
	uint64_t class_count[2] = {0};
	a[4] = __dpa_thread_cycles();
	for (uint64_t it = 0; it < iters; it++) {
		fill_rand(x, NN_IN, &seed);
		layer(x, w1, b1, h1, NN_H1, NN_IN, 1);
		layer(h1, w2, b2, h2, NN_H2, NN_H1, 1);
		layer(h2, w3, b3, h3, NN_H3, NN_H2, 1);
		layer(h3, w4, b4, y, NN_OUT, NN_H3, 0);
		class_count[y[0] > 0]++;
	}
	a[5] = __dpa_thread_cycles();
	a[2]=class_count[0]; a[3]=class_count[1];
}
