#pragma once

#include <DHT.h>
#include <Preferences.h>
#include <string>
#include <vector>

#include "core/AcquisitionNode.h"

namespace data_acquisition {

class Am2302Source final : public InstrumentSource {
 public:
  explicit Am2302Source(std::uint8_t dataPin);
  const InstrumentDefinition& definition() const override;
  bool read(std::vector<StreamReading>& readings) override;

 private:
  InstrumentDefinition definition_{"temp-humidity", "temperature_humidity"};
  DHT sensor_;
};

class PreferencesProfileStore final : public ProfileStore {
 public:
  PreferencesProfileStore(std::string nodeId,
                          std::vector<InstrumentDefinition> manifest);
  ProfileReadResult load(NodeProfile& profile) override;
  bool save(const NodeProfile& profile) override;

 private:
  std::string nodeId_;
  std::vector<InstrumentDefinition> manifest_;
};

class PiHttpApi final : public RemoteApi {
 public:
  PiHttpApi(std::string baseUrl, std::string mdnsHostname);
  bool enroll(const std::string& nodeId, const std::string& pairingToken,
              const std::vector<InstrumentDefinition>& manifest,
              NodeProfile& profile) override;
  int send(const NodeProfile& profile,
           const std::vector<InstrumentBatch>& observations) override;

 private:
  int post(const std::string& path, const std::string& bearerToken,
           const std::string& body, std::string& response);
  std::string endpoint(const std::string& path) const;

  std::string baseUrl_;
  std::string mdnsHostname_;
  bool mdnsStarted_ = false;
};

class Esp32UtcClock final : public UtcClock {
 public:
  bool now(std::string& timestamp) const override;
};

class Esp32UuidGenerator final : public UuidGenerator {
 public:
  std::string next() override;
};

}  // namespace data_acquisition
