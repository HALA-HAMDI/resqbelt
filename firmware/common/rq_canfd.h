/* CAN-FD helpers: DLC <-> length. */
#ifndef RQ_CANFD_H
#define RQ_CANFD_H
#include <stdint.h>
#include "protocol.h"
#include "rq_secoc.h"

static inline uint8_t rq_len_to_dlc(uint8_t len) {
    static const uint8_t lim[7] = {12, 16, 20, 24, 32, 48, 64};
    if (len <= 8) return len;
    for (uint8_t i = 0; i < 7; i++) if (len <= lim[i]) return (uint8_t)(9 + i);
    return 15;
}
static inline uint8_t rq_dlc_to_len(uint8_t dlc) {
    static const uint8_t t[16] = {0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64};
    return t[dlc & 15];
}
/* rq_msg_len(id) is generated in protocol.h */
#endif
