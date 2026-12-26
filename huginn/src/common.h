/* Shared host/DPA state and the flow hash, compiled for both sides. */
#ifndef COMMON_H
#define COMMON_H

#include <stdint.h>
#include "model.h"

#define LOG_Q_DEPTH    7
#define Q_MASK         ((1u << LOG_Q_DEPTH) - 1)
#define BUF_BSIZE      2048
#define ETH_HDR_LEN    14
#define IP_FRAG        6
#define IP_PROTO       9
#define IP_SRC         12
#define IP_DST         16
#define IP_FRAG_OFFSET 0x1fff
#define IPPROTO_TCP    6
#define IPPROTO_UDP    17
#define HASH_SEED      0x9e3779b9u
#define LOG_FLOW_ENTRIES 15 // per EU, every EU has its own table
#define FLOW_MASK      ((1u << LOG_FLOW_ENTRIES) - 1)
#define NUM_FLOW_GENERATIONS 4 // number of generations to keep in the flow table

#define FLOW_BUCKET_SIZE 8
#define NUM_PCKGS_BEFORE_CLASSIFICATION 8

#define LOG_MAL_RING   10 // malicious flow ring on the Arm, per EU
#define MAL_RING_SIZE  (1u << LOG_MAL_RING)
#define MAL_RING_MASK  (MAL_RING_SIZE - 1)
#define LOG_SQ_DEPTH   8 // slots in the SQ, its CQ and the staging ring, must be <= LOG_MAL_RING
#define SQ_DEPTH       (1u << LOG_SQ_DEPTH)
#define SQ_MASK        (SQ_DEPTH - 1)

#define NN_FEATURES 14
#define NN_THRESHOLD (1 << (NN_SHIFT - 1))

#define INPUT_FEATURE_SIZE 14

typedef enum FlowState {
	FLOW_STATE_NEW = 0,
	FLOW_STATE_KNOWN = 1,
	FLOW_STATE_SUSPICIOUS = 2,
	FLOW_STATE_INFERRED = 3,
} FlowState;

typedef enum InferenceType {
	BINARY_MLP = 0,
	RANDOM_FOREST = 1,
	AUTOENCODER = 2,
} InferenceType;

struct pkt_ctx {
	uint64_t cq_ring, cq_dbr, rq_dbr;
	uint64_t rx_bufs;
	uint64_t flows;
	uint64_t flow_generations[NUM_FLOW_GENERATIONS];
	uint32_t cq_num;
	uint32_t cq_ci;
	uint64_t count;
	uint64_t cycles;
	uint64_t collisions;
	uint64_t used;
	uint64_t inferred;
	uint64_t malicious;
	uint64_t sweep_index;
	uint32_t eu;
	uint32_t qp_num;
	uint64_t sq_ring;
	uint64_t sq_cq_ring;
	uint64_t sq_cq_dbr;
	uint32_t mal_pi; // flows sent to the Arm, flow n uses WQE n and CQE n
	uint32_t mal_ci; // flows confirmed by the NIC
	uint32_t mal_lkey;
	uint32_t mal_rkey;
	uint64_t mal_raddr;
	uint64_t mal_stage;
	uint64_t mal_dropped;
	uint64_t sq_errors;
	uint64_t expired;
	uint64_t handler_calls;
};

struct stats {
	uint64_t count;
	uint64_t cycles;
	uint64_t used;
	uint64_t collisions;
	uint64_t inferred;
	uint64_t malicious;
	uint64_t mal_dropped;
	uint64_t sq_errors;
	uint64_t expired;
	uint64_t handler_calls;
	uint64_t dpa_time;
};

struct five_tuple {
	uint32_t src_ip, dst_ip;
	uint16_t src_port, dst_port;
	uint8_t  proto;
	uint8_t rst;
	uint8_t psh;
	uint8_t fin;
	uint8_t urg;
};

struct flow {
	struct five_tuple t;
	uint32_t hash;
	FlowState state;

	uint32_t total_bytes;
	uint32_t total_pkts;
	uint32_t iat_min;
	uint32_t iat_max;
	uint32_t iat_sum;
	uint32_t last_seen;
	uint32_t rst_count;
	uint32_t psh_count;
	uint32_t fin_count;
	uint32_t urg_count;

	uint16_t pkt_min;
	uint16_t pkt_max;
	uint32_t packets_since_last_inference;
	uint16_t suspicion_score;
};

struct malicious_flow_record {
	struct flow f;
	int16_t score;
	uint16_t eu;
	uint32_t ts;
	uint32_t seq;
};

static inline int32_t f_raw(uint32_t v) {
	return v > INT32_MAX ? INT32_MAX : (int32_t)v;
}

static inline int16_t f_lin(uint32_t v, unsigned shift) {
	return v > ((uint32_t)INT16_MAX >> shift) ? INT16_MAX : (int16_t)(v << shift);
}

static inline int16_t f_log2(uint32_t v) {
	if (v <= 1) {
		return 0;
	}
	unsigned lz = __builtin_clz(v);
	uint32_t frac = (v << (lz + 1)) >> 22;
	return (int16_t)(((31 - lz) << 10) | frac);
}

static void extract_features_rf(const struct flow *f, int32_t in[INPUT_FEATURE_SIZE]) {
	uint32_t n = f->total_pkts;

	in[0]  = f_raw(n);
	in[1]  = f->t.src_port;
	in[2]  = f->t.dst_port;
	in[3]  = f_raw(f->total_bytes / n);
	in[4]  = f->pkt_min;
	in[5]  = f->pkt_max;
	in[6]  = f_raw(f->total_bytes);
	in[7]  = f_raw(f->iat_min);
	in[8]  = f_raw(f->iat_max);
	in[9]  = f_raw(n > 1 ? f->iat_sum / (n - 1) : 0);
	in[10] = f_raw(f->rst_count);
	in[11] = f_raw(f->psh_count);
	in[12] = f_raw(f->fin_count);
	in[13] = f_raw(f->urg_count);
}

static void extract_features(const struct flow *f, int16_t in[NN_FEATURES]) {
	uint32_t n = f->total_pkts;
	uint32_t iat_mean = n > 1 ? f->iat_sum / (n - 1) : 0;

	in[0] = f_lin(n, 8);                   
	in[1] = f_lin(f->t.src_port >> 1, 0);   
	in[2] = f_lin(f->t.dst_port >> 1, 0);   
	in[3] = f_lin(f->total_bytes / n, 4);   
	in[4] = f_lin(f->pkt_min, 4);           
	in[5] = f_lin(f->pkt_max, 4);           
	in[6] = f_log2(f->total_bytes);        
	in[7] = f_log2(f->iat_min);             
	in[8] = f_log2(f->iat_max);             
	in[9] = f_log2(iat_mean);               
	in[10] = f_lin(f->rst_count, 8);          
	in[11] = f_lin(f->psh_count, 8);          
	in[12] = f_lin(f->fin_count, 8);       
	in[13] = f_lin(f->urg_count, 8);
}

// Bob Jenkins' lookup3 final mix as used by jhash_3words() in the Linux kernel.
static inline uint32_t rol32(uint32_t w, unsigned s)
{
	return (w << s) | (w >> ((-s) & 31));
}

static inline uint32_t jhash_3words(uint32_t a, uint32_t b, uint32_t c, uint32_t initval)
{
	initval += 0xdeadbeef + (3 << 2);
	a += initval;
	b += initval;
	c += initval;
	c ^= b; c -= rol32(b, 14);
	a ^= c; a -= rol32(c, 11);
	b ^= a; b -= rol32(a, 25);
	c ^= b; c -= rol32(b, 16);
	a ^= c; a -= rol32(c, 4);
	b ^= a; b -= rol32(a, 14);
	c ^= b; c -= rol32(b, 24);
	return c;
}

static inline uint32_t flow_hash(const struct five_tuple *t) {
	return jhash_3words(t->src_ip, t->dst_ip, ((uint32_t)t->src_port << 16) | t->dst_port, HASH_SEED ^ t->proto);
}

#endif /* COMMON_H */
