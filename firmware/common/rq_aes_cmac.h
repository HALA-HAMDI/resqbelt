/* AES-128 (encrypt only) + AES-CMAC (RFC 4493). Portable C99, no heap, no hardware dependency. */
#ifndef RQ_AES_CMAC_H
#define RQ_AES_CMAC_H
#include <stdint.h>
#include <stddef.h>

typedef struct { uint8_t rk[176]; } rq_aes128_t;

void rq_aes128_init(rq_aes128_t *ctx, const uint8_t key[16]);
void rq_aes128_encrypt(const rq_aes128_t *ctx, const uint8_t in[16], uint8_t out[16]);

typedef struct { rq_aes128_t aes; uint8_t k1[16], k2[16]; } rq_cmac_t;

void rq_cmac_init(rq_cmac_t *ctx, const uint8_t key[16]);
/* Full CMAC over a message given as up to 3 consecutive parts (any may be NULL/0). */
void rq_cmac3(const rq_cmac_t *ctx, const uint8_t *a, size_t na, const uint8_t *b, size_t nb,
              const uint8_t *c, size_t nc, uint8_t mac[16]);
#endif
