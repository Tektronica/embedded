#include "JsonCodec.h"

#include <ArduinoJson.h>

#include <cmath>
#include <set>
#include <utility>

namespace weather_station {
namespace {

bool readString(JsonVariantConst value, std::string& output, std::size_t maxLength) {
  if (!value.is<const char*>()) return false;
  const char* text = value.as<const char*>();
  if (text == nullptr) return false;
  output = text;
  return isValidIdentifier(output, maxLength);
}

bool serializeDocument(JsonDocument& document, std::string& json) {
  json.clear();
  serializeJson(document, json);
  return !json.empty() && json.size() <= kMaxRequestBytes;
}

bool exactKeys(JsonObjectConst object, std::size_t size) {
  return !object.isNull() && object.size() == size;
}

}  // namespace

bool encodeEnrollmentRequest(const std::string& deviceId,
                            const std::vector<SensorDefinition>& manifest,
                            std::string& json) {
  json.clear();
  if (!isValidIdentifier(deviceId) || !isValidManifest(manifest)) return false;

  JsonDocument document;
  document["device_id"] = deviceId;
  JsonArray sensors = document["sensors"].to<JsonArray>();
  for (const SensorDefinition& sensor : manifest) {
    JsonObject entry = sensors.add<JsonObject>();
    entry["sensor_key"] = sensor.key;
    entry["sensor_type"] = sensor.type;
  }
  return serializeDocument(document, json);
}

bool decodeEnrollmentResponse(const std::string& json, const std::string& deviceId,
                              const std::vector<SensorDefinition>& manifest,
                              DeviceProfile& profile) {
  if (json.empty() || json.size() > kMaxRequestBytes || !isValidManifest(manifest)) {
    return false;
  }

  JsonDocument document;
  if (deserializeJson(document, json)) return false;
  JsonObjectConst root = document.as<JsonObjectConst>();
  if (!exactKeys(root, 3)) return false;

  DeviceProfile parsed;
  if (!readString(root["device_id"], parsed.deviceId, 128) ||
      !readString(root["credential"], parsed.credential, 256) ||
      parsed.deviceId != deviceId) {
    return false;
  }
  JsonArrayConst sensors = root["sensors"].as<JsonArrayConst>();
  if (sensors.isNull() || sensors.size() != manifest.size()) return false;

  std::set<std::string> seenKeys;
  for (JsonObjectConst entry : sensors) {
    if (!exactKeys(entry, 2)) return false;
    SensorBinding binding;
    if (!readString(entry["sensor_key"], binding.key, 128) ||
        !readString(entry["sensor_id"], binding.sensorId, 128) ||
        !seenKeys.insert(binding.key).second) {
      return false;
    }
    parsed.sensors.push_back(std::move(binding));
  }
  if (!isValidDeviceProfile(parsed, deviceId, manifest)) return false;
  profile = std::move(parsed);
  return true;
}

bool encodeDeviceProfile(const DeviceProfile& profile,
                        const std::vector<SensorDefinition>& manifest,
                        std::string& json) {
  json.clear();
  if (!isValidDeviceProfile(profile, profile.deviceId, manifest)) return false;

  JsonDocument document;
  document["device_id"] = profile.deviceId;
  document["credential"] = profile.credential;
  JsonArray sensors = document["sensors"].to<JsonArray>();
  for (const SensorBinding& binding : profile.sensors) {
    JsonObject entry = sensors.add<JsonObject>();
    entry["sensor_key"] = binding.key;
    entry["sensor_id"] = binding.sensorId;
  }
  return serializeDocument(document, json);
}

bool decodeDeviceProfile(const std::string& json, const std::string& deviceId,
                         const std::vector<SensorDefinition>& manifest,
                         DeviceProfile& profile) {
  return decodeEnrollmentResponse(json, deviceId, manifest, profile);
}

bool encodeTelemetryPayload(const std::vector<SensorBatch>& measurements,
                            std::string& json) {
  json.clear();
  if (measurements.empty() || measurements.size() > kMaxSensorsPerDevice) return false;

  JsonDocument document;
  JsonArray sensors = document["sensors"].to<JsonArray>();
  std::set<std::string> sensorIds;
  std::set<std::string> measurementIds;
  std::size_t measurementCount = 0;
  for (const SensorBatch& batch : measurements) {
    if (!isValidIdentifier(batch.sensorId) || batch.measurements.empty() ||
        !sensorIds.insert(batch.sensorId).second) {
      return false;
    }

    JsonObject sensor = sensors.add<JsonObject>();
    sensor["sensor_id"] = batch.sensorId;
    JsonArray readings = sensor["measurements"].to<JsonArray>();
    for (const Measurement& measurement : batch.measurements) {
      if (++measurementCount > kMaxMeasurementsPerRequest ||
          !isValidUuidV4(measurement.id) ||
          !measurementIds.insert(measurement.id).second ||
          !isValidUtcTimestamp(measurement.observedAt) ||
          !isValidIdentifier(measurement.name) ||
          !isValidIdentifier(measurement.unit, 32) || !std::isfinite(measurement.value)) {
        return false;
      }

      JsonObject reading = readings.add<JsonObject>();
      reading["id"] = measurement.id;
      reading["observed_at"] = measurement.observedAt;
      reading["n"] = measurement.name;
      reading["u"] = measurement.unit;
      reading["v"] = measurement.value;
    }
  }
  return serializeDocument(document, json);
}

}  // namespace weather_station
