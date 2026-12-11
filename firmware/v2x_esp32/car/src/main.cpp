/* ResQBelt V2X NEARBY CAR (ESP32 DevKit V1): receives the signed hazard warning over ESP-NOW and warns its driver.
 *
 * Every frame is checked by rq_v2x_core.h (ECDSA P-256 signature with the vehicle's PUBLIC key from keys/rq_keys.h,
 * signed clock beacon, freshness <= 2 s, sequence number): a forged, modified, old or replayed warning is rejected.
 * The car holds no secret: stealing it does not let anyone send warnings.
 *
 * Outputs (all optional, the serial monitor always shows everything):
 *   red LED    GPIO26 -> 220 Ohm -> LED -> GND   blinks while a warning is active
 *   green LED  GPIO27 -> 220 Ohm -> LED -> GND   on = signed clock beacons received (V2X link alive)
 *   buzzer     GPIO25 (I/O of an active buzzer module, HIGH = beep)   beeps for the first 5 s of a warning
 *   OLED       SH1106 1.3" I2C at 0x3C: SDA GPIO21, SCK GPIO22, VCC 3V3
 *   blue on-board LED (GPIO2) flashes on every accepted frame
 */
#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <Preferences.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SH110X.h>
#include "protocol.h"
#include "rq_keys.h"
#include "rq_v2x_core.h"

#ifndef RQ_V2X_CHANNEL
#define RQ_V2X_CHANNEL 1
#endif
static const int PIN_RED = 26, PIN_GREEN = 27, PIN_BUZZER = 25, PIN_BLUE = 2, PIN_SDA = 21, PIN_SCL = 22;
static const uint32_t BUZZ_MS = 5000, LINK_MS = 3000;

struct Frame { uint16_t len; uint8_t data[250]; };
static QueueHandle_t rxq;
static volatile uint32_t rx_dropped;

static rq_v2x_t v2x;
static Preferences prefs;
static Adafruit_SH1106G oled(128, 64, &Wire, -1);
static bool oled_ok;

static uint32_t counts[RQ_V2X_NRESULTS];
static bool warning;                    /* a warning is active */
static rq_v2x_hazard_t last;            /* the last accepted warning */
static uint32_t warn_since, warn_until, last_ok_ms, last_draw, last_stats, last_reject_log, rejects_unlogged;

/* ESP-NOW receive callback runs in the Wi-Fi task: copy only, the (slow) signature check is done in loop(). */
static void on_recv(const uint8_t *, const uint8_t *data, int len) {
    if (len <= 0 || len > (int)sizeof(((Frame *)0)->data)) { rx_dropped++; return; }
    Frame f; f.len = (uint16_t)len; memcpy(f.data, data, (size_t)len);
    if (xQueueSend(rxq, &f, 0) != pdTRUE) rx_dropped++;            /* queue full (flood): drop, never block the radio */
}

static const char *event_name(uint8_t e) {
    return e == RQ_HAZARD_MEDICAL_STOP ? "MEDICAL STOP" : e == RQ_HAZARD_STOPPED_VEHICLE ? "STOPPED VEHICLE" : e == RQ_HAZARD_CANCEL ? "CANCEL" : "?";
}

static uint32_t rejected() {
    uint32_t n = 0;
    for (int i = RQ_V2X_BAD_LEN; i < RQ_V2X_NRESULTS; i++) n += counts[i];
    return n;
}

static void handle(const Frame &f) {
    uint32_t now = millis();
    rq_v2x_hazard_t h;
    rq_v2x_result_t r = rq_v2x_handle(&v2x, f.data, f.len, now, &h);
    counts[r]++;
    if (r == RQ_V2X_OK_BEACON) {
        if (v2x.floor_changed) { prefs.putUInt("floor", v2x.floor); prefs.putUInt("fv", 1); v2x.floor_changed = 0; }
        last_ok_ms = now;
        return;
    }
    if (r == RQ_V2X_OK_HAZARD) {
        last_ok_ms = now;
        if (h.event_type == RQ_HAZARD_CANCEL) {
            if (warning) Serial.printf("V2X: CANCEL from station %u (seq %u) - warning cleared\n", (unsigned)h.station_id, (unsigned)h.seq);
            warning = false;
            return;
        }
        if (!warning) {
            warn_since = now;
            Serial.printf("V2X: !!! %s from station %u: vehicle ahead stopping, %.1f km/h, age %d ms, signature OK\n",
                          event_name(h.event_type), (unsigned)h.station_id, h.speed_kmh_x10 / 10.0, (int)h.age_ms);
        }
        warning = true; last = h;
        warn_until = now + (uint32_t)(h.ttl_s ? h.ttl_s : 10) * 1000u;
        return;
    }
    /* rejected: log at most 2 lines per second, then a summary */
    if (now - last_reject_log >= 500) {
        if (rejects_unlogged) Serial.printf("V2X: (%u more rejected frames)\n", (unsigned)rejects_unlogged);
        rejects_unlogged = 0; last_reject_log = now;
        Serial.printf("V2X: REJECTED frame (%u bytes): %s\n", (unsigned)f.len, RQ_V2X_RESULT_NAME[r]);
    } else rejects_unlogged++;
}

static void draw(uint32_t now) {
    if (!oled_ok) return;
    oled.clearDisplay();
    oled.setTextColor(SH110X_WHITE);
    bool link = last_ok_ms && now - last_ok_ms < LINK_MS;
    if (warning) {
        bool on = (now / 400) % 2;
        if (on) { oled.fillRect(0, 0, 128, 20, SH110X_WHITE); oled.setTextColor(SH110X_BLACK); }
        oled.setTextSize(2); oled.setCursor(10, 3); oled.print("!! DANGER");
        oled.setTextColor(SH110X_WHITE); oled.setTextSize(1);
        oled.setCursor(0, 24); oled.print(last.event_type == RQ_HAZARD_MEDICAL_STOP ? "Medical emergency in" : "Stopped vehicle");
        oled.setCursor(0, 34); oled.print(last.event_type == RQ_HAZARD_MEDICAL_STOP ? "the vehicle ahead" : "ahead");
        oled.setCursor(0, 44);
        if (last.speed_kmh_x10 >= 5) oled.printf("slowing down: %u km/h", (unsigned)((last.speed_kmh_x10 + 5) / 10));
        else oled.print("STOPPED on shoulder");
        oled.setCursor(0, 56); oled.printf("signed OK  st %u", (unsigned)last.station_id);
    } else {
        oled.setTextSize(1); oled.setCursor(0, 0); oled.print("ResQBelt V2X receiver");
        oled.setTextSize(2); oled.setCursor(4, 20); oled.print("ROAD CLEAR");
        oled.setTextSize(1); oled.setCursor(0, 44);
        oled.print(link ? "V2X link OK (signed)" : rq_v2x_time_ok(&v2x, now) ? "V2X link: waiting..." : "V2X: no signed clock");
        oled.setCursor(0, 56); oled.printf("ok %u  rejected %u", (unsigned)(counts[RQ_V2X_OK_HAZARD] + counts[RQ_V2X_OK_BEACON]), (unsigned)rejected());
    }
    oled.display();
}

void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("\nResQBelt V2X nearby car - checks every warning (ECDSA P-256 + signed clock + freshness + sequence)");
    pinMode(PIN_RED, OUTPUT); pinMode(PIN_GREEN, OUTPUT); pinMode(PIN_BUZZER, OUTPUT); pinMode(PIN_BLUE, OUTPUT);
    digitalWrite(PIN_BUZZER, LOW);

    int k = rq_v2x_init(&v2x, RQ_V2X_PUBKEY);
    if (k != 0) Serial.printf("V2X: ERROR public key not valid (%d) - copy the keys folder and rebuild\n", k);
    prefs.begin("rqv2x", false);
    if (prefs.getUInt("fv", 0)) {
        rq_v2x_set_floor(&v2x, prefs.getUInt("floor", 0));
        Serial.printf("V2X: beacon floor from flash = %u (older beacons are refused)\n", (unsigned)v2x.floor);
    }

    Wire.begin(PIN_SDA, PIN_SCL, 400000);
    oled_ok = oled.begin(0x3C, true);
    Serial.println(oled_ok ? "OLED found" : "OLED not found (optional) - serial monitor only");

    rxq = xQueueCreate(8, sizeof(Frame));
    WiFi.mode(WIFI_STA); WiFi.disconnect();
    esp_wifi_set_channel(RQ_V2X_CHANNEL, WIFI_SECOND_CHAN_NONE);
    if (esp_now_init() != ESP_OK) { for (;;) { Serial.println("V2X: ERROR ESP-NOW init failed"); delay(1000); } }
    esp_now_register_recv_cb(on_recv);
    Serial.printf("V2X: listening on channel %d, MAC %s\n", RQ_V2X_CHANNEL, WiFi.macAddress().c_str());
}

void loop() {
    Frame f;
    uint32_t now = millis();
    while (xQueueReceive(rxq, &f, 0) == pdTRUE) {
        handle(f);
        digitalWrite(PIN_BLUE, HIGH);
    }
    now = millis();
    if (warning && (int32_t)(now - warn_until) > 0) {
        warning = false;
        Serial.println("V2X: warning expired (no new warning within its time to live)");
    }
    bool link = last_ok_ms && now - last_ok_ms < LINK_MS;
    digitalWrite(PIN_GREEN, link ? HIGH : LOW);
    digitalWrite(PIN_RED, warning && (now / 250) % 2 ? HIGH : LOW);
    bool buzz = warning && now - warn_since < BUZZ_MS && (now / 250) % 2 == 0 && (now % 500) < 120;
    digitalWrite(PIN_BUZZER, buzz ? HIGH : LOW);
    if (now - last_ok_ms > 60) digitalWrite(PIN_BLUE, LOW);
    if (now - last_draw >= 200) { last_draw = now; draw(now); }
    if (now - last_stats >= 5000) {
        last_stats = now;
        Serial.printf("V2X: %s | clock %s | ok beacons %u warnings %u | rejected: sig %u replay %u stale %u old-beacon %u no-clock %u len/type %u | dropped %u\n",
                      warning ? "WARNING ACTIVE" : "road clear", rq_v2x_time_ok(&v2x, now) ? "OK" : "none",
                      (unsigned)counts[RQ_V2X_OK_BEACON], (unsigned)counts[RQ_V2X_OK_HAZARD], (unsigned)counts[RQ_V2X_BAD_SIG],
                      (unsigned)counts[RQ_V2X_REPLAY], (unsigned)counts[RQ_V2X_STALE], (unsigned)counts[RQ_V2X_BEACON_OLD],
                      (unsigned)counts[RQ_V2X_NO_TIME], (unsigned)(counts[RQ_V2X_BAD_LEN] + counts[RQ_V2X_BAD_TYPE]), (unsigned)rx_dropped);
    }
    delay(5);
}
