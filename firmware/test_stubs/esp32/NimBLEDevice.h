/* Signatures copied from NimBLE-Arduino 2.1-2.3 (src/NimBLEServer.h, NimBLECharacteristic.h, NimBLEDevice.h, NimBLEConnInfo.h). */
#pragma once
#include <stdint.h>
#include <string>
struct NimBLEAddress { std::string toString() const; };
struct NimBLEConnInfo { NimBLEAddress getAddress() const; uint16_t getMTU() const; };
class NimBLEServer;
class NimBLECharacteristic;
class NimBLEServerCallbacks { public: virtual ~NimBLEServerCallbacks() {}
  virtual void onConnect(NimBLEServer *pServer, NimBLEConnInfo &connInfo);
  virtual void onDisconnect(NimBLEServer *pServer, NimBLEConnInfo &connInfo, int reason);
  virtual void onMTUChange(uint16_t MTU, NimBLEConnInfo &connInfo); };
class NimBLECharacteristicCallbacks { public: virtual ~NimBLECharacteristicCallbacks() {}
  virtual void onSubscribe(NimBLECharacteristic *pCharacteristic, NimBLEConnInfo &connInfo, uint16_t subValue); };
namespace NIMBLE_PROPERTY { enum : uint32_t { READ = 2, WRITE = 8, NOTIFY = 16 }; }
class NimBLECharacteristic { public: void setCallbacks(NimBLECharacteristicCallbacks *); bool notify(const uint8_t *value, size_t length, uint16_t connHandle = 0xFFFF) const; };
class NimBLEService { public: NimBLECharacteristic *createCharacteristic(const char *uuid, uint32_t properties = 10, uint16_t max_len = 512); bool start(); };
class NimBLEServer { public: void setCallbacks(NimBLEServerCallbacks *pCallbacks, bool deleteCallbacks = true); NimBLEService *createService(const char *uuid); };
class NimBLEAdvertising { public: bool setName(const std::string &); bool addServiceUUID(const char *); void enableScanResponse(bool); };
struct NimBLEDevice { static bool init(const std::string &); static bool setMTU(uint16_t); static bool setPower(int8_t);
  static NimBLEServer *createServer(); static NimBLEAdvertising *getAdvertising(); static bool startAdvertising(uint32_t duration = 0); };
