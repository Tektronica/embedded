#include "JsonCodec.h"

#include <ArduinoJson.h>

#include <cmath>
#include <set>
#include <utility>

namespace data_acquisition {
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

bool encodeEnrollmentRequest(const std::string& nodeId,
                            const std::vector<InstrumentDefinition>& manifest,
                            std::string& json) {
  json.clear();
  if (!isValidIdentifier(nodeId) || !isValidManifest(manifest)) return false;

  JsonDocument document;
  document["node_id"] = nodeId;
  JsonArray instruments = document["instruments"].to<JsonArray>();
  for (const InstrumentDefinition& instrument : manifest) {
    JsonObject entry = instruments.add<JsonObject>();
    entry["instrument_key"] = instrument.instrumentKey;
    entry["instrument_type"] = instrument.instrumentType;
  }
  return serializeDocument(document, json);
}

bool decodeEnrollmentResponse(const std::string& json, const std::string& nodeId,
                              const std::vector<InstrumentDefinition>& manifest,
                              NodeProfile& profile) {
  if (json.empty() || json.size() > kMaxRequestBytes || !isValidManifest(manifest)) {
    return false;
  }

  JsonDocument document;
  if (deserializeJson(document, json)) return false;
  JsonObjectConst root = document.as<JsonObjectConst>();
  if (!exactKeys(root, 3)) return false;

  NodeProfile parsed;
  if (!readString(root["node_id"], parsed.nodeId, 128) ||
      !readString(root["credential"], parsed.credential, 256) ||
      parsed.nodeId != nodeId) {
    return false;
  }
  JsonArrayConst instruments = root["instruments"].as<JsonArrayConst>();
  if (instruments.isNull() || instruments.size() != manifest.size()) return false;

  std::set<std::string> seenKeys;
  for (JsonObjectConst entry : instruments) {
    if (!exactKeys(entry, 2)) return false;
    InstrumentBinding binding;
    if (!readString(entry["instrument_key"], binding.instrumentKey, 128) ||
        !readString(entry["instrument_id"], binding.instrumentId, 128) ||
        !seenKeys.insert(binding.instrumentKey).second) {
      return false;
    }
    parsed.instruments.push_back(std::move(binding));
  }
  if (!isValidNodeProfile(parsed, nodeId, manifest)) return false;
  profile = std::move(parsed);
  return true;
}

bool encodeNodeProfile(const NodeProfile& profile,
                        const std::vector<InstrumentDefinition>& manifest,
                        std::string& json) {
  json.clear();
  if (!isValidNodeProfile(profile, profile.nodeId, manifest)) return false;

  JsonDocument document;
  document["node_id"] = profile.nodeId;
  document["credential"] = profile.credential;
  JsonArray instruments = document["instruments"].to<JsonArray>();
  for (const InstrumentBinding& binding : profile.instruments) {
    JsonObject entry = instruments.add<JsonObject>();
    entry["instrument_key"] = binding.instrumentKey;
    entry["instrument_id"] = binding.instrumentId;
  }
  return serializeDocument(document, json);
}

bool decodeNodeProfile(const std::string& json, const std::string& nodeId,
                         const std::vector<InstrumentDefinition>& manifest,
                         NodeProfile& profile) {
  return decodeEnrollmentResponse(json, nodeId, manifest, profile);
}

bool encodeTelemetryPayload(const std::vector<InstrumentBatch>& observations,
                            std::string& json) {
  json.clear();
  if (observations.empty() || observations.size() > kMaxInstrumentsPerNode) return false;

  JsonDocument document;
  JsonArray instruments = document["instruments"].to<JsonArray>();
  std::set<std::string> instrumentIds;
  std::set<std::string> observationIds;
  std::size_t observationCount = 0;
  for (const InstrumentBatch& batch : observations) {
    if (!isValidIdentifier(batch.instrumentId) || batch.observations.empty() ||
        !instrumentIds.insert(batch.instrumentId).second) {
      return false;
    }

    JsonObject instrument = instruments.add<JsonObject>();
    instrument["instrument_id"] = batch.instrumentId;
    JsonArray observations = instrument["observations"].to<JsonArray>();
    for (const Observation& observation : batch.observations) {
      if (++observationCount > kMaxObservationsPerRequest ||
          !isValidUuidV4(observation.id) ||
          !observationIds.insert(observation.id).second ||
          !isValidUtcTimestamp(observation.observedAt) ||
          !isValidIdentifier(observation.streamKey) ||
          !isValidIdentifier(observation.unit, 32) || !std::isfinite(observation.value)) {
        return false;
      }

      JsonObject entry = observations.add<JsonObject>();
      entry["id"] = observation.id;
      entry["observed_at"] = observation.observedAt;
      entry["n"] = observation.streamKey;
      entry["u"] = observation.unit;
      entry["v"] = observation.value;
    }
  }
  return serializeDocument(document, json);
}

}  // namespace data_acquisition
