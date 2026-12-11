/* Laptop <-> FRDM #2 serial framing (compatible with common/usb_link.py):
 * COBS(frame) + 0x00, frame = [type u8][can_id u16 LE][len u8][data...][crc16-ccitt u16 LE] */
#ifndef RQ_LINK_H
#define RQ_LINK_H
#include <stdint.h>
#include <stddef.h>

#define RQ_LINK_MAX_DATA 64u
#define RQ_LINK_MAX_WIRE (RQ_LINK_MAX_DATA + 6u + 3u + 1u)

uint16_t rq_crc16_ccitt(const uint8_t *d, size_t n);
size_t rq_cobs_encode(const uint8_t *in, size_t n, uint8_t *out);           /* out >= n + n/254 + 1 */
int rq_cobs_decode(const uint8_t *in, size_t n, uint8_t *out, size_t *outn); /* 0 ok, -1 error */

/* Build one wire frame (COBS + trailing 0x00). Returns wire length. */
size_t rq_link_encode(uint8_t type, uint16_t can_id, const uint8_t *data, uint8_t len, uint8_t *wire);

typedef struct {
    uint8_t buf[RQ_LINK_MAX_WIRE];
    size_t n;
    uint32_t errors;
} rq_link_rx_t;

/* Feed one received byte. Returns 1 when a valid frame was decoded into type/can_id/data/len. */
int rq_link_feed(rq_link_rx_t *rx, uint8_t byte, uint8_t *type, uint16_t *can_id, uint8_t *data, uint8_t *len);
#endif
