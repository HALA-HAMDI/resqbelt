#pragma once
#include "Arduino.h"
enum { WIFI_STA = 1 }; enum { WIFI_IF_STA = 0 };
struct WiFiCls { void mode(int); void disconnect(); std::string macAddress(); };
extern WiFiCls WiFi;
