#pragma once

#include <DHT.h>
#include <Preferences.h>
#include <string>
#include <vector>

#include "core/WeatherStation.h"

namespace weather_station {

class Am2302Source final : public SensorSource {
 public:
  explicit Am2302Source(std::uint8_t dataPin);
  const SensorDefinition& definition() const override;
  bool read(std::vector<Reading>& readings) override;

 private:
  SensorDefinition definition_{"temp-humidity", "temperature_humidity"};
  DHT sensor_;
};

class PreferencesProfileStore final : public ProfileStore {
 public:
  PreferencesProfileStore(std::string deviceId,
                          std::vector<SensorDefinition> manifest);
  ProfileReadResult load(DeviceProfile& profile) override;
  bool save(const DeviceProfile& profile) override;

 private:
  std::string deviceId_;
  std::vector<SensorDefinition> manifest_;
};

class PiHttpApi final : public RemoteApi {
 public:
  explicit PiHttpApi(std::string baseUrl);
  bool enroll(const std::string& deviceId, const std::string& pairingToken,
              const std::vector<SensorDefinition>& manifest,
              DeviceProfile& profile) override;
  int send(const DeviceProfile& profile,
           const std::vector<SensorBatch>& measurements) override;

 private:
  int post(const std::string& path, const std::string& bearerToken,
           const std::string& body, std::string& response);
  std::string endpoint(const std::string& path) const;

  std::string baseUrl_;
};

class Esp32UtcClock final : public UtcClock {
 public:
  bool now(std::string& timestamp) const override;
};

class Esp32UuidGenerator final : public UuidGenerator {
 public:
  std::string next() override;
};

}  // namespace weather_station
