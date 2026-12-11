/* ResQBelt FRDM #2 - in-car screen content (128x64 OLED). Portable C: no hardware here, so the same code is compiled on
 * the PC (tools/oled_preview.py) to draw every screen as a picture and to test it. */
#ifndef RQ_HMI_DRAW_H
#define RQ_HMI_DRAW_H
#include <stdint.h>
#include <stdbool.h>

#define RQ_OLED_W 128
#define RQ_OLED_H 64
#define RQ_OLED_FB (RQ_OLED_W * RQ_OLED_H / 8)     /* 1024 bytes: 8 pages of 128 columns, bit 0 = top pixel of a page */

typedef struct {
    uint8_t  phase;        /* RQ_MRMPHASE_* from FRDM #1 */
    uint8_t  reason;       /* RQ_MRMREASON_* */
    uint16_t speed_x10;    /* car speed (km/h x10) */
    uint16_t set_x10;      /* speed asked by the driver (DRIVE_CMD) */
    uint16_t wheel_rpm;    /* measured by the LM393 sensor (0xFFFF = no sensor) */
    uint32_t phase_ms;     /* time spent in the current phase */
    bool     synced;       /* laptop time sync received */
    bool     failsafe;     /* FRDM #2 stopping on its own (no drive command / supervisor lost) */
    bool     laptop;       /* drive commands are arriving (the simulator is running) */
} rq_hmi_view_t;

void rq_hmi_render(uint8_t fb[RQ_OLED_FB], const rq_hmi_view_t *v);

/* drawing helpers (also used by the tests) */
void rq_fb_clear(uint8_t fb[RQ_OLED_FB]);
void rq_fb_pixel(uint8_t fb[RQ_OLED_FB], int x, int y, bool on);
int  rq_fb_text(uint8_t fb[RQ_OLED_FB], int x, int y, const char *s, int scale, bool on);   /* returns the width drawn */
int  rq_fb_text_width(const char *s, int scale);
void rq_fb_text_center(uint8_t fb[RQ_OLED_FB], int y, const char *s, int scale, bool on);
void rq_fb_rect(uint8_t fb[RQ_OLED_FB], int x, int y, int w, int h, bool on);
#endif
