/* ResQBelt V2X GATEWAY (ESP32 DevKit, plugged into the laptop by USB): turns a serial line into an ESP-NOW broadcast.
 *   laptop -> gateway:   "TX <hex bytes>\n"   (one frame, max 250 bytes)    "PING\n"
 *   gateway -> laptop:   "GW: ..." status lines
 * The gateway holds NO key: the laptop signs everything. A stolen gateway cannot forge a warning.
 */
#include <Arduino.h>
#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>

#ifndef RQ_V2X_CHANNEL
#define RQ_V2X_CHANNEL 1
#endif

static const uint8_t BCAST[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
static volatile uint32_t n_sent = 0, n_fail = 0;
static uint32_t n_lines = 0, last_stats = 0;
static char line[640];
static size_t len = 0;

static void on_sent(const uint8_t *, esp_now_send_status_t st) { if (st == ESP_NOW_SEND_SUCCESS) n_sent++; else n_fail++; }

static int hexval(char c) { if (c >= '0' && c <= '9') return c - '0'; if (c >= 'a' && c <= 'f') return c - 'a' + 10; if (c >= 'A' && c <= 'F') return c - 'A' + 10; return -1; }

static void status(const char *what) {
    Serial.printf("GW: %s sent %u failed %u lines %u\n", what, n_sent, n_fail, n_lines);
}

static void handle_line(const char *s) {
    if (strcmp(s, "PING") == 0) { status("pong"); return; }
    if (strncmp(s, "TX ", 3) != 0) return;
    s += 3;
    uint8_t buf[250]; size_t n = 0;
    while (s[0] && s[1]) {
        int a = hexval(s[0]), b = hexval(s[1]);
        if (a < 0 || b < 0 || n >= sizeof buf) { Serial.println("GW: ERR bad hex line"); return; }
        buf[n++] = (uint8_t)(a * 16 + b); s += 2;
    }
    if (n == 0) { Serial.println("GW: ERR empty frame"); return; }
    n_lines++;
    esp_err_t e = esp_now_send(BCAST, buf, n);
    if (e != ESP_OK) { n_fail++; Serial.printf("GW: ERR esp_now_send %d\n", (int)e); }
}

void setup() {
    Serial.setRxBufferSize(2048);
    Serial.begin(115200);
    pinMode(2, OUTPUT);
    WiFi.mode(WIFI_STA); WiFi.disconnect();
    esp_wifi_set_channel(RQ_V2X_CHANNEL, WIFI_SECOND_CHAN_NONE);
    if (esp_now_init() != ESP_OK) { for (;;) { Serial.println("GW: ERR ESP-NOW init failed"); delay(1000); } }
    esp_now_register_send_cb(on_sent);
    esp_now_peer_info_t p = {};
    memcpy(p.peer_addr, BCAST, 6); p.channel = 0; p.ifidx = WIFI_IF_STA; p.encrypt = false;
    if (esp_now_add_peer(&p) != ESP_OK) Serial.println("GW: ERR cannot add the broadcast peer");
    Serial.printf("GW: ready, channel %d, MAC %s\n", RQ_V2X_CHANNEL, WiFi.macAddress().c_str());
}

void loop() {
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') { if (len) { line[len] = 0; handle_line(line); len = 0; digitalWrite(2, !digitalRead(2)); } }
        else if (len < sizeof line - 1) line[len++] = c;
        else len = 0;                                           /* overlong line: drop it */
    }
    if (millis() - last_stats >= 5000) { last_stats = millis(); status("stats"); }
}
