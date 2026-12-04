#include "AcquisitionNode.h"

#include <algorithm>
#include <cmath>
#include <set>
#include <utility>

namespace data_acquisition {
namespace {

bool isValidStreamReading(const StreamReading& reading) {
  return isValidIdentifier(reading.streamKey) && isValidIdentifier(reading.unit, 32) &&
         std::isfinite(reading.value);
}

}  // namespace

AcquisitionNode::AcquisitionNode(std::string nodeId, std::string pairingToken,
                               std::vector<InstrumentSource*> instruments, ProfileStore& store,
                               RemoteApi& api, const UtcClock& clock,
                               UuidGenerator& uuidGenerator)
    : nodeId_(std::move(nodeId)),
      pairingToken_(std::move(pairingToken)),
      instruments_(std::move(instruments)),
      store_(store),
      api_(api),
      clock_(clock),
      uuidGenerator_(uuidGenerator) {
  manifest_.reserve(instruments_.size());
  for (const InstrumentSource* instrument : instruments_) {
    if (instrument == nullptr) {
      manifest_.push_back({"", ""});
    } else {
      manifest_.push_back(instrument->definition());
    }
  }
}

bool AcquisitionNode::begin() {
  if (ready_) return true;
  if (!isConfigurationValid()) return false;

  NodeProfile storedProfile;
  const ProfileReadResult readResult = store_.load(storedProfile);
  if (readResult == ProfileReadResult::Error) return false;
  if (readResult == ProfileReadResult::Loaded) {
    if (!isValidNodeProfile(storedProfile, nodeId_, manifest_)) return false;
    profile_ = std::move(storedProfile);
    ready_ = true;
    return true;
  }

  if (pairingToken_.size() < 32 || !isValidIdentifier(pairingToken_, 256)) {
    return false;
  }

  NodeProfile enrolledProfile;
  if (!api_.enroll(nodeId_, pairingToken_, manifest_, enrolledProfile) ||
      !isValidNodeProfile(enrolledProfile, nodeId_, manifest_) ||
      !store_.save(enrolledProfile)) {
    return false;
  }

  profile_ = std::move(enrolledProfile);
  ready_ = true;
  return true;
}

bool AcquisitionNode::tick() {
  if (!ready_) return false;
  if (pending_.empty() && !collectObservations()) return false;
  if (pending_.empty()) return false;

  if (api_.send(profile_, pending_) != 202) return false;
  pending_.clear();
  return true;
}

bool AcquisitionNode::isReady() const {
  return ready_;
}

bool AcquisitionNode::hasPendingObservations() const {
  return !pending_.empty();
}

const std::vector<InstrumentDefinition>& AcquisitionNode::manifest() const {
  return manifest_;
}

bool AcquisitionNode::isConfigurationValid() const {
  if (!isValidIdentifier(nodeId_) || instruments_.empty() ||
      instruments_.size() > kMaxInstrumentsPerNode || !isValidManifest(manifest_)) {
    return false;
  }
  return std::none_of(instruments_.begin(), instruments_.end(),
                      [](const InstrumentSource* instrument) {
                        return instrument == nullptr;
                      });
}

bool AcquisitionNode::collectObservations() {
  std::string observedAt;
  if (!clock_.now(observedAt) || !isValidUtcTimestamp(observedAt)) return false;

  std::vector<InstrumentBatch> collected;
  std::set<std::string> observationIds;
  std::size_t observationCount = 0;
  for (InstrumentSource* instrument : instruments_) {
    std::vector<StreamReading> readings;
    if (!instrument->read(readings) || readings.empty()) continue;

    const InstrumentBinding* binding =
        bindingFor(instrument->definition().instrumentKey);
    if (binding == nullptr || readings.size() > kMaxObservationsPerRequest - observationCount) {
      return false;
    }

    InstrumentBatch batch;
    batch.instrumentId = binding->instrumentId;
    for (const StreamReading& reading : readings) {
      if (!isValidStreamReading(reading)) return false;
      std::string id = uuidGenerator_.next();
      if (!isValidUuidV4(id) || !observationIds.insert(id).second) return false;
      batch.observations.push_back({std::move(id), observedAt, reading.streamKey, reading.unit,
                                    reading.value});
      ++observationCount;
    }
    collected.push_back(std::move(batch));
  }

  pending_ = std::move(collected);
  return !pending_.empty();
}

const InstrumentBinding* AcquisitionNode::bindingFor(
    const std::string& instrumentKey) const {
  const auto binding = std::find_if(
      profile_.instruments.begin(), profile_.instruments.end(),
      [&instrumentKey](const InstrumentBinding& candidate) {
        return candidate.instrumentKey == instrumentKey;
      });
  return binding == profile_.instruments.end() ? nullptr : &*binding;
}

}  // namespace data_acquisition
