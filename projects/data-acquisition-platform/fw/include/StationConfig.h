#pragma once

#if __has_include("data_acquisition_secrets.h")
#include "data_acquisition_secrets.h"
#endif

#ifndef WEATHER_WIFI_SSID
#define WEATHER_WIFI_SSID ""
#endif

#ifndef WEATHER_WIFI_PASSWORD
#define WEATHER_WIFI_PASSWORD ""
#endif

#ifndef ACQUISITION_PAIRING_TOKEN
#define ACQUISITION_PAIRING_TOKEN ""
#endif

#ifndef WEATHER_INGESTION_BASE_URL
#define WEATHER_INGESTION_BASE_URL "http://weather-station.local:8765"
#endif

#ifndef WEATHER_AM2302_PIN
#define WEATHER_AM2302_PIN 4
#endif
