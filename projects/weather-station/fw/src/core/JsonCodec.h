#pragma once

#include <string>
#include <vector>

#include "Protocol.h"

namespace weather_station {

bool encodeEnrollmentRequest(const std::string& deviceId,
                            const std::vector<SensorDefinition>& manifest,
                            std::string& json);
bool decodeEnrollmentResponse(const std::string& json, const std::string& deviceId,
                              const std::vector<SensorDefinition>& manifest,
                              DeviceProfile& profile);
bool encodeDeviceProfile(const DeviceProfile& profile,
                         const std::vector<SensorDefinition>& manifest,
                         std::string& json);
bool decodeDeviceProfile(const std::string& json, const std::string& deviceId,
                         const std::vector<SensorDefinition>& manifest,
                         DeviceProfile& profile);
bool encodeTelemetryPayload(const std::vector<SensorBatch>& measurements,
                            std::string& json);

}  // namespace weather_station
