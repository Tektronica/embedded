#pragma once

#define WEATHER_WIFI_SSID "replace-with-your-wifi-name"
#define WEATHER_WIFI_PASSWORD "replace-with-your-wifi-password"
#define WEATHER_STATION_PAIRING_TOKEN "replace-with-a-random-secret-of-at-least-32-characters"

// Use a stable Pi hostname or DHCP reservation. The current Pi ingestion endpoint is HTTP.
#define WEATHER_INGESTION_BASE_URL "http://weather-station.local:8765"

// Confirm the selected GPIO against the exact ESP32 development board pinout.
#define WEATHER_AM2302_PIN 4
