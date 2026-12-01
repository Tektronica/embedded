#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace data_acquisition {

constexpr std::size_t kMaxInstrumentsPerNode = 16;
constexpr std::size_t kMaxObservationsPerRequest = 32;
constexpr std::size_t kMaxRequestBytes = 16 * 1024;

struct InstrumentDefinition {
  std::string instrumentKey;
  std::string instrumentType;
};

struct InstrumentBinding {
  std::string instrumentKey;
  std::string instrumentId;
};

struct NodeProfile {
  std::string nodeId;
  std::string credential;
  std::vector<InstrumentBinding> instruments;
};

struct StreamReading {
  std::string streamKey;
  std::string unit;
  double value;
};

struct Observation {
  std::string id;
  std::string observedAt;
  std::string streamKey;
  std::string unit;
  double value;
};

struct InstrumentBatch {
  std::string instrumentId;
  std::vector<Observation> observations;
};

bool isValidIdentifier(const std::string& value, std::size_t maxLength = 128);
bool isValidPlainHttpBaseUrl(const std::string& value);
bool isValidManifest(const std::vector<InstrumentDefinition>& manifest);
bool isValidNodeProfile(const NodeProfile& profile, const std::string& nodeId,
                        const std::vector<InstrumentDefinition>& manifest);
bool isValidUuidV4(const std::string& value);
std::string formatUuidV4(std::array<std::uint8_t, 16> bytes);
bool isValidUtcTimestamp(const std::string& value);
std::string formatNodeId(std::uint64_t efuseMac);

}  // namespace data_acquisition
