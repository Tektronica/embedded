#include <unity.h>

#include <ArduinoJson.h>

#include <array>
#include <cmath>
#include <limits>
#include <string>
#include <utility>
#include <vector>

#include "core/JsonCodec.h"
#include "core/Protocol.h"
#include "core/AcquisitionNode.h"

using namespace data_acquisition;

namespace {

const std::string kDeviceId = "esp32-node-01";
const std::string kTimestamp = "2026-11-30T12:00:00Z";
const std::string kPairingToken = "0123456789abcdef0123456789abcdef";
const std::vector<InstrumentDefinition> kManifest = {
    {"temp-humidity", "temperature_humidity"},
    {"wind", "wind"},
};

NodeProfile validProfile() {
  return {kDeviceId, "device-credential-0123456789abcdef",
          {{"temp-humidity", "sensor-temperature"},
           {"wind", "sensor-wind"}}};
}

NodeProfile singleSensorProfile() {
  return {kDeviceId, "device-credential-0123456789abcdef",
          {{"temp-humidity", "sensor-temperature"}}};
}

Observation makeObservation(const std::string& id, const std::string& name = "air-temperature",
                            const std::string& unit = "Cel", double value = 21.5,
                            const std::string& timestamp = kTimestamp) {
  return {id, timestamp, name, unit, value};
}

std::string enrollmentResponse() {
  return R"({"node_id":"esp32-node-01","credential":"device-credential-0123456789abcdef","instruments":[{"instrument_key":"temp-humidity","instrument_id":"sensor-temperature"},{"instrument_key":"wind","instrument_id":"sensor-wind"}]})";
}

class FakeSensor final : public InstrumentSource {
 public:
  explicit FakeSensor(InstrumentDefinition value,
                      std::vector<StreamReading> sample = {
                          {"air-temperature", "Cel", 21.5},
                          {"relative-humidity", "%RH", 48.2}})
      : definition_(std::move(value)), sample_(std::move(sample)) {}

  const InstrumentDefinition& definition() const override {
    return definition_;
  }

  bool read(std::vector<StreamReading>& readings) override {
    ++readCount;
    readings = sample_;
    return readSucceeds;
  }

  InstrumentDefinition definition_;
  std::vector<StreamReading> sample_;
  bool readSucceeds = true;
  int readCount = 0;
};

class FakeStore final : public ProfileStore {
 public:
  ProfileReadResult load(NodeProfile& output) override {
    ++loadCount;
    if (result == ProfileReadResult::Loaded) output = profile;
    return result;
  }

  bool save(const NodeProfile& value) override {
    ++saveCount;
    if (saveSucceeds) profile = value;
    return saveSucceeds;
  }

  ProfileReadResult result = ProfileReadResult::Missing;
  NodeProfile profile;
  bool saveSucceeds = true;
  int loadCount = 0;
  int saveCount = 0;
};

class FakeApi final : public RemoteApi {
 public:
  bool enroll(const std::string& requestedDeviceId, const std::string& token,
              const std::vector<InstrumentDefinition>& requestedManifest,
              NodeProfile& output) override {
    ++enrollCount;
    lastDeviceId = requestedDeviceId;
    lastPairingToken = token;
    lastManifest = requestedManifest;
    if (!enrollSucceeds) return false;
    if (useCustomEnrolledProfile) {
      output = enrolledProfile;
    } else {
      output.nodeId = requestedDeviceId;
      output.credential = "device-credential-0123456789abcdef";
      for (const InstrumentDefinition& sensor : requestedManifest) {
        output.instruments.push_back(
            {sensor.instrumentKey, "pi-" + sensor.instrumentKey});
      }
    }
    return true;
  }

  int send(const NodeProfile& sentProfile,
           const std::vector<InstrumentBatch>& sentObservations) override {
    ++sendCount;
    lastProfile = sentProfile;
    sentBatches.push_back(sentObservations);
    if (sendStatuses.empty()) return nextStatus;
    const int status = sendStatuses.front();
    sendStatuses.erase(sendStatuses.begin());
    return status;
  }

  bool enrollSucceeds = true;
  NodeProfile enrolledProfile;
  bool useCustomEnrolledProfile = false;
  std::vector<int> sendStatuses;
  int nextStatus = 202;
  int enrollCount = 0;
  int sendCount = 0;
  std::string lastDeviceId;
  std::string lastPairingToken;
  std::vector<InstrumentDefinition> lastManifest;
  NodeProfile lastProfile;
  std::vector<std::vector<InstrumentBatch>> sentBatches;
};

class FakeClock final : public UtcClock {
 public:
  bool now(std::string& output) const override {
    output = timestamp;
    return synchronized;
  }

  bool synchronized = true;
  std::string timestamp = kTimestamp;
};

class FakeUuidGenerator final : public UuidGenerator {
 public:
  std::string next() override {
    if (ids.empty()) return "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    const std::string value = ids.front();
    ids.erase(ids.begin());
    return value;
  }

  std::vector<std::string> ids = {
      "00000000-0000-4000-8000-000000000001",
      "00000000-0000-4000-8000-000000000002",
      "00000000-0000-4000-8000-000000000003",
      "00000000-0000-4000-8000-000000000004",
  };
};

}  // namespace

void setUp() {}
void tearDown() {}

void test_identifier_rejects_empty_oversized_whitespace_and_control_values() {
  TEST_ASSERT_FALSE(isValidIdentifier(""));
  TEST_ASSERT_FALSE(isValidIdentifier("too-long", 3));
  TEST_ASSERT_FALSE(isValidIdentifier(" leading"));
  TEST_ASSERT_FALSE(isValidIdentifier("trailing "));
  TEST_ASSERT_FALSE(isValidIdentifier("line\nbreak"));
  TEST_ASSERT_TRUE(isValidIdentifier("station-01"));
}

void test_plain_http_base_url_requires_a_host_and_rejects_credentials_and_tls() {
  TEST_ASSERT_TRUE(isValidPlainHttpBaseUrl("http://acquisition-node.local:8765"));
  TEST_ASSERT_TRUE(isValidPlainHttpBaseUrl("http://192.168.1.20"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl(""));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("https://acquisition-node.local"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://user@acquisition-node.local"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://acquisition node.local"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://acquisition-node.local\n"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://acquisition-node.local?token=hidden"));
}

void test_manifest_requires_unique_bounded_instrument_definitions() {
  TEST_ASSERT_FALSE(isValidManifest({}));
  TEST_ASSERT_TRUE(isValidManifest(kManifest));
  TEST_ASSERT_FALSE(isValidManifest({{"", "wind"}}));
  TEST_ASSERT_FALSE(isValidManifest({{"wind", ""}}));
  TEST_ASSERT_FALSE(isValidManifest({{"wind", "wind"}, {"wind", "wind"}}));

  std::vector<InstrumentDefinition> tooMany(kMaxInstrumentsPerNode + 1, {"sensor", "wind"});
  for (std::size_t index = 0; index < tooMany.size(); ++index) {
    tooMany[index].instrumentKey += std::to_string(index);
  }
  TEST_ASSERT_FALSE(isValidManifest(tooMany));
}

void test_node_profile_must_match_manifest_and_use_unique_bindings() {
  NodeProfile profile = validProfile();
  TEST_ASSERT_TRUE(isValidNodeProfile(profile, kDeviceId, kManifest));

  TEST_ASSERT_FALSE(isValidNodeProfile(profile, "another-device", kManifest));
  profile.credential.clear();
  TEST_ASSERT_FALSE(isValidNodeProfile(profile, kDeviceId, kManifest));

  profile = validProfile();
  profile.instruments.pop_back();
  TEST_ASSERT_FALSE(isValidNodeProfile(profile, kDeviceId, kManifest));
  profile = validProfile();
  profile.instruments[1].instrumentKey = profile.instruments[0].instrumentKey;
  TEST_ASSERT_FALSE(isValidNodeProfile(profile, kDeviceId, kManifest));
  profile = validProfile();
  profile.instruments[1].instrumentId = profile.instruments[0].instrumentId;
  TEST_ASSERT_FALSE(isValidNodeProfile(profile, kDeviceId, kManifest));
  profile = validProfile();
  profile.instruments[1].instrumentKey = "not-registered";
  TEST_ASSERT_FALSE(isValidNodeProfile(profile, kDeviceId, kManifest));
}

void test_uuid_format_sets_v4_and_rfc_variant_bits() {
  const std::string value = formatUuidV4({});
  TEST_ASSERT_EQUAL_STRING("00000000-0000-4000-8000-000000000000", value.c_str());
  TEST_ASSERT_TRUE(isValidUuidV4(value));
}

void test_uuid_validation_rejects_bad_shape_version_variant_and_hex() {
  TEST_ASSERT_FALSE(isValidUuidV4(""));
  TEST_ASSERT_FALSE(isValidUuidV4("00000000000040008000000000000000"));
  TEST_ASSERT_FALSE(isValidUuidV4("00000000-0000-5000-8000-000000000000"));
  TEST_ASSERT_FALSE(isValidUuidV4("00000000-0000-4000-7000-000000000000"));
  TEST_ASSERT_FALSE(isValidUuidV4("00000000-0000-4000-8000-00000000000g"));
  TEST_ASSERT_TRUE(isValidUuidV4("00000000-0000-4000-b000-000000000000"));
  TEST_ASSERT_TRUE(isValidUuidV4("AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA"));
}

void test_utc_timestamp_accepts_valid_dates_and_leap_day() {
  TEST_ASSERT_TRUE(isValidUtcTimestamp("2026-11-30T12:00:00Z"));
  TEST_ASSERT_TRUE(isValidUtcTimestamp("2024-02-29T23:59:59Z"));
  TEST_ASSERT_TRUE(isValidUtcTimestamp("2400-02-29T00:00:00Z"));
}

void test_utc_timestamp_rejects_invalid_format_and_calendar_values() {
  TEST_ASSERT_FALSE(isValidUtcTimestamp(""));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2019-12-31T23:59:59Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-00-01T00:00:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-13-01T00:00:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-02-29T00:00:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2100-02-29T00:00:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-04-31T00:00:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-01-01T24:00:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-01-01T00:60:00Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-01-01T00:00:60Z"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-01-01T00:00:00+00:00"));
  TEST_ASSERT_FALSE(isValidUtcTimestamp("2026-0x-01T00:00:00Z"));
}

void test_node_id_uses_the_stable_lowercase_efuse_mac() {
  TEST_ASSERT_EQUAL_STRING("esp32-012345abcdef",
                           formatNodeId(0xAA012345ABCDEFULL).c_str());
}

void test_enrollment_request_encodes_node_and_instrument_manifest() {
  std::string json;
  TEST_ASSERT_TRUE(encodeEnrollmentRequest(kDeviceId, kManifest, json));
  TEST_ASSERT_FALSE(json.empty());

  JsonDocument document;
  TEST_ASSERT_FALSE(deserializeJson(document, json));
  TEST_ASSERT_EQUAL_STRING(kDeviceId.c_str(), document["node_id"].as<const char*>());
  TEST_ASSERT_EQUAL(2, document["instruments"].as<JsonArrayConst>().size());
}

void test_enrollment_request_rejects_invalid_arguments_and_clears_old_output() {
  std::string json = "stale";
  TEST_ASSERT_FALSE(encodeEnrollmentRequest("", kManifest, json));
  TEST_ASSERT_TRUE(json.empty());
  TEST_ASSERT_FALSE(encodeEnrollmentRequest(kDeviceId, {}, json));
}

void test_enrollment_response_decodes_pi_assigned_instrument_ids() {
  NodeProfile profile;
  TEST_ASSERT_TRUE(
      decodeEnrollmentResponse(enrollmentResponse(), kDeviceId, kManifest, profile));
  TEST_ASSERT_EQUAL_STRING(kDeviceId.c_str(), profile.nodeId.c_str());
  TEST_ASSERT_EQUAL_STRING("sensor-temperature", profile.instruments[0].instrumentId.c_str());
  TEST_ASSERT_EQUAL_STRING("sensor-wind", profile.instruments[1].instrumentId.c_str());
}

void test_enrollment_response_rejects_invalid_json_and_wrong_root_shape() {
  NodeProfile profile;
  TEST_ASSERT_FALSE(decodeEnrollmentResponse("", kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse("{", kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse("[]", kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      std::string(kMaxRequestBytes + 1, ' '), kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"x","instruments":[],"extra":1})",
      kDeviceId, kManifest, profile));
}

void test_enrollment_response_rejects_mismatched_identity_and_instrument_manifest() {
  NodeProfile profile;
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"other","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":1,"credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":4,"instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"wind","instrument_id":"a"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"unknown","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a","extra":true},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":4,"instrument_id":"a"},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"temp-humidity","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":"credential","instruments":[{"instrument_key":"temp-humidity","instrument_id":null},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"node_id":"esp32-node-01","credential":" ","instruments":[{"instrument_key":"temp-humidity","instrument_id":"a"},{"instrument_key":"wind","instrument_id":"b"}]})",
      kDeviceId, kManifest, profile));
}

void test_profile_persistence_json_round_trips_and_rejects_corruption() {
  std::string json;
  NodeProfile profile = validProfile();
  TEST_ASSERT_TRUE(encodeNodeProfile(profile, kManifest, json));

  NodeProfile restored;
  TEST_ASSERT_TRUE(decodeNodeProfile(json, kDeviceId, kManifest, restored));
  TEST_ASSERT_EQUAL_STRING(profile.credential.c_str(), restored.credential.c_str());
  TEST_ASSERT_FALSE(decodeNodeProfile("not-json", kDeviceId, kManifest, restored));
  TEST_ASSERT_FALSE(encodeNodeProfile(profile, {}, json));
  TEST_ASSERT_TRUE(json.empty());
}

void test_telemetry_json_encodes_multiple_instruments_with_observations() {
  std::vector<InstrumentBatch> batches = {
      {"sensor-temperature",
       {makeObservation("00000000-0000-4000-8000-000000000001"),
        makeObservation("00000000-0000-4000-8000-000000000002",
                        "relative-humidity", "%RH", 48.2)}},
      {"sensor-wind",
       {makeObservation("00000000-0000-4000-8000-000000000003",
                        "wind-speed", "m/s", 4.2)}},
  };
  std::string json;
  TEST_ASSERT_TRUE(encodeTelemetryPayload(batches, json));

  JsonDocument document;
  TEST_ASSERT_FALSE(deserializeJson(document, json));
  JsonArrayConst sensors = document["instruments"].as<JsonArrayConst>();
  TEST_ASSERT_EQUAL(2, sensors.size());
  TEST_ASSERT_EQUAL_STRING("sensor-temperature",
                           sensors[0]["instrument_id"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("air-temperature",
                           sensors[0]["observations"][0]["n"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("Cel",
                           sensors[0]["observations"][0]["u"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("sensor-wind", sensors[1]["instrument_id"].as<const char*>());
  TEST_ASSERT_FLOAT_WITHIN(0.001f, 4.2f,
                           sensors[1]["observations"][0]["v"].as<float>());
}

void test_telemetry_json_rejects_empty_and_oversized_instrument_batches() {
  std::string json = "old";
  TEST_ASSERT_FALSE(encodeTelemetryPayload({}, json));
  TEST_ASSERT_TRUE(json.empty());
  std::vector<InstrumentBatch> tooMany(kMaxInstrumentsPerNode + 1,
                                   {"sensor", {makeObservation(
                                                  "00000000-0000-4000-8000-000000000001")}});
  TEST_ASSERT_FALSE(encodeTelemetryPayload(tooMany, json));
}

void test_telemetry_json_rejects_duplicate_or_invalid_instrument_identifiers() {
  std::string json;
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"", {makeObservation("00000000-0000-4000-8000-000000000001")}}}, json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"same", {makeObservation("00000000-0000-4000-8000-000000000001")}},
       {"same", {makeObservation("00000000-0000-4000-8000-000000000002")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload({{"sensor", {}}}, json));
}

void test_telemetry_json_rejects_too_many_and_duplicate_observation_ids() {
  std::vector<Observation> readings;
  for (std::size_t index = 0; index <= kMaxObservationsPerRequest; ++index) {
    const std::string suffix = std::to_string(index + 1);
    readings.push_back(makeObservation("00000000-0000-4000-8000-" +
                                       std::string(12 - suffix.size(), '0') + suffix));
  }
  std::string json;
  TEST_ASSERT_FALSE(encodeTelemetryPayload({{"sensor", readings}}, json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeObservation("00000000-0000-4000-8000-000000000001"),
                   makeObservation("00000000-0000-4000-8000-000000000001")}}},
      json));
}

void test_telemetry_json_rejects_invalid_observation_fields() {
  std::string json;
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeObservation("not-a-uuid")}}}, json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeObservation("00000000-0000-4000-8000-000000000001",
                                   "air-temperature", "Cel", 1.0,
                                   "2026-02-30T00:00:00Z")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeObservation("00000000-0000-4000-8000-000000000001", "", "Cel")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeObservation("00000000-0000-4000-8000-000000000001",
                                   "air-temperature", "")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeObservation("00000000-0000-4000-8000-000000000001",
                                   "air-temperature", "Cel",
                                   std::numeric_limits<double>::quiet_NaN())}}},
      json));
}

void test_acquisition_node_loads_a_valid_profile_without_pairing_again() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  store.result = ProfileReadResult::Loaded;
  store.profile = singleSensorProfile();
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, "", {&sensor}, store, api, clock, ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_TRUE(station.isReady());
  TEST_ASSERT_EQUAL(0, api.enrollCount);
  TEST_ASSERT_EQUAL(1, store.loadCount);
  TEST_ASSERT_EQUAL(1, station.manifest().size());
}

void test_acquisition_node_enrolls_and_persists_a_profile_when_none_exists() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  FakeApi api;
  api.enrolledProfile = {kDeviceId, "new-device-credential",
                         {{"temp-humidity", "pi-assigned-sensor"}}};
  api.useCustomEnrolledProfile = true;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_TRUE(station.isReady());
  TEST_ASSERT_EQUAL(1, api.enrollCount);
  TEST_ASSERT_EQUAL_STRING(kPairingToken.c_str(), api.lastPairingToken.c_str());
  TEST_ASSERT_EQUAL(1, store.saveCount);
  TEST_ASSERT_EQUAL_STRING("pi-assigned-sensor", store.profile.instruments[0].instrumentId.c_str());
  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_EQUAL(1, api.enrollCount);
}

void test_acquisition_node_fails_closed_for_invalid_configuration_and_store_errors() {
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});

  AcquisitionNode emptyId("", kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(emptyId.begin());
  AcquisitionNode noSensors(kDeviceId, kPairingToken, {}, store, api, clock, ids);
  TEST_ASSERT_FALSE(noSensors.begin());
  AcquisitionNode nullSensor(kDeviceId, kPairingToken, {nullptr}, store, api, clock, ids);
  TEST_ASSERT_FALSE(nullSensor.begin());
  FakeSensor duplicateKey({"temp-humidity", "wind"});
  AcquisitionNode duplicateManifest(kDeviceId, kPairingToken,
                                   {&sensor, &duplicateKey}, store, api, clock, ids);
  TEST_ASSERT_FALSE(duplicateManifest.begin());

  store.result = ProfileReadResult::Error;
  AcquisitionNode storageError(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(storageError.begin());
  TEST_ASSERT_EQUAL(0, api.enrollCount);
}

void test_acquisition_node_requires_a_valid_pairing_token_for_a_missing_profile() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeClock clock;
  FakeUuidGenerator ids;
  FakeStore store;
  FakeApi api;
  AcquisitionNode noToken(kDeviceId, "", {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(noToken.begin());
  AcquisitionNode shortToken(kDeviceId, "short", {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(shortToken.begin());
  AcquisitionNode paddedToken(kDeviceId, " " + kPairingToken, {&sensor}, store, api, clock,
                             ids);
  TEST_ASSERT_FALSE(paddedToken.begin());
  TEST_ASSERT_EQUAL(0, api.enrollCount);
}

void test_acquisition_node_rejects_failed_enrollment_bad_profiles_and_failed_persistence() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeClock clock;
  FakeUuidGenerator ids;

  FakeStore noSaveStore;
  noSaveStore.saveSucceeds = false;
  FakeApi api;
  AcquisitionNode noSave(kDeviceId, kPairingToken, {&sensor}, noSaveStore, api, clock, ids);
  TEST_ASSERT_FALSE(noSave.begin());
  TEST_ASSERT_FALSE(noSave.isReady());

  FakeStore badProfileStore;
  FakeApi badProfileApi;
  badProfileApi.enrolledProfile = {kDeviceId, "credential", {{"temp-humidity", ""}}};
  badProfileApi.useCustomEnrolledProfile = true;
  AcquisitionNode badProfile(kDeviceId, kPairingToken, {&sensor}, badProfileStore,
                            badProfileApi, clock, ids);
  TEST_ASSERT_FALSE(badProfile.begin());

  FakeStore failedStore;
  FakeApi failedApi;
  failedApi.enrollSucceeds = false;
  AcquisitionNode failedEnrollment(kDeviceId, kPairingToken, {&sensor}, failedStore,
                                  failedApi, clock, ids);
  TEST_ASSERT_FALSE(failedEnrollment.begin());

  FakeStore storedBadStore;
  storedBadStore.result = ProfileReadResult::Loaded;
  storedBadStore.profile = validProfile();
  storedBadStore.profile.nodeId = "other-device";
  FakeApi unusedApi;
  AcquisitionNode storedBad(kDeviceId, "", {&sensor}, storedBadStore, unusedApi, clock,
                            ids);
  TEST_ASSERT_FALSE(storedBad.begin());
}

void test_acquisition_node_does_not_collect_before_ready_or_before_clock_sync() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, sensor.readCount);
  TEST_ASSERT_TRUE(station.begin());

  clock.synchronized = false;
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, sensor.readCount);
  TEST_ASSERT_FALSE(station.hasPendingObservations());
  clock.synchronized = true;
  clock.timestamp = "invalid";
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, sensor.readCount);
}

void test_acquisition_node_skips_failed_or_empty_instrument_reads_without_posting() {
  FakeSensor failed({"temp-humidity", "temperature_humidity"});
  failed.readSucceeds = false;
  FakeSensor empty({"wind", "wind"}, {});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&failed, &empty}, store, api, clock, ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, api.sendCount);
  TEST_ASSERT_FALSE(station.hasPendingObservations());
}

void test_acquisition_node_posts_valid_observations_using_pi_instrument_ids() {
  FakeSensor temperature({"temp-humidity", "temperature_humidity"});
  FakeSensor wind({"wind", "wind"}, {{"wind-speed", "m/s", 4.2}});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&temperature, &wind}, store, api, clock,
                         ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_TRUE(station.tick());
  TEST_ASSERT_EQUAL(1, api.sendCount);
  TEST_ASSERT_EQUAL(2, api.sentBatches[0].size());
  TEST_ASSERT_EQUAL_STRING("pi-temp-humidity",
                           api.sentBatches[0][0].instrumentId.c_str());
  TEST_ASSERT_EQUAL_STRING("pi-wind", api.sentBatches[0][1].instrumentId.c_str());
  TEST_ASSERT_EQUAL_STRING(kTimestamp.c_str(),
                           api.sentBatches[0][0].observations[0].observedAt.c_str());
  TEST_ASSERT_FALSE(station.hasPendingObservations());
}

void test_acquisition_node_retries_the_identical_pending_batch_after_a_failed_post() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  FakeApi api;
  api.sendStatuses = {503, 503, 202};
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_TRUE(station.begin());

  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_TRUE(station.hasPendingObservations());
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_TRUE(station.hasPendingObservations());
  TEST_ASSERT_EQUAL(1, sensor.readCount);
  TEST_ASSERT_EQUAL(2, api.sendCount);
  TEST_ASSERT_EQUAL_STRING(
      api.sentBatches[0][0].observations[0].id.c_str(),
      api.sentBatches[1][0].observations[0].id.c_str());
  TEST_ASSERT_TRUE(station.tick());
  TEST_ASSERT_EQUAL(3, api.sendCount);
  TEST_ASSERT_EQUAL_STRING(
      api.sentBatches[0][0].observations[0].id.c_str(),
      api.sentBatches[2][0].observations[0].id.c_str());
  TEST_ASSERT_FALSE(station.hasPendingObservations());
}

void test_acquisition_node_rejects_invalid_observations_and_duplicate_ids() {
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;

  FakeSensor invalidName({"temp-humidity", "temperature_humidity"},
                         {{"", "Cel", 20}});
  AcquisitionNode badName(kDeviceId, kPairingToken, {&invalidName}, store, api, clock, ids);
  TEST_ASSERT_TRUE(badName.begin());
  TEST_ASSERT_FALSE(badName.tick());

  FakeSensor nonFinite({"temp-humidity", "temperature_humidity"},
                       {{"air-temperature", "Cel",
                         std::numeric_limits<double>::infinity()}});
  FakeStore nonFiniteStore;
  FakeApi nonFiniteApi;
  AcquisitionNode badValue(kDeviceId, kPairingToken, {&nonFinite}, nonFiniteStore,
                          nonFiniteApi, clock, ids);
  TEST_ASSERT_TRUE(badValue.begin());
  TEST_ASSERT_FALSE(badValue.tick());

  FakeSensor valid({"temp-humidity", "temperature_humidity"},
                   {{"air-temperature", "Cel", 20}});
  FakeStore badIdStore;
  FakeApi badIdApi;
  FakeUuidGenerator badId;
  badId.ids = {"not-a-uuid"};
  AcquisitionNode invalidId(kDeviceId, kPairingToken, {&valid}, badIdStore, badIdApi,
                           clock, badId);
  TEST_ASSERT_TRUE(invalidId.begin());
  TEST_ASSERT_FALSE(invalidId.tick());

  FakeStore duplicateStore;
  FakeApi duplicateApi;
  FakeUuidGenerator duplicateIds;
  duplicateIds.ids = {"00000000-0000-4000-8000-000000000001",
                      "00000000-0000-4000-8000-000000000001"};
  FakeSensor twoReadings({"temp-humidity", "temperature_humidity"});
  AcquisitionNode duplicate(kDeviceId, kPairingToken, {&twoReadings}, duplicateStore,
                           duplicateApi, clock, duplicateIds);
  TEST_ASSERT_TRUE(duplicate.begin());
  TEST_ASSERT_FALSE(duplicate.tick());
}

void test_acquisition_node_rejects_an_instrument_manifest_changed_after_enrollment() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"},
                    {{"air-temperature", "Cel", 20}});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_TRUE(station.begin());
  sensor.definition_.instrumentKey = "changed-key";
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, api.sendCount);
}

void test_acquisition_node_rejects_more_observations_than_the_request_limit() {
  std::vector<StreamReading> tooMany(kMaxObservationsPerRequest + 1,
                               {"air-temperature", "Cel", 20});
  FakeSensor sensor({"temp-humidity", "temperature_humidity"}, tooMany);
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  AcquisitionNode station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, api.sendCount);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_identifier_rejects_empty_oversized_whitespace_and_control_values);
  RUN_TEST(test_plain_http_base_url_requires_a_host_and_rejects_credentials_and_tls);
  RUN_TEST(test_manifest_requires_unique_bounded_instrument_definitions);
  RUN_TEST(test_node_profile_must_match_manifest_and_use_unique_bindings);
  RUN_TEST(test_uuid_format_sets_v4_and_rfc_variant_bits);
  RUN_TEST(test_uuid_validation_rejects_bad_shape_version_variant_and_hex);
  RUN_TEST(test_utc_timestamp_accepts_valid_dates_and_leap_day);
  RUN_TEST(test_utc_timestamp_rejects_invalid_format_and_calendar_values);
  RUN_TEST(test_node_id_uses_the_stable_lowercase_efuse_mac);
  RUN_TEST(test_enrollment_request_encodes_node_and_instrument_manifest);
  RUN_TEST(test_enrollment_request_rejects_invalid_arguments_and_clears_old_output);
  RUN_TEST(test_enrollment_response_decodes_pi_assigned_instrument_ids);
  RUN_TEST(test_enrollment_response_rejects_invalid_json_and_wrong_root_shape);
  RUN_TEST(test_enrollment_response_rejects_mismatched_identity_and_instrument_manifest);
  RUN_TEST(test_profile_persistence_json_round_trips_and_rejects_corruption);
  RUN_TEST(test_telemetry_json_encodes_multiple_instruments_with_observations);
  RUN_TEST(test_telemetry_json_rejects_empty_and_oversized_instrument_batches);
  RUN_TEST(test_telemetry_json_rejects_duplicate_or_invalid_instrument_identifiers);
  RUN_TEST(test_telemetry_json_rejects_too_many_and_duplicate_observation_ids);
  RUN_TEST(test_telemetry_json_rejects_invalid_observation_fields);
  RUN_TEST(test_acquisition_node_loads_a_valid_profile_without_pairing_again);
  RUN_TEST(test_acquisition_node_enrolls_and_persists_a_profile_when_none_exists);
  RUN_TEST(test_acquisition_node_fails_closed_for_invalid_configuration_and_store_errors);
  RUN_TEST(test_acquisition_node_requires_a_valid_pairing_token_for_a_missing_profile);
  RUN_TEST(test_acquisition_node_rejects_failed_enrollment_bad_profiles_and_failed_persistence);
  RUN_TEST(test_acquisition_node_does_not_collect_before_ready_or_before_clock_sync);
  RUN_TEST(test_acquisition_node_skips_failed_or_empty_instrument_reads_without_posting);
  RUN_TEST(test_acquisition_node_posts_valid_observations_using_pi_instrument_ids);
  RUN_TEST(test_acquisition_node_retries_the_identical_pending_batch_after_a_failed_post);
  RUN_TEST(test_acquisition_node_rejects_invalid_observations_and_duplicate_ids);
  RUN_TEST(test_acquisition_node_rejects_an_instrument_manifest_changed_after_enrollment);
  RUN_TEST(test_acquisition_node_rejects_more_observations_than_the_request_limit);
  return UNITY_END();
}
