#pragma once

#if __has_include("weather_station_secrets.h")
#include "weather_station_secrets.h"
#endif

#ifndef WEATHER_WIFI_SSID
#define WEATHER_WIFI_SSID ""
#endif

#ifndef WEATHER_WIFI_PASSWORD
#define WEATHER_WIFI_PASSWORD ""
#endif

#ifndef WEATHER_STATION_PAIRING_TOKEN
#define WEATHER_STATION_PAIRING_TOKEN ""
#endif

#ifndef WEATHER_INGESTION_BASE_URL
#define WEATHER_INGESTION_BASE_URL "http://weather-station.local:8765"
#endif

#ifndef WEATHER_AM2302_PIN
#define WEATHER_AM2302_PIN 4
#endif
