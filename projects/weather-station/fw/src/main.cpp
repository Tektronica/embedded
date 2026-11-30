#include <Arduino.h>
#include <WiFi.h>
#include <esp_system.h>

#include <cstdint>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "StationConfig.h"
#include "core/Protocol.h"
#include "core/WeatherStation.h"
#include "esp32/Adapters.h"

namespace {

constexpr std::uint32_t kSampleIntervalMs = 60000;
constexpr std::uint32_t kRetryDelayMs = 10000;
constexpr std::uint32_t kWifiRetryDelayMs = 5000;

std::unique_ptr<weather_station::Am2302Source> sensor;
std::unique_ptr<weather_station::PreferencesProfileStore> profileStore;
std::unique_ptr<weather_station::PiHttpApi> remoteApi;
std::unique_ptr<weather_station::WeatherStation> station;
weather_station::Esp32UtcClock utcClock;
weather_station::Esp32UuidGenerator uuidGenerator;
std::uint32_t lastWifiAttemptMs = 0;
bool missingWifiConfigurationReported = false;

bool hasWifiConfiguration() {
  return WEATHER_WIFI_SSID[0] != '\0' && WEATHER_WIFI_PASSWORD[0] != '\0';
}

void buildStation() {
  const std::string deviceId =
      weather_station::formatDeviceId(ESP.getEfuseMac());
  sensor = std::make_unique<weather_station::Am2302Source>(WEATHER_AM2302_PIN);
  std::vector<weather_station::SensorSource*> sensors{sensor.get()};
  std::vector<weather_station::SensorDefinition> manifest;
  manifest.push_back(sensor->definition());

  profileStore = std::make_unique<weather_station::PreferencesProfileStore>(
      deviceId, manifest);
  remoteApi = std::make_unique<weather_station::PiHttpApi>(
      WEATHER_INGESTION_BASE_URL);
  station = std::make_unique<weather_station::WeatherStation>(
      deviceId, WEATHER_STATION_PAIRING_TOKEN, std::move(sensors),
      *profileStore, *remoteApi, utcClock, uuidGenerator);
}

}  // namespace

void setup() {
  Serial.begin(115200);
  if (!hasWifiConfiguration()) {
    Serial.println("Configure Wi-Fi in the ignored weather_station_secrets.h file.");
    return;
  }

  buildStation();
  WiFi.mode(WIFI_STA);
  WiFi.begin(WEATHER_WIFI_SSID, WEATHER_WIFI_PASSWORD);
  lastWifiAttemptMs = millis();
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
}

void loop() {
  if (!hasWifiConfiguration()) {
    if (!missingWifiConfigurationReported) {
      Serial.println("Wi-Fi is not configured; firmware is idle.");
      missingWifiConfigurationReported = true;
    }
    delay(kRetryDelayMs);
    return;
  }

  if (WiFi.status() != WL_CONNECTED) {
    if (millis() - lastWifiAttemptMs >= kWifiRetryDelayMs) {
      WiFi.reconnect();
      lastWifiAttemptMs = millis();
    }
    delay(1000);
    return;
  }

  if (!station->begin()) {
    Serial.println("Device enrollment or stored profile validation failed.");
    delay(kRetryDelayMs);
    return;
  }

  std::string timestamp;
  if (!utcClock.now(timestamp)) {
    Serial.println("Waiting for a synchronized UTC clock.");
    delay(kRetryDelayMs);
    return;
  }

  if (station->tick()) {
    Serial.println("Telemetry accepted by the Raspberry Pi.");
  } else if (station->hasPendingMeasurements()) {
    Serial.println("Telemetry was not accepted; the same measurement IDs will be retried.");
  } else {
    Serial.println("No valid sensor readings are ready to send.");
  }
  delay(kSampleIntervalMs);
}
