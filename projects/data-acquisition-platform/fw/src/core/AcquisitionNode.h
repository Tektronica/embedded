#pragma once

#include <string>
#include <vector>

#include "Protocol.h"

namespace data_acquisition {

enum class ProfileReadResult {
  Missing,
  Loaded,
  Error,
};

class InstrumentSource {
 public:
  virtual ~InstrumentSource() = default;
  virtual const InstrumentDefinition& definition() const = 0;
  virtual bool read(std::vector<StreamReading>& readings) = 0;
};

class ProfileStore {
 public:
  virtual ~ProfileStore() = default;
  virtual ProfileReadResult load(NodeProfile& profile) = 0;
  virtual bool save(const NodeProfile& profile) = 0;
};

class RemoteApi {
 public:
  virtual ~RemoteApi() = default;
  virtual bool enroll(const std::string& nodeId, const std::string& pairingToken,
                      const std::vector<InstrumentDefinition>& manifest,
                      NodeProfile& profile) = 0;
  virtual int send(const NodeProfile& profile,
                   const std::vector<InstrumentBatch>& observations) = 0;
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

class AcquisitionNode {
 public:
  AcquisitionNode(std::string nodeId, std::string pairingToken,
                 std::vector<InstrumentSource*> instruments, ProfileStore& store,
                 RemoteApi& api, const UtcClock& clock, UuidGenerator& uuidGenerator);

  bool begin();
  bool tick();
  bool isReady() const;
  bool hasPendingObservations() const;
  const std::vector<InstrumentDefinition>& manifest() const;

 private:
  bool isConfigurationValid() const;
  bool collectObservations();
  const InstrumentBinding* bindingFor(const std::string& instrumentKey) const;

  std::string nodeId_;
  std::string pairingToken_;
  std::vector<InstrumentSource*> instruments_;
  std::vector<InstrumentDefinition> manifest_;
  ProfileStore& store_;
  RemoteApi& api_;
  const UtcClock& clock_;
  UuidGenerator& uuidGenerator_;
  NodeProfile profile_;
  std::vector<InstrumentBatch> pending_;
  bool ready_ = false;
};

}  // namespace data_acquisition
