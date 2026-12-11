#pragma once
#include <stdint.h>
enum { WIFI_SECOND_CHAN_NONE = 0 };
int esp_wifi_set_channel(uint8_t, int);
