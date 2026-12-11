/* PC test driver for rq_v2x_core.h (used by tests/test_v2x_core_c.py with vectors signed by the Python side).
 * Vector file, one command per line:
 *   KEY <130 hex chars>             public key (65 bytes, uncompressed)
 *   <local_ms> <EXPECTED> <hex>     feed one frame at that local time; EXPECTED = OK_HAZARD, BAD_SIG, ...
 *   RESET                           simulated reboot
 *   FLOOR <n>                       the beacon floor read back from flash after the reboot
 */
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include "rq_v2x_core.h"

static std::vector<uint8_t> unhex(const char *s) {
    std::vector<uint8_t> b;
    for (; s[0] && s[1]; s += 2) { unsigned x; if (sscanf(s, "%2x", &x) != 1) break; b.push_back((uint8_t)x); }
    return b;
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: %s vectors.txt\n", argv[0]); return 2; }
    FILE *f = fopen(argv[1], "r");
    if (!f) { perror(argv[1]); return 2; }
    static rq_v2x_t v;
    std::vector<uint8_t> key;
    char line[4096];
    int n = 0, bad = 0, lineno = 0;
    while (fgets(line, sizeof line, f)) {
        lineno++;
        line[strcspn(line, "\r\n")] = 0;
        if (!line[0]) continue;
        if (!strncmp(line, "KEY ", 4)) {
            key = unhex(line + 4);
            if (key.size() != 65 || rq_v2x_init(&v, key.data()) != 0) { printf("line %d: bad key\n", lineno); return 1; }
            continue;
        }
        if (!strcmp(line, "RESET")) { rq_v2x_reset(&v); continue; }
        if (!strncmp(line, "FLOOR ", 6)) { rq_v2x_set_floor(&v, (uint32_t)strtoul(line + 6, nullptr, 10)); continue; }
        char exp[32] = {0}, hex[2048] = {0};
        unsigned long local = 0;
        int k = sscanf(line, "%lu %31s %2047s", &local, exp, hex);
        if (k < 2) { printf("line %d: cannot parse\n", lineno); return 1; }
        std::vector<uint8_t> frame = unhex(hex);
        rq_v2x_hazard_t h;
        rq_v2x_result_t r = rq_v2x_handle(&v, frame.data(), frame.size(), (uint32_t)local, &h);
        n++;
        if (strcmp(RQ_V2X_RESULT_NAME[r], exp) != 0) { printf("line %d: expected %s, got %s\n", lineno, exp, RQ_V2X_RESULT_NAME[r]); bad++; }
    }
    fclose(f);
    if (bad) { printf("%d of %d frames wrong\n", bad, n); return 1; }
    printf("all %d frames as expected\n", n);
    return 0;
}
