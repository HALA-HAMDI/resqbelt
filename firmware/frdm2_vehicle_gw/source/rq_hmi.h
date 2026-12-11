/* ResQBelt FRDM #2 - in-car HMI (step 6b): OLED screen, buzzer, voice messages (MP3 module), real wheel speed (LM393).
 *
 * Wiring (see hardware/step6b_wiring.md):
 *   OLED 1.3" I2C   SDA -> J2 pin 18 (P0_16)   SCL -> J2 pin 20 (P0_17)   VCC -> 3.3 V   GND
 *   active buzzer   I/O -> J2 pin 12 (D13, P2_12)                         VCC -> 3.3 V   GND
 *   MP3 module      RX  <- 1 kOhm <- J1 pin 4 (D1, P2_10 = LPUART2 TX)    VCC -> 5 V     GND   speaker on SPK1/SPK2
 *                   TX  -> 1 kOhm -> J1 pin 2 (D0, P2_11 = LPUART2 RX)    (answers of the module: diagnostics)
 *   LM393 sensor    D0  -> J4 pin 4 (A1, P2_5)                            VCC -> 3.3 V   GND
 * Every part is optional: whatever is missing is simply not used (the car works without the HMI). */
#ifndef RQ_HMI_H
#define RQ_HMI_H
#include <stdint.h>
#include <stdbool.h>
#include "rq_hmi_draw.h"

/* ---- settings you may have to change ---- */
#ifndef HMI_BUZZER_ACTIVE_LOW
#define HMI_BUZZER_ACTIVE_LOW 0   /* 0 = beeps when I/O is HIGH (the team's module); if it beeps all the time, set 1 */
#endif
#ifndef HMI_OLED_COL_OFFSET
#define HMI_OLED_COL_OFFSET 2     /* 1.3" OLED = SH1106 (offset 2). If the picture is shifted by 2 pixels: set 0 (SSD1306) */
#endif
#ifndef HMI_OLED_FLIP
#define HMI_OLED_FLIP 0           /* 1 = turn the picture upside down */
#endif
#ifndef HMI_WHEEL_SLOTS
#define HMI_WHEEL_SLOTS 20        /* holes in the encoder disc */
#endif
#ifndef HMI_MP3_VOLUME
#define HMI_MP3_VOLUME 20         /* 0..30 (more = more USB current: stay <= 20 on laptop power) */
#endif

/* voice messages = files on the microSD card: folder MP3, names 0001.mp3 ... (tools/make_voice.py) */
enum { HMI_SND_ARE_YOU_OK = 1, HMI_SND_EMERGENCY_STOP = 2, HMI_SND_ECALL = 3, HMI_SND_THANK_YOU = 4,
       HMI_SND_LINK_LOST = 5, HMI_SND_RESET = 6, HMI_SND_READY = 7 };

typedef void (*hmi_log_fn)(const char *msg);

void     hmi_init(hmi_log_fn log);
void     hmi_update(rq_hmi_view_t *v);   /* call every 10 ms; sets v->phase_ms and v->wheel_rpm itself */
uint16_t hmi_wheel_rpm(void);            /* measured wheel speed, 0xFFFF = no pulse seen yet while driving (no sensor) */
bool     hmi_oled_found(void);
void     hmi_play(uint8_t track);
void     hmi_poll(void);                 /* call in every main-loop pass: reads the MP3 module's answers */
#endif
