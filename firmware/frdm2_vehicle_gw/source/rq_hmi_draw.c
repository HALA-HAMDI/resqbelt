#include "rq_hmi_draw.h"
#include <string.h>
#include <stdio.h>
#include "protocol.h"
#include "rq_font5x7.h"

void rq_fb_clear(uint8_t fb[RQ_OLED_FB]) { memset(fb, 0, RQ_OLED_FB); }

void rq_fb_pixel(uint8_t fb[RQ_OLED_FB], int x, int y, bool on) {
    if (x < 0 || y < 0 || x >= RQ_OLED_W || y >= RQ_OLED_H) return;
    uint8_t *b = &fb[(y / 8) * RQ_OLED_W + x];
    if (on) *b |= (uint8_t)(1u << (y % 8)); else *b &= (uint8_t)~(1u << (y % 8));
}

void rq_fb_rect(uint8_t fb[RQ_OLED_FB], int x, int y, int w, int h, bool on) {
    for (int j = y; j < y + h; j++) for (int i = x; i < x + w; i++) rq_fb_pixel(fb, i, j, on);
}

static int glyph(uint8_t fb[RQ_OLED_FB], int x, int y, char c, int scale, bool on) {
    if (c >= 'a' && c <= 'z') c = (char)(c - 'a' + 'A');
    if (c < RQ_FONT_FIRST || c > RQ_FONT_LAST) c = '?';
    const uint8_t *g = rq_font5x7[c - RQ_FONT_FIRST];
    for (int col = 0; col < 5; col++)
        for (int row = 0; row < 7; row++)
            if (g[col] & (1u << row)) rq_fb_rect(fb, x + col * scale, y + row * scale, scale, scale, on);
    return 6 * scale;                                          /* 5 pixels + 1 space */
}

int rq_fb_text(uint8_t fb[RQ_OLED_FB], int x, int y, const char *s, int scale, bool on) {
    int x0 = x;
    while (*s) x += glyph(fb, x, y, *s++, scale, on);
    return x - x0;
}

int rq_fb_text_width(const char *s, int scale) { return (int)strlen(s) * 6 * scale - scale; }

void rq_fb_text_center(uint8_t fb[RQ_OLED_FB], int y, const char *s, int scale, bool on) {
    rq_fb_text(fb, (RQ_OLED_W - rq_fb_text_width(s, scale)) / 2, y, s, scale, on);
}

static const char *reason_text(uint8_t r) {
    switch (r) {
    case RQ_MRMREASON_MEDICAL_ALERT:    return "MEDICAL ALERT";
    case RQ_MRMREASON_UNRESPONSIVE:     return "DRIVER UNRESPONSIVE";
    case RQ_MRMREASON_NO_SIGNS_OF_LIFE: return "NO SIGNS OF LIFE";
    case RQ_MRMREASON_ECU_LOST:         return "MONITOR LOST";
    case RQ_MRMREASON_MANUAL:           return "MANUAL TEST";
    default:                            return "";
    }
}

/* One screen per situation. Big letters = scale 2 (12x16 per character, 10 per line) or 3 (speed). */
void rq_hmi_render(uint8_t fb[RQ_OLED_FB], const rq_hmi_view_t *v) {
    char t[32];
    rq_fb_clear(fb);
    if (!v->synced) {
        rq_fb_text_center(fb, 0, "RESQBELT", 2, true);
        rq_fb_text_center(fb, 28, "WAITING FOR", 1, true);
        rq_fb_text_center(fb, 40, "THE LAPTOP...", 1, true);
        return;
    }
    if (v->failsafe && v->phase < RQ_MRMPHASE_STOPPED) {
        rq_fb_rect(fb, 0, 0, RQ_OLED_W, 11, true);
        rq_fb_text_center(fb, 2, "SAFETY STOP", 1, false);
        rq_fb_text_center(fb, 16, "LINK LOST", 2, true);
        snprintf(t, sizeof t, "SPEED %u KM/H", (unsigned)(v->speed_x10 / 10u));
        rq_fb_text_center(fb, 40, t, 1, true);
        rq_fb_text_center(fb, 54, "HAZARD LIGHTS ON", 1, true);
        return;
    }
    switch (v->phase) {
    case RQ_MRMPHASE_WARN: {                                    /* white screen, black letters: hard to miss */
        rq_fb_rect(fb, 0, 0, RQ_OLED_W, RQ_OLED_H, true);
        rq_fb_text_center(fb, 1, reason_text(v->reason), 1, false);
        rq_fb_text_center(fb, 12, "ARE YOU", 2, false);
        rq_fb_text_center(fb, 30, "OK?", 2, false);
        uint32_t left = v->phase_ms < RQ_ALERT_MS ? RQ_ALERT_MS - v->phase_ms : 0u;
        int w = (int)((RQ_OLED_W - 8) * left / RQ_ALERT_MS);
        rq_fb_rect(fb, 4, 50, RQ_OLED_W - 8, 2, false);       /* countdown bar */
        rq_fb_rect(fb, 4, 49, w, 4, false);
        snprintf(t, sizeof t, "PRESS OK  %u.%uS", (unsigned)(left / 1000u), (unsigned)((left % 1000u) / 100u));
        rq_fb_text_center(fb, 56, t, 1, false);
        return;
    }
    case RQ_MRMPHASE_HAZARD:
    case RQ_MRMPHASE_DECEL:
        rq_fb_rect(fb, 0, 0, RQ_OLED_W, 11, true);
        rq_fb_text_center(fb, 2, reason_text(v->reason), 1, false);
        rq_fb_text_center(fb, 14, "EMERGENCY", 2, true);
        rq_fb_text_center(fb, 32, "SAFE STOP", 1, true);
        snprintf(t, sizeof t, "%u KM/H", (unsigned)(v->speed_x10 / 10u));
        rq_fb_text_center(fb, 44, t, 2, true);
        return;
    case RQ_MRMPHASE_STOPPED:
    case RQ_MRMPHASE_ECALL:
        rq_fb_rect(fb, 0, 0, RQ_OLED_W, 11, true);
        rq_fb_text_center(fb, 2, reason_text(v->reason), 1, false);
        rq_fb_text_center(fb, 14, v->phase == RQ_MRMPHASE_ECALL ? "ECALL SENT" : "STOPPED", 2, true);
        rq_fb_text_center(fb, 34, v->phase == RQ_MRMPHASE_ECALL ? "HELP IS ON THE WAY" : "CALLING FOR HELP...", 1, true);
        if (v->wheel_rpm != 0xFFFFu && v->wheel_rpm != 0u) {
            snprintf(t, sizeof t, "WHEELS STILL TURNING!");
            rq_fb_text_center(fb, 46, t, 1, true);
        } else {
            rq_fb_text_center(fb, 46, "CAR STOPPED", 1, true);
        }
        rq_fb_text_center(fb, 56, "SERVICE RESET NEEDED", 1, true);
        return;
    default: {                                                  /* NONE: normal driving */
        rq_fb_text(fb, 0, 0, "RESQBELT", 1, true);
        rq_fb_text(fb, RQ_OLED_W - rq_fb_text_width("DRIVING", 1), 0, "DRIVING", 1, true);
        rq_fb_rect(fb, 0, 9, RQ_OLED_W, 1, true);
        snprintf(t, sizeof t, "%u", (unsigned)(v->speed_x10 / 10u));
        int w = rq_fb_text_width(t, 3);
        rq_fb_text(fb, 64 - w / 2 - 12, 15, t, 3, true);
        rq_fb_text(fb, 64 + w / 2 - 6, 30, "KM/H", 1, true);
        snprintf(t, sizeof t, "SET %u", (unsigned)(v->set_x10 / 10u));
        rq_fb_text(fb, 0, 46, t, 1, true);
        if (v->wheel_rpm == 0xFFFFu) snprintf(t, sizeof t, "NO WHEEL SENSOR");
        else snprintf(t, sizeof t, "WHEEL %u RPM", (unsigned)v->wheel_rpm);
        rq_fb_text(fb, RQ_OLED_W - rq_fb_text_width(t, 1), 46, t, 1, true);
        rq_fb_text_center(fb, 56, "MONITORING DRIVER", 1, true);
        return;
    }
    }
}
