#include "WeatherStation.h"

#include <cmath>
#include <set>
#include <utility>

namespace weather_station {
namespace {

bool isValidReading(const Reading& reading) {
  return isValidIdentifier(reading.name) && isValidIdentifier(reading.unit, 32) &&
         std::isfinite(reading.value);
}

}  // namespace

WeatherStation::WeatherStation(std::string deviceId, std::string pairingToken,
                               std::vector<SensorSource*> sensors, ProfileStore& store,
                               RemoteApi& api, const UtcClock& clock,
                               UuidGenerator& uuidGenerator)
    : deviceId_(std::move(deviceId)),
      pairingToken_(std::move(pairingToken)),
      sensors_(std::move(sensors)),
      store_(store),
      api_(api),
      clock_(clock),
      uuidGenerator_(uuidGenerator) {
  manifest_.reserve(sensors_.size());
  for (const SensorSource* sensor : sensors_) {
    if (sensor == nullptr) {
      manifest_.push_back({"", ""});
    } else {
      manifest_.push_back(sensor->definition());
    }
  }
}

bool WeatherStation::begin() {
  if (ready_) return true;
  if (!isConfigurationValid()) return false;

  DeviceProfile storedProfile;
  const ProfileReadResult readResult = store_.load(storedProfile);
  if (readResult == ProfileReadResult::Error) return false;
  if (readResult == ProfileReadResult::Loaded) {
    if (!isValidDeviceProfile(storedProfile, deviceId_, manifest_)) return false;
    profile_ = std::move(storedProfile);
    ready_ = true;
    return true;
  }

  if (pairingToken_.size() < 32 || !isValidIdentifier(pairingToken_, 256)) {
    return false;
  }

  DeviceProfile enrolledProfile;
  if (!api_.enroll(deviceId_, pairingToken_, manifest_, enrolledProfile) ||
      !isValidDeviceProfile(enrolledProfile, deviceId_, manifest_) ||
      !store_.save(enrolledProfile)) {
    return false;
  }

  profile_ = std::move(enrolledProfile);
  ready_ = true;
  return true;
}

bool WeatherStation::tick() {
  if (!ready_) return false;
  if (pending_.empty() && !collectMeasurements()) return false;
  if (pending_.empty()) return false;

  if (api_.send(profile_, pending_) != 202) return false;
  pending_.clear();
  return true;
}

bool WeatherStation::isReady() const {
  return ready_;
}

bool WeatherStation::hasPendingMeasurements() const {
  return !pending_.empty();
}

const std::vector<SensorDefinition>& WeatherStation::manifest() const {
  return manifest_;
}

bool WeatherStation::isConfigurationValid() const {
  if (!isValidIdentifier(deviceId_) || sensors_.empty() ||
      sensors_.size() > kMaxSensorsPerDevice || !isValidManifest(manifest_)) {
    return false;
  }
  for (const SensorSource* sensor : sensors_) {
    if (sensor == nullptr) return false;
  }
  return true;
}

bool WeatherStation::collectMeasurements() {
  std::string observedAt;
  if (!clock_.now(observedAt) || !isValidUtcTimestamp(observedAt)) return false;

  std::vector<SensorBatch> collected;
  std::set<std::string> measurementIds;
  std::size_t measurementCount = 0;
  for (SensorSource* sensor : sensors_) {
    std::vector<Reading> readings;
    if (!sensor->read(readings) || readings.empty()) continue;

    const SensorBinding* binding = bindingFor(sensor->definition().key);
    if (binding == nullptr || readings.size() > kMaxMeasurementsPerRequest - measurementCount) {
      return false;
    }

    SensorBatch batch;
    batch.sensorId = binding->sensorId;
    for (const Reading& reading : readings) {
      if (!isValidReading(reading)) return false;
      std::string id = uuidGenerator_.next();
      if (!isValidUuidV4(id) || !measurementIds.insert(id).second) return false;
      batch.measurements.push_back({std::move(id), observedAt, reading.name, reading.unit,
                                    reading.value});
      ++measurementCount;
    }
    collected.push_back(std::move(batch));
  }

  pending_ = std::move(collected);
  return !pending_.empty();
}

const SensorBinding* WeatherStation::bindingFor(const std::string& sensorKey) const {
  for (const SensorBinding& binding : profile_.sensors) {
    if (binding.key == sensorKey) return &binding;
  }
  return nullptr;
}

}  // namespace weather_station
