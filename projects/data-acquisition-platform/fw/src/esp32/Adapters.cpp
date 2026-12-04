#include "Adapters.h"

#include <Arduino.h>
#include <ESPmDNS.h>
#include <HTTPClient.h>
#include <nvs.h>
#include <WiFi.h>
#include <esp_system.h>

#include <cmath>
#include <ctime>
#include <utility>

#include "core/JsonCodec.h"
#include "core/Protocol.h"

namespace data_acquisition {
namespace {

constexpr char kPreferencesNamespace[] = "data-acq";
constexpr char kProfileKey[] = "node-profile";
constexpr char kHttpScheme[] = "http://";
constexpr char kLocalDomain[] = ".local";
static_assert(sizeof(kPreferencesNamespace) <= NVS_NS_NAME_MAX_SIZE);

}  // namespace

Am2302Source::Am2302Source(std::uint8_t dataPin) : sensor_(dataPin, DHT22) {
  sensor_.begin();
}

const InstrumentDefinition& Am2302Source::definition() const {
  return definition_;
}

bool Am2302Source::read(std::vector<StreamReading>& readings) {
  readings.clear();
  const float temperature = sensor_.readTemperature();
  const float humidity = sensor_.readHumidity();
  if (!std::isfinite(temperature) || temperature < -40.0f || temperature > 80.0f ||
      !std::isfinite(humidity) || humidity < 0.0f || humidity > 100.0f) {
    return false;
  }
  readings.push_back({"air-temperature", "Cel", temperature});
  readings.push_back({"relative-humidity", "%RH", humidity});
  return true;
}

PreferencesProfileStore::PreferencesProfileStore(
    std::string nodeId, std::vector<InstrumentDefinition> manifest)
    : nodeId_(std::move(nodeId)), manifest_(std::move(manifest)) {}

ProfileReadResult PreferencesProfileStore::load(NodeProfile& profile) {
  Preferences preferences;
  if (!preferences.begin(kPreferencesNamespace, false)) return ProfileReadResult::Error;
  const String stored = preferences.getString(kProfileKey, "");
  preferences.end();
  if (stored.isEmpty()) return ProfileReadResult::Missing;

  NodeProfile parsed;
  const std::string json(stored.c_str(), stored.length());
  if (!decodeNodeProfile(json, nodeId_, manifest_, parsed)) {
    return ProfileReadResult::Error;
  }
  profile = std::move(parsed);
  return ProfileReadResult::Loaded;
}

bool PreferencesProfileStore::save(const NodeProfile& profile) {
  std::string json;
  if (!encodeNodeProfile(profile, manifest_, json)) return false;

  Preferences preferences;
  if (!preferences.begin(kPreferencesNamespace, false)) return false;
  const std::size_t written = preferences.putString(kProfileKey, json.c_str());
  preferences.end();
  return written > 0;
}

PiHttpApi::PiHttpApi(std::string baseUrl, std::string mdnsHostname)
    : baseUrl_(std::move(baseUrl)),
      mdnsHostname_(std::move(mdnsHostname)) {
  while (!baseUrl_.empty() && baseUrl_.back() == '/') baseUrl_.pop_back();
}

bool PiHttpApi::enroll(const std::string& nodeId, const std::string& pairingToken,
                       const std::vector<InstrumentDefinition>& manifest,
                       NodeProfile& profile) {
  std::string request;
  if (!encodeEnrollmentRequest(nodeId, manifest, request)) return false;

  std::string response;
  if (post("/v1/enroll", pairingToken, request, response) != 201) return false;
  return decodeEnrollmentResponse(response, nodeId, manifest, profile);
}

int PiHttpApi::send(const NodeProfile& profile,
                    const std::vector<InstrumentBatch>& observations) {
  std::string request;
  if (!encodeTelemetryPayload(observations, request)) return -1;

  std::string response;
  return post("/v1/observations", profile.credential, request, response);
}

int PiHttpApi::post(const std::string& path, const std::string& bearerToken,
                    const std::string& body, std::string& response) {
  if (!isValidPlainHttpBaseUrl(baseUrl_) || bearerToken.empty() || body.empty()) {
    return -1;
  }

  std::string requestEndpoint = endpoint(path);
  const std::size_t authorityStart = sizeof(kHttpScheme) - 1;
  const std::size_t hostEnd = requestEndpoint.find_first_of(":/", authorityStart);
  const std::string host =
      requestEndpoint.substr(authorityStart, hostEnd - authorityStart);
  const std::size_t localDomainLength = sizeof(kLocalDomain) - 1;
  if (host.size() > localDomainLength &&
      host.compare(host.size() - localDomainLength, localDomainLength,
                   kLocalDomain) == 0) {
    if (!mdnsStarted_) {
      if (!MDNS.begin(mdnsHostname_.c_str())) {
        Serial.printf("Could not start mDNS for %s.\n", mdnsHostname_.c_str());
        return -1;
      }
      mdnsStarted_ = true;
    }

    const std::string localName =
        host.substr(0, host.size() - localDomainLength);
    const IPAddress address = MDNS.queryHost(localName.c_str());
    if (address == IPAddress()) {
      Serial.printf("Could not resolve ingestion host %s using mDNS.\n",
                    host.c_str());
      return -1;
    }
    const String addressText = address.toString();
    requestEndpoint.replace(authorityStart, host.size(), addressText.c_str());
  }

  WiFiClient client;
  HTTPClient http;
  if (!http.begin(client, requestEndpoint.c_str())) return -1;
  http.setTimeout(10000);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", (String("Bearer ") + bearerToken.c_str()));

  const int status = http.POST(String(body.c_str()));
  if (status > 0) {
    const String responseBody = http.getString();
    if (responseBody.length() <= kMaxRequestBytes) {
      response.assign(responseBody.c_str(), responseBody.length());
    }
  }
  http.end();
  return status;
}

std::string PiHttpApi::endpoint(const std::string& path) const {
  return baseUrl_ + path;
}

bool Esp32UtcClock::now(std::string& timestamp) const {
  const std::time_t current = std::time(nullptr);
  if (current < 1577836800) return false;

  std::tm utc{};
  if (gmtime_r(&current, &utc) == nullptr) return false;
  char formatted[21] = {};
  if (std::strftime(formatted, sizeof(formatted), "%Y-%m-%dT%H:%M:%SZ", &utc) != 20) {
    return false;
  }
  timestamp = formatted;
  return isValidUtcTimestamp(timestamp);
}

std::string Esp32UuidGenerator::next() {
  std::array<std::uint8_t, 16> bytes{};
  esp_fill_random(bytes.data(), bytes.size());
  return formatUuidV4(bytes);
}

}  // namespace data_acquisition
