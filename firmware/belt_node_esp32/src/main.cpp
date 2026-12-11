/* ResQBelt — belt node firmware (ESP32 DevKit V1).
 *
 * Samples the AD8232 ECG at 250 Hz and the MPU9250 IMU at 100 Hz, packs 100 ms of data into one packet
 * (layout and units: shared/protocol.yaml -> ble), encrypts it with AES-128-GCM and sends it as a BLE notification.
 *
 *   packet = header(10 B, clear, authenticated)  ver u8 | node_id u8 | seq u32 | t_ms u32
 *          + ciphertext(171 B)                    ecg[25] i16 | imu[10][6] i16 | flags u8
 *          + tag(16 B)
 *   nonce  = node_id | seq (LE) | 7 zero bytes     -> seq must never repeat with the same key:
 *            seq = (boot counter << 20) | packet number, the boot counter is kept in flash.
 *
 * Wiring: hardware/step2_belt_wiring.md.  SAFETY: when electrodes are on a person, power the board from a power bank
 * only, never from a laptop that is plugged into the mains.  This is a prototype, not a medical device.
 *
 * Serial monitor (115200): status every second. Type 'p' + Enter to toggle ECG plotting (Serial Plotter), 's' = status. */
#include <Arduino.h>
#include <Wire.h>
#include <Preferences.h>
#include <NimBLEDevice.h>
#include "esp_timer.h"
#include "mbedtls/gcm.h"
#include "protocol.h"
#include "rq_keys.h"

/* Step 3 - fake-belt attack: "pio run -e attacker -t upload" builds the SAME firmware with a key that is NOT the real
 * belt key (the attacker does not know it). Same name "ResQBelt-01", same packets: the laptop must reject every packet
 * (AES-GCM tag fails), drop the connection and ignore this device. Flash the normal build again afterwards. */
#ifdef RQ_ATTACKER_FAKE_KEY
static const uint8_t BELT_KEY[16] = {0xA7, 0x7A, 0xC4, 0xE2, 0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88, 0x99, 0xAA, 0xBB};
#else
#define BELT_KEY RQ_BELT_KEY
#endif

/* ---------------- pins ---------------- */
static const int PIN_ECG = 34;       /* AD8232 OUTPUT -> GPIO34 (ADC1_CH6, input only; ADC1 works while BLE runs) */
static const int PIN_LO_PLUS = 32;   /* AD8232 LO+  -> high when the electrode is off */
static const int PIN_LO_MINUS = 33;  /* AD8232 LO-  */
static const int PIN_SDA = 21, PIN_SCL = 22;
static const int PIN_LED = 2;        /* on-board blue LED: blinks = advertising, on = connected */
static const uint8_t MPU_ADDR = 0x68;

static const uint8_t NODE_ID = RQ_NODEID_BELT;
static const uint32_t TICK_US = 2000;                 /* 500 Hz base tick */
static const unsigned ECG_DIV = 2, IMU_DIV = 5;       /* 250 Hz ECG, 100 Hz IMU */
static const unsigned TICKS_PER_PACKET = 50;          /* 100 ms */

/* ---------------- packet ---------------- */
static const size_t HDR_LEN = 10;
static const size_t BODY_LEN = RQ_BLE_ECG_PER_PACKET * 2 + RQ_BLE_IMU_PER_PACKET * 6 * 2 + 1;   /* 171 */
static const size_t PKT_LEN = HDR_LEN + BODY_LEN + 16;                                          /* 197 */
struct Packet { uint8_t b[PKT_LEN]; };

static QueueHandle_t q_packets;
static TaskHandle_t sampler_task;
static mbedtls_gcm_context gcm;
static Preferences prefs;

static NimBLECharacteristic *chr;
static volatile bool connected = false, subscribed = false;
static volatile uint16_t peer_mtu = 23;

/* stats (reset every second) */
static volatile uint32_t st_packets, st_notify_fail, st_queue_full, st_imu_err, st_late;
static volatile int16_t last_ecg; static volatile float last_acc_g;
static volatile bool plot_mode = false;

static uint32_t boot_counter, pkt_number;
static bool imu_ok = false;

/* ================================================================ MPU9250 (raw registers, no library) */
static bool mpu_write(uint8_t reg, uint8_t v) {
    Wire.beginTransmission(MPU_ADDR); Wire.write(reg); Wire.write(v);
    return Wire.endTransmission() == 0;
}
static bool mpu_read(uint8_t reg, uint8_t *buf, size_t n) {
    Wire.beginTransmission(MPU_ADDR); Wire.write(reg);
    if (Wire.endTransmission(false) != 0) return false;
    if (Wire.requestFrom((int)MPU_ADDR, (int)n) != (int)n) return false;
    for (size_t i = 0; i < n; i++) buf[i] = Wire.read();
    return true;
}
static bool mpu_init() {
    uint8_t who = 0;
    if (!mpu_read(0x75, &who, 1)) return false;
    /* 0x71 MPU9250, 0x73 MPU9255, 0x70 MPU6500 (many "MPU9250" boards), 0x68 MPU6050 */
    if (who != 0x71 && who != 0x73 && who != 0x70 && who != 0x68) { Serial.printf("IMU: unexpected WHO_AM_I 0x%02X\n", who); return false; }
    mpu_write(0x6B, 0x80); delay(100);               /* reset */
    bool ok = mpu_write(0x6B, 0x01)                   /* clock = PLL */
           && mpu_write(0x6C, 0x00)                   /* accel + gyro on */
           && mpu_write(0x1A, 0x03)                   /* gyro DLPF 41 Hz */
           && mpu_write(0x19, 0x09)                   /* sample rate 1 kHz / (1+9) = 100 Hz */
           && mpu_write(0x1B, 0x08)                   /* gyro +/-500 dps  -> 65.5 LSB/dps  (protocol.yaml) */
           && mpu_write(0x1C, 0x08)                   /* accel +/-4 g     -> 8192 LSB/g    (protocol.yaml) */
           && mpu_write(0x1D, 0x03);                  /* accel DLPF 41 Hz */
    Serial.printf("IMU: WHO_AM_I 0x%02X, init %s\n", who, ok ? "ok" : "FAILED");
    return ok;
}
static bool mpu_sample(int16_t out[6]) {
    uint8_t r[14];
    if (!mpu_read(0x3B, r, 14)) return false;
    out[0] = (int16_t)(r[0] << 8 | r[1]);  out[1] = (int16_t)(r[2] << 8 | r[3]);  out[2] = (int16_t)(r[4] << 8 | r[5]);
    out[3] = (int16_t)(r[8] << 8 | r[9]);  out[4] = (int16_t)(r[10] << 8 | r[11]); out[5] = (int16_t)(r[12] << 8 | r[13]);
    return true;                                       /* r[6..7] = temperature, not sent */
}

/* ================================================================ sequence number that never repeats */
static uint32_t next_seq() {
    if (pkt_number >= (1u << 20)) {                    /* after ~29 h of streaming: start a new "boot" epoch */
        boot_counter++; prefs.putUInt("boot", boot_counter); pkt_number = 0;
    }
    return ((boot_counter & 0xFFFu) << 20) | pkt_number++;
}

/* ================================================================ sampling task: 500 Hz tick from a hardware timer */
static void IRAM_ATTR on_tick(void *) {
    BaseType_t hp = pdFALSE;
    vTaskNotifyGiveFromISR(sampler_task, &hp);
    if (hp) { portYIELD_FROM_ISR(); }
}

static void put16(uint8_t *p, int16_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)((uint16_t)v >> 8); }
static void put32(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }

static void sampler(void *) {
    int16_t ecg[RQ_BLE_ECG_PER_PACKET], imu[RQ_BLE_IMU_PER_PACKET][6];
    unsigned tick = 0, ne = 0, ni = 0;
    uint8_t flags = 0;
    uint32_t t_first = millis(), last_imu_retry = 0;
    for (;;) {
        if (ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(20)) == 0) continue;
        if (tick == 0) { t_first = millis(); flags = 0; ne = ni = 0; }

        if (tick % ECG_DIV == 0 && ne < RQ_BLE_ECG_PER_PACKET) {
            int16_t v = (int16_t)analogRead(PIN_ECG);
            ecg[ne++] = v; last_ecg = v;
            if (digitalRead(PIN_LO_PLUS) || digitalRead(PIN_LO_MINUS)) flags |= RQ_BLE_FLAG_LEADS_OFF;
            if (plot_mode) Serial.printf("ecg:%d\n", v);
        }
        if (tick % IMU_DIV == 0 && ni < RQ_BLE_IMU_PER_PACKET) {
            if (imu_ok && mpu_sample(imu[ni])) {
                last_acc_g = sqrtf((float)imu[ni][0] * imu[ni][0] + (float)imu[ni][1] * imu[ni][1] + (float)imu[ni][2] * imu[ni][2]) / RQ_IMU_ACCEL_LSB_PER_G;
            } else {
                memset(imu[ni], 0, sizeof imu[ni]); flags |= RQ_BLE_FLAG_IMU_ERROR; st_imu_err++;
                if (millis() - last_imu_retry > 1000) { last_imu_retry = millis(); imu_ok = mpu_init(); }
            }
            ni++;
        }
        if (++tick < TICKS_PER_PACKET) continue;
        tick = 0;

        /* ---- build + encrypt the packet ---- */
        Packet pk;
        uint32_t seq = next_seq();
        uint8_t *h = pk.b;
        h[0] = RQ_PROTOCOL_VERSION; h[1] = NODE_ID; put32(h + 2, seq); put32(h + 6, t_first);
        uint8_t body[BODY_LEN], *p = body;
        for (unsigned i = 0; i < RQ_BLE_ECG_PER_PACKET; i++, p += 2) put16(p, ecg[i]);
        for (unsigned i = 0; i < RQ_BLE_IMU_PER_PACKET; i++) for (unsigned k = 0; k < 6; k++, p += 2) put16(p, imu[i][k]);
        *p = flags;
        uint8_t iv[12] = {0};
        iv[0] = NODE_ID; put32(iv + 1, seq);
        if (mbedtls_gcm_crypt_and_tag(&gcm, MBEDTLS_GCM_ENCRYPT, BODY_LEN, iv, sizeof iv, h, HDR_LEN,
                                      body, pk.b + HDR_LEN, 16, pk.b + HDR_LEN + BODY_LEN) != 0) continue;
        if (xQueueSend(q_packets, &pk, 0) != pdTRUE) st_queue_full++;      /* BLE too slow: drop, never block sampling */
        st_packets++;
    }
}

/* ================================================================ BLE */
class ServerCb : public NimBLEServerCallbacks {
    void onConnect(NimBLEServer *, NimBLEConnInfo &info) override {
        connected = true; peer_mtu = info.getMTU();
        Serial.printf("BLE: connected (%s), MTU %u\n", info.getAddress().toString().c_str(), (unsigned)peer_mtu);
    }
    void onDisconnect(NimBLEServer *, NimBLEConnInfo &, int reason) override {
        connected = false; subscribed = false; peer_mtu = 23;
        Serial.printf("BLE: disconnected (reason %d), advertising again\n", reason);
        NimBLEDevice::startAdvertising();
    }
    void onMTUChange(uint16_t mtu, NimBLEConnInfo &) override { peer_mtu = mtu; Serial.printf("BLE: MTU %u\n", mtu); }
};
class ChrCb : public NimBLECharacteristicCallbacks {
    void onSubscribe(NimBLECharacteristic *, NimBLEConnInfo &info, uint16_t sub) override {
        subscribed = (sub & 1) != 0; peer_mtu = info.getMTU();
        Serial.printf("BLE: notifications %s\n", subscribed ? "ON" : "OFF");
    }
};

static void ble_init() {
    NimBLEDevice::init("ResQBelt-01");
    NimBLEDevice::setMTU(247);                         /* one packet (197 B) per notification needs MTU >= 200 */
    NimBLEDevice::setPower(9);
    NimBLEServer *srv = NimBLEDevice::createServer();
    srv->setCallbacks(new ServerCb());
    NimBLEService *svc = srv->createService(RQ_BLE_SERVICE_UUID);
    chr = svc->createCharacteristic(RQ_BLE_NOTIFY_UUID, NIMBLE_PROPERTY::NOTIFY | NIMBLE_PROPERTY::READ);
    chr->setCallbacks(new ChrCb());
    svc->start();
    NimBLEAdvertising *adv = NimBLEDevice::getAdvertising();
    adv->setName("ResQBelt-01");
    adv->addServiceUUID(RQ_BLE_SERVICE_UUID);
    adv->enableScanResponse(true);
    NimBLEDevice::startAdvertising();
}

/* ================================================================ setup / loop */
void setup() {
    Serial.begin(115200);
    delay(200);
    Serial.println("\nResQBelt belt node - prototype, NOT a medical device. Electrodes on a person: power bank only.");
    pinMode(PIN_LO_PLUS, INPUT); pinMode(PIN_LO_MINUS, INPUT); pinMode(PIN_LED, OUTPUT);
    analogReadResolution(12);
    analogSetPinAttenuation(PIN_ECG, ADC_11db);        /* 0..~3.1 V -> 0..4095 (protocol.yaml: raw counts, baseline ~2048) */

    prefs.begin("rqbelt", false);
    boot_counter = prefs.getUInt("boot", 0) + 1;
#ifdef RQ_BOOT_MIN
    /* A NEW belt board with the SAME key starts its boot counter above the old board's, so a (key, nonce) pair is never
     * used twice (AES-GCM nonce reuse would leak data). Set in platformio.ini; the old board must not be a belt again. */
    if (boot_counter < (uint32_t)(RQ_BOOT_MIN)) boot_counter = (uint32_t)(RQ_BOOT_MIN);
#endif
    prefs.putUInt("boot", boot_counter);
    if (boot_counter >= 4000) Serial.println("WARNING: boot counter near its limit - run tools/make_keys.py --force and reflash all nodes");
    Serial.printf("boot #%u\n", boot_counter);

    Wire.begin(PIN_SDA, PIN_SCL, 400000);
    imu_ok = mpu_init();

    mbedtls_gcm_init(&gcm);
    mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, BELT_KEY, 128);
#ifdef RQ_ATTACKER_FAKE_KEY
    Serial.println("*** ATTACKER BUILD: fake belt with a WRONG key (step 3 demo). Reflash the normal build after the test. ***");
#endif

    q_packets = xQueueCreate(8, sizeof(Packet));
    ble_init();

    xTaskCreatePinnedToCore(sampler, "sampler", 6144, nullptr, configMAX_PRIORITIES - 2, &sampler_task, 1);
    const esp_timer_create_args_t targs = {.callback = on_tick, .arg = nullptr, .dispatch_method = ESP_TIMER_TASK, .name = "tick", .skip_unhandled_events = false};
    esp_timer_handle_t timer;
    esp_timer_create(&targs, &timer);
    esp_timer_start_periodic(timer, TICK_US);
}

void loop() {
    Packet pk;
    while (xQueueReceive(q_packets, &pk, pdMS_TO_TICKS(5)) == pdTRUE) {
        if (connected && subscribed) {
            if (peer_mtu < PKT_LEN + 3) { st_notify_fail++; continue; }          /* would be truncated: receiver needs MTU >= 200 */
            if (!chr->notify(pk.b, PKT_LEN)) st_notify_fail++;
        }
    }

    while (Serial.available()) {
        int c = Serial.read();
        if (c == 'p') plot_mode = !plot_mode;
        if (c == 's') plot_mode = false;
    }

    static uint32_t t_status;
    digitalWrite(PIN_LED, connected ? HIGH : ((millis() / 500) % 2));
    if (!plot_mode && millis() - t_status >= 1000) {
        t_status = millis();
        Serial.printf("pk/s %u | BLE %s mtu %u%s | notify_fail %u q_full %u | leads %s | IMU %s err %u | ecg raw %d | |acc| %.2f g\n",
                      (unsigned)st_packets, connected ? (subscribed ? "streaming" : "connected") : "advertising", (unsigned)peer_mtu,
                      (connected && peer_mtu < PKT_LEN + 3) ? " (TOO SMALL)" : "", (unsigned)st_notify_fail, (unsigned)st_queue_full,
                      (digitalRead(PIN_LO_PLUS) || digitalRead(PIN_LO_MINUS)) ? "OFF" : "on", imu_ok ? "ok" : "ERROR", (unsigned)st_imu_err,
                      (int)last_ecg, last_acc_g);
        st_packets = st_notify_fail = st_queue_full = st_imu_err = 0;
    }
}
