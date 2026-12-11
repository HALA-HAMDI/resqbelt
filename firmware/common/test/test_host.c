/* Host unit test for the portable firmware code: gcc -I firmware/common -I shared/generated ... */
#include <stdio.h>
#include <string.h>
#include "rq_aes_cmac.h"
#include "rq_secoc.h"
#include "rq_link.h"

static int fails = 0;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

static void hex(const char *s, uint8_t *o) { for (size_t i = 0; s[2 * i]; i++) sscanf(s + 2 * i, "%2hhx", &o[i]); }

int main(void) {
    /* RFC 4493 test vectors */
    uint8_t key[16], msg[64], exp[16], mac[16];
    hex("2b7e151628aed2a6abf7158809cf4f3c", key);
    hex("6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710", msg);
    rq_cmac_t c; rq_cmac_init(&c, key);
    hex("bb1d6929e95937287fa37d129b756746", exp); rq_cmac3(&c, NULL, 0, NULL, 0, NULL, 0, mac); CHECK(!memcmp(mac, exp, 16));
    hex("070a16b46b4d4144f79bdd9dd04a287c", exp); rq_cmac3(&c, msg, 16, NULL, 0, NULL, 0, mac); CHECK(!memcmp(mac, exp, 16));
    hex("dfa66747de9ae63030ca32611497c827", exp); rq_cmac3(&c, msg, 10, msg + 10, 20, msg + 30, 10, mac); CHECK(!memcmp(mac, exp, 16));
    hex("51f0bebf7e3b9d92fc49741779363cfe", exp); rq_cmac3(&c, msg, 64, NULL, 0, NULL, 0, mac); CHECK(!memcmp(mac, exp, 16));

    /* SecOC round trip + attacks */
    rq_secoc_t tx, rx; rq_secoc_init(&tx, key, 100); rq_secoc_init(&rx, key, 100);
    uint8_t p[3] = {1, 2, 3}, f[32], f2[32]; size_t pl;
    size_t n = rq_secoc_protect(&tx, 0x050, p, 3, 1000, f);
    CHECK(n == 19 && rq_secoc_verify(&rx, 0x050, f, n, 1010, &pl) == RQ_SECOC_OK && pl == 3);
    CHECK(rq_secoc_verify(&rx, 0x050, f, n, 1020, &pl) == RQ_SECOC_REPLAY);
    memcpy(f2, f, n); f2[0] ^= 1; CHECK(rq_secoc_verify(&rx, 0x050, f2, n, 1020, &pl) == RQ_SECOC_BAD_MAC);
    n = rq_secoc_protect(&tx, 0x050, p, 3, 2000, f); CHECK(rq_secoc_verify(&rx, 0x050, f, n, 2101, &pl) == RQ_SECOC_LATE);
    n = rq_secoc_protect(&tx, 0x050, p, 3, 2200, f); CHECK(rq_secoc_verify(&rx, 0x050, f, n, 2210, &pl) == RQ_SECOC_OK);

    /* serial framing */
    uint8_t d[5] = {0, 1, 0, 2, 0}, w[RQ_LINK_MAX_WIRE], t, dd[64], len; uint16_t id; rq_link_rx_t lr = {0};
    size_t wn = rq_link_encode(1, 0x123, d, 5, w); int got = 0;
    for (size_t i = 0; i < wn; i++) got += rq_link_feed(&lr, w[i], &t, &id, dd, &len);
    CHECK(got == 1 && t == 1 && id == 0x123 && len == 5 && !memcmp(dd, d, 5));
    w[2] ^= 0x40; got = 0; for (size_t i = 0; i < wn; i++) got += rq_link_feed(&lr, w[i], &t, &id, dd, &len);
    CHECK(got == 0 && lr.errors == 1);

    printf(fails ? "%d FAILED\n" : "all C host tests passed\n", fails);
    return fails != 0;
}
