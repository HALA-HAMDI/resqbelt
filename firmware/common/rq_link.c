#include "rq_link.h"
#include <string.h>

uint16_t rq_crc16_ccitt(const uint8_t *d, size_t n) {
    uint16_t crc = 0xFFFF;
    while (n--) {
        crc ^= (uint16_t)(*d++ << 8);
        for (int i = 0; i < 8; i++) crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
    return crc;
}

size_t rq_cobs_encode(const uint8_t *in, size_t n, uint8_t *out) {
    size_t code_i = 0, o = 1; uint8_t code = 1;
    for (size_t i = 0; i < n; i++) {
        if (in[i] == 0) { out[code_i] = code; code_i = o++; code = 1; }
        else {
            out[o++] = in[i]; code++;
            if (code == 0xFF) { out[code_i] = code; code_i = o++; code = 1; }
        }
    }
    out[code_i] = code;
    return o;
}

int rq_cobs_decode(const uint8_t *in, size_t n, uint8_t *out, size_t *outn) {
    size_t i = 0, o = 0;
    while (i < n) {
        uint8_t code = in[i];
        if (code == 0 || i + code > n) return -1;
        for (uint8_t k = 1; k < code; k++) out[o++] = in[i + k];
        i += code;
        if (code < 0xFF && i < n) out[o++] = 0;
    }
    *outn = o;
    return 0;
}

size_t rq_link_encode(uint8_t type, uint16_t can_id, const uint8_t *data, uint8_t len, uint8_t *wire) {
    uint8_t f[RQ_LINK_MAX_DATA + 6];
    if (len > RQ_LINK_MAX_DATA) len = RQ_LINK_MAX_DATA;
    f[0] = type; f[1] = (uint8_t)can_id; f[2] = (uint8_t)(can_id >> 8); f[3] = len;
    memcpy(&f[4], data, len);
    uint16_t crc = rq_crc16_ccitt(f, (size_t)len + 4);
    f[4 + len] = (uint8_t)crc; f[5 + len] = (uint8_t)(crc >> 8);
    size_t w = rq_cobs_encode(f, (size_t)len + 6, wire);
    wire[w++] = 0;
    return w;
}

int rq_link_feed(rq_link_rx_t *rx, uint8_t byte, uint8_t *type, uint16_t *can_id, uint8_t *data, uint8_t *len) {
    if (byte != 0) {
        if (rx->n < sizeof rx->buf) rx->buf[rx->n++] = byte; else { rx->n = 0; rx->errors++; }
        return 0;
    }
    if (rx->n == 0) return 0;
    uint8_t f[RQ_LINK_MAX_WIRE]; size_t fn;
    int bad = rq_cobs_decode(rx->buf, rx->n, f, &fn);
    rx->n = 0;
    if (bad || fn < 6 || f[3] != fn - 6) { rx->errors++; return 0; }
    uint16_t crc = (uint16_t)(f[fn - 2] | (f[fn - 1] << 8));
    if (crc != rq_crc16_ccitt(f, fn - 2)) { rx->errors++; return 0; }
    *type = f[0]; *can_id = (uint16_t)(f[1] | (f[2] << 8)); *len = f[3];
    memcpy(data, &f[4], f[3]);
    return 1;
}
