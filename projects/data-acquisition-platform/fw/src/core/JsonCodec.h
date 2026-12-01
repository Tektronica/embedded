#pragma once

#include <string>
#include <vector>

#include "Protocol.h"

namespace data_acquisition {

bool encodeEnrollmentRequest(const std::string& nodeId,
                            const std::vector<InstrumentDefinition>& manifest,
                            std::string& json);
bool decodeEnrollmentResponse(const std::string& json, const std::string& nodeId,
                              const std::vector<InstrumentDefinition>& manifest,
                              NodeProfile& profile);
bool encodeNodeProfile(const NodeProfile& profile,
                         const std::vector<InstrumentDefinition>& manifest,
                         std::string& json);
bool decodeNodeProfile(const std::string& json, const std::string& nodeId,
                         const std::vector<InstrumentDefinition>& manifest,
                         NodeProfile& profile);
bool encodeTelemetryPayload(const std::vector<InstrumentBatch>& observations,
                            std::string& json);

}  // namespace data_acquisition
