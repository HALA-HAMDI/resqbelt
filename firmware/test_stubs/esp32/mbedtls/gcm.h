#pragma once
#include <stddef.h>
typedef struct { int x; } mbedtls_gcm_context;
#define MBEDTLS_GCM_ENCRYPT 1
#define MBEDTLS_CIPHER_ID_AES 2
void mbedtls_gcm_init(mbedtls_gcm_context *); int mbedtls_gcm_setkey(mbedtls_gcm_context *, int, const unsigned char *, unsigned);
int mbedtls_gcm_crypt_and_tag(mbedtls_gcm_context *, int, size_t, const unsigned char *, size_t, const unsigned char *, size_t,
                              const unsigned char *, unsigned char *, size_t, unsigned char *);
