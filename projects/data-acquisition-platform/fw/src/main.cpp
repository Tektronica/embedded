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
#include "core/AcquisitionNode.h"
#include "esp32/Adapters.h"

namespace {

constexpr std::uint32_t kSampleIntervalMs = 60000;
constexpr std::uint32_t kRetryDelayMs = 10000;
constexpr std::uint32_t kWifiRetryDelayMs = 5000;

std::unique_ptr<data_acquisition::Am2302Source> sensor;
std::unique_ptr<data_acquisition::PreferencesProfileStore> profileStore;
std::unique_ptr<data_acquisition::PiHttpApi> remoteApi;
std::unique_ptr<data_acquisition::AcquisitionNode> node;
data_acquisition::Esp32UtcClock utcClock;
data_acquisition::Esp32UuidGenerator uuidGenerator;
std::uint32_t lastWifiAttemptMs = 0;
bool missingWifiConfigurationReported = false;

bool hasWifiConfiguration() {
  return ACQUISITION_WIFI_SSID[0] != '\0' && ACQUISITION_WIFI_PASSWORD[0] != '\0';
}

void logWifiEvent(WiFiEvent_t event, WiFiEventInfo_t info) {
  switch (event) {
    case ARDUINO_EVENT_WIFI_STA_CONNECTED:
      Serial.println("Wi-Fi connected to access point.");
      break;
    case ARDUINO_EVENT_WIFI_STA_GOT_IP:
      Serial.printf("Wi-Fi acquired IP address: %s\n",
                    WiFi.localIP().toString().c_str());
      break;
    case ARDUINO_EVENT_WIFI_STA_DISCONNECTED:
      Serial.printf("Wi-Fi disconnected; reason=%u\n",
                    static_cast<unsigned>(info.wifi_sta_disconnected.reason));
      break;
    default:
      break;
  }
}

void buildNode() {
  const std::string nodeId =
      data_acquisition::formatNodeId(ESP.getEfuseMac());
  sensor = std::make_unique<data_acquisition::Am2302Source>(ACQUISITION_AM2302_PIN);
  std::vector<data_acquisition::InstrumentSource*> instruments{sensor.get()};
  std::vector<data_acquisition::InstrumentDefinition> manifest;
  manifest.push_back(sensor->definition());

  profileStore = std::make_unique<data_acquisition::PreferencesProfileStore>(
      nodeId, manifest);
  remoteApi = std::make_unique<data_acquisition::PiHttpApi>(
      ACQUISITION_INGESTION_BASE_URL, nodeId);
  node = std::make_unique<data_acquisition::AcquisitionNode>(
      nodeId, ACQUISITION_PAIRING_TOKEN, std::move(instruments),
      *profileStore, *remoteApi, utcClock, uuidGenerator);
}

}  // namespace

void setup() {
  Serial.begin(115200);
  if (!hasWifiConfiguration()) {
    Serial.println("Configure Wi-Fi in the ignored data_acquisition_secrets.h file.");
    return;
  }

  buildNode();
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);
  WiFi.onEvent(logWifiEvent);
  Serial.println("Connecting to Wi-Fi.");
  WiFi.begin(ACQUISITION_WIFI_SSID, ACQUISITION_WIFI_PASSWORD);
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

  if (!node->begin()) {
    Serial.println("Node enrollment or stored profile validation failed.");
    delay(kRetryDelayMs);
    return;
  }

  std::string timestamp;
  if (!utcClock.now(timestamp)) {
    Serial.println("Waiting for a synchronized UTC clock.");
    delay(kRetryDelayMs);
    return;
  }

  if (node->tick()) {
    Serial.println("Observations accepted by the Raspberry Pi.");
  } else if (node->hasPendingObservations()) {
    Serial.println("Telemetry was not accepted; the same observation IDs will be retried.");
  } else {
    Serial.println("No valid sensor readings are ready to send.");
  }
  delay(kSampleIntervalMs);
}
