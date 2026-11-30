#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace weather_station {

constexpr std::size_t kMaxSensorsPerDevice = 16;
constexpr std::size_t kMaxMeasurementsPerRequest = 32;
constexpr std::size_t kMaxRequestBytes = 16 * 1024;

struct SensorDefinition {
  std::string key;
  std::string type;
};

struct SensorBinding {
  std::string key;
  std::string sensorId;
};

struct DeviceProfile {
  std::string deviceId;
  std::string credential;
  std::vector<SensorBinding> sensors;
};

struct Reading {
  std::string name;
  std::string unit;
  double value;
};

struct Measurement {
  std::string id;
  std::string observedAt;
  std::string name;
  std::string unit;
  double value;
};

struct SensorBatch {
  std::string sensorId;
  std::vector<Measurement> measurements;
};

bool isValidIdentifier(const std::string& value, std::size_t maxLength = 128);
bool isValidPlainHttpBaseUrl(const std::string& value);
bool isValidManifest(const std::vector<SensorDefinition>& manifest);
bool isValidDeviceProfile(const DeviceProfile& profile, const std::string& deviceId,
                          const std::vector<SensorDefinition>& manifest);
bool isValidUuidV4(const std::string& value);
std::string formatUuidV4(std::array<std::uint8_t, 16> bytes);
bool isValidUtcTimestamp(const std::string& value);
std::string formatDeviceId(std::uint64_t efuseMac);

}  // namespace weather_station
