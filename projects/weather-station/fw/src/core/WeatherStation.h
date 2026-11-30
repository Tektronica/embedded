#pragma once

#include <string>
#include <vector>

#include "Protocol.h"

namespace weather_station {

enum class ProfileReadResult {
  Missing,
  Loaded,
  Error,
};

class SensorSource {
 public:
  virtual ~SensorSource() = default;
  virtual const SensorDefinition& definition() const = 0;
  virtual bool read(std::vector<Reading>& readings) = 0;
};

class ProfileStore {
 public:
  virtual ~ProfileStore() = default;
  virtual ProfileReadResult load(DeviceProfile& profile) = 0;
  virtual bool save(const DeviceProfile& profile) = 0;
};

class RemoteApi {
 public:
  virtual ~RemoteApi() = default;
  virtual bool enroll(const std::string& deviceId, const std::string& pairingToken,
                      const std::vector<SensorDefinition>& manifest,
                      DeviceProfile& profile) = 0;
  virtual int send(const DeviceProfile& profile,
                   const std::vector<SensorBatch>& measurements) = 0;
};

class UtcClock {
 public:
  virtual ~UtcClock() = default;
  virtual bool now(std::string& timestamp) const = 0;
};

class UuidGenerator {
 public:
  virtual ~UuidGenerator() = default;
  virtual std::string next() = 0;
};

class WeatherStation {
 public:
  WeatherStation(std::string deviceId, std::string pairingToken,
                 std::vector<SensorSource*> sensors, ProfileStore& store,
                 RemoteApi& api, const UtcClock& clock, UuidGenerator& uuidGenerator);

  bool begin();
  bool tick();
  bool isReady() const;
  bool hasPendingMeasurements() const;
  const std::vector<SensorDefinition>& manifest() const;

 private:
  bool isConfigurationValid() const;
  bool collectMeasurements();
  const SensorBinding* bindingFor(const std::string& sensorKey) const;

  std::string deviceId_;
  std::string pairingToken_;
  std::vector<SensorSource*> sensors_;
  std::vector<SensorDefinition> manifest_;
  ProfileStore& store_;
  RemoteApi& api_;
  const UtcClock& clock_;
  UuidGenerator& uuidGenerator_;
  DeviceProfile profile_;
  std::vector<SensorBatch> pending_;
  bool ready_ = false;
};

}  // namespace weather_station
