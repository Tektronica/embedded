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
#include "core/WeatherStation.h"

using namespace weather_station;

namespace {

const std::string kDeviceId = "esp32-node-01";
const std::string kTimestamp = "2026-11-30T12:00:00Z";
const std::string kPairingToken = "0123456789abcdef0123456789abcdef";
const std::vector<SensorDefinition> kManifest = {
    {"temp-humidity", "temperature_humidity"},
    {"wind", "wind"},
};

DeviceProfile validProfile() {
  return {kDeviceId, "device-credential-0123456789abcdef",
          {{"temp-humidity", "sensor-temperature"},
           {"wind", "sensor-wind"}}};
}

DeviceProfile singleSensorProfile() {
  return {kDeviceId, "device-credential-0123456789abcdef",
          {{"temp-humidity", "sensor-temperature"}}};
}

Measurement makeMeasurement(const std::string& id, const std::string& name = "air-temperature",
                            const std::string& unit = "Cel", double value = 21.5,
                            const std::string& timestamp = kTimestamp) {
  return {id, timestamp, name, unit, value};
}

std::string enrollmentResponse() {
  return R"({"device_id":"esp32-node-01","credential":"device-credential-0123456789abcdef","sensors":[{"sensor_key":"temp-humidity","sensor_id":"sensor-temperature"},{"sensor_key":"wind","sensor_id":"sensor-wind"}]})";
}

class FakeSensor final : public SensorSource {
 public:
  explicit FakeSensor(SensorDefinition value,
                      std::vector<Reading> sample = {
                          {"air-temperature", "Cel", 21.5},
                          {"relative-humidity", "%RH", 48.2}})
      : definition_(std::move(value)), sample_(std::move(sample)) {}

  const SensorDefinition& definition() const override {
    return definition_;
  }

  bool read(std::vector<Reading>& readings) override {
    ++readCount;
    readings = sample_;
    return readSucceeds;
  }

  SensorDefinition definition_;
  std::vector<Reading> sample_;
  bool readSucceeds = true;
  int readCount = 0;
};

class FakeStore final : public ProfileStore {
 public:
  ProfileReadResult load(DeviceProfile& output) override {
    ++loadCount;
    if (result == ProfileReadResult::Loaded) output = profile;
    return result;
  }

  bool save(const DeviceProfile& value) override {
    ++saveCount;
    if (saveSucceeds) profile = value;
    return saveSucceeds;
  }

  ProfileReadResult result = ProfileReadResult::Missing;
  DeviceProfile profile;
  bool saveSucceeds = true;
  int loadCount = 0;
  int saveCount = 0;
};

class FakeApi final : public RemoteApi {
 public:
  bool enroll(const std::string& requestedDeviceId, const std::string& token,
              const std::vector<SensorDefinition>& requestedManifest,
              DeviceProfile& output) override {
    ++enrollCount;
    lastDeviceId = requestedDeviceId;
    lastPairingToken = token;
    lastManifest = requestedManifest;
    if (!enrollSucceeds) return false;
    if (useCustomEnrolledProfile) {
      output = enrolledProfile;
    } else {
      output.deviceId = requestedDeviceId;
      output.credential = "device-credential-0123456789abcdef";
      for (const SensorDefinition& sensor : requestedManifest) {
        output.sensors.push_back({sensor.key, "pi-" + sensor.key});
      }
    }
    return true;
  }

  int send(const DeviceProfile& sentProfile,
           const std::vector<SensorBatch>& sentMeasurements) override {
    ++sendCount;
    lastProfile = sentProfile;
    sentBatches.push_back(sentMeasurements);
    if (sendStatuses.empty()) return nextStatus;
    const int status = sendStatuses.front();
    sendStatuses.erase(sendStatuses.begin());
    return status;
  }

  bool enrollSucceeds = true;
  DeviceProfile enrolledProfile;
  bool useCustomEnrolledProfile = false;
  std::vector<int> sendStatuses;
  int nextStatus = 202;
  int enrollCount = 0;
  int sendCount = 0;
  std::string lastDeviceId;
  std::string lastPairingToken;
  std::vector<SensorDefinition> lastManifest;
  DeviceProfile lastProfile;
  std::vector<std::vector<SensorBatch>> sentBatches;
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
  TEST_ASSERT_TRUE(isValidPlainHttpBaseUrl("http://weather-station.local:8765"));
  TEST_ASSERT_TRUE(isValidPlainHttpBaseUrl("http://192.168.1.20"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl(""));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("https://weather-station.local"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://user@weather-station.local"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://weather station.local"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://weather-station.local\n"));
  TEST_ASSERT_FALSE(isValidPlainHttpBaseUrl("http://weather-station.local?token=hidden"));
}

void test_manifest_requires_unique_bounded_sensor_definitions() {
  TEST_ASSERT_FALSE(isValidManifest({}));
  TEST_ASSERT_TRUE(isValidManifest(kManifest));
  TEST_ASSERT_FALSE(isValidManifest({{"", "wind"}}));
  TEST_ASSERT_FALSE(isValidManifest({{"wind", ""}}));
  TEST_ASSERT_FALSE(isValidManifest({{"wind", "wind"}, {"wind", "wind"}}));

  std::vector<SensorDefinition> tooMany(kMaxSensorsPerDevice + 1, {"sensor", "wind"});
  for (std::size_t index = 0; index < tooMany.size(); ++index) {
    tooMany[index].key += std::to_string(index);
  }
  TEST_ASSERT_FALSE(isValidManifest(tooMany));
}

void test_device_profile_must_match_manifest_and_use_unique_bindings() {
  DeviceProfile profile = validProfile();
  TEST_ASSERT_TRUE(isValidDeviceProfile(profile, kDeviceId, kManifest));

  TEST_ASSERT_FALSE(isValidDeviceProfile(profile, "another-device", kManifest));
  profile.credential.clear();
  TEST_ASSERT_FALSE(isValidDeviceProfile(profile, kDeviceId, kManifest));

  profile = validProfile();
  profile.sensors.pop_back();
  TEST_ASSERT_FALSE(isValidDeviceProfile(profile, kDeviceId, kManifest));
  profile = validProfile();
  profile.sensors[1].key = profile.sensors[0].key;
  TEST_ASSERT_FALSE(isValidDeviceProfile(profile, kDeviceId, kManifest));
  profile = validProfile();
  profile.sensors[1].sensorId = profile.sensors[0].sensorId;
  TEST_ASSERT_FALSE(isValidDeviceProfile(profile, kDeviceId, kManifest));
  profile = validProfile();
  profile.sensors[1].key = "not-registered";
  TEST_ASSERT_FALSE(isValidDeviceProfile(profile, kDeviceId, kManifest));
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

void test_device_id_uses_the_stable_lowercase_efuse_mac() {
  TEST_ASSERT_EQUAL_STRING("esp32-012345abcdef",
                           formatDeviceId(0xAA012345ABCDEFULL).c_str());
}

void test_enrollment_request_encodes_device_and_sensor_manifest() {
  std::string json;
  TEST_ASSERT_TRUE(encodeEnrollmentRequest(kDeviceId, kManifest, json));
  TEST_ASSERT_FALSE(json.empty());

  JsonDocument document;
  TEST_ASSERT_FALSE(deserializeJson(document, json));
  TEST_ASSERT_EQUAL_STRING(kDeviceId.c_str(), document["device_id"].as<const char*>());
  TEST_ASSERT_EQUAL(2, document["sensors"].as<JsonArrayConst>().size());
}

void test_enrollment_request_rejects_invalid_arguments_and_clears_old_output() {
  std::string json = "stale";
  TEST_ASSERT_FALSE(encodeEnrollmentRequest("", kManifest, json));
  TEST_ASSERT_TRUE(json.empty());
  TEST_ASSERT_FALSE(encodeEnrollmentRequest(kDeviceId, {}, json));
}

void test_enrollment_response_decodes_pi_assigned_sensor_ids() {
  DeviceProfile profile;
  TEST_ASSERT_TRUE(
      decodeEnrollmentResponse(enrollmentResponse(), kDeviceId, kManifest, profile));
  TEST_ASSERT_EQUAL_STRING(kDeviceId.c_str(), profile.deviceId.c_str());
  TEST_ASSERT_EQUAL_STRING("sensor-temperature", profile.sensors[0].sensorId.c_str());
  TEST_ASSERT_EQUAL_STRING("sensor-wind", profile.sensors[1].sensorId.c_str());
}

void test_enrollment_response_rejects_invalid_json_and_wrong_root_shape() {
  DeviceProfile profile;
  TEST_ASSERT_FALSE(decodeEnrollmentResponse("", kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse("{", kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse("[]", kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      std::string(kMaxRequestBytes + 1, ' '), kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"x","sensors":[],"extra":1})",
      kDeviceId, kManifest, profile));
}

void test_enrollment_response_rejects_mismatched_identity_and_sensor_manifest() {
  DeviceProfile profile;
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"other","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":1,"credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":4,"sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"wind","sensor_id":"a"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"unknown","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a","extra":true},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":4,"sensor_id":"a"},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"temp-humidity","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":"credential","sensors":[{"sensor_key":"temp-humidity","sensor_id":null},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
  TEST_ASSERT_FALSE(decodeEnrollmentResponse(
      R"({"device_id":"esp32-node-01","credential":" ","sensors":[{"sensor_key":"temp-humidity","sensor_id":"a"},{"sensor_key":"wind","sensor_id":"b"}]})",
      kDeviceId, kManifest, profile));
}

void test_profile_persistence_json_round_trips_and_rejects_corruption() {
  std::string json;
  DeviceProfile profile = validProfile();
  TEST_ASSERT_TRUE(encodeDeviceProfile(profile, kManifest, json));

  DeviceProfile restored;
  TEST_ASSERT_TRUE(decodeDeviceProfile(json, kDeviceId, kManifest, restored));
  TEST_ASSERT_EQUAL_STRING(profile.credential.c_str(), restored.credential.c_str());
  TEST_ASSERT_FALSE(decodeDeviceProfile("not-json", kDeviceId, kManifest, restored));
  TEST_ASSERT_FALSE(encodeDeviceProfile(profile, {}, json));
  TEST_ASSERT_TRUE(json.empty());
}

void test_telemetry_json_encodes_multiple_sensors_with_senml_records() {
  std::vector<SensorBatch> batches = {
      {"sensor-temperature",
       {makeMeasurement("00000000-0000-4000-8000-000000000001"),
        makeMeasurement("00000000-0000-4000-8000-000000000002",
                        "relative-humidity", "%RH", 48.2)}},
      {"sensor-wind",
       {makeMeasurement("00000000-0000-4000-8000-000000000003",
                        "wind-speed", "m/s", 4.2)}},
  };
  std::string json;
  TEST_ASSERT_TRUE(encodeTelemetryPayload(batches, json));

  JsonDocument document;
  TEST_ASSERT_FALSE(deserializeJson(document, json));
  JsonArrayConst sensors = document["sensors"].as<JsonArrayConst>();
  TEST_ASSERT_EQUAL(2, sensors.size());
  TEST_ASSERT_EQUAL_STRING("sensor-temperature",
                           sensors[0]["sensor_id"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("air-temperature",
                           sensors[0]["measurements"][0]["n"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("Cel",
                           sensors[0]["measurements"][0]["u"].as<const char*>());
  TEST_ASSERT_EQUAL_STRING("sensor-wind", sensors[1]["sensor_id"].as<const char*>());
  TEST_ASSERT_FLOAT_WITHIN(0.001f, 4.2f,
                           sensors[1]["measurements"][0]["v"].as<float>());
}

void test_telemetry_json_rejects_empty_and_oversized_sensor_batches() {
  std::string json = "old";
  TEST_ASSERT_FALSE(encodeTelemetryPayload({}, json));
  TEST_ASSERT_TRUE(json.empty());
  std::vector<SensorBatch> tooMany(kMaxSensorsPerDevice + 1,
                                   {"sensor", {makeMeasurement(
                                                  "00000000-0000-4000-8000-000000000001")}});
  TEST_ASSERT_FALSE(encodeTelemetryPayload(tooMany, json));
}

void test_telemetry_json_rejects_duplicate_or_invalid_sensor_identifiers() {
  std::string json;
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"", {makeMeasurement("00000000-0000-4000-8000-000000000001")}}}, json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"same", {makeMeasurement("00000000-0000-4000-8000-000000000001")}},
       {"same", {makeMeasurement("00000000-0000-4000-8000-000000000002")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload({{"sensor", {}}}, json));
}

void test_telemetry_json_rejects_too_many_and_duplicate_measurement_ids() {
  std::vector<Measurement> readings;
  for (std::size_t index = 0; index <= kMaxMeasurementsPerRequest; ++index) {
    const std::string suffix = std::to_string(index + 1);
    readings.push_back(makeMeasurement("00000000-0000-4000-8000-" +
                                       std::string(12 - suffix.size(), '0') + suffix));
  }
  std::string json;
  TEST_ASSERT_FALSE(encodeTelemetryPayload({{"sensor", readings}}, json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeMeasurement("00000000-0000-4000-8000-000000000001"),
                   makeMeasurement("00000000-0000-4000-8000-000000000001")}}},
      json));
}

void test_telemetry_json_rejects_invalid_measurement_fields() {
  std::string json;
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeMeasurement("not-a-uuid")}}}, json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeMeasurement("00000000-0000-4000-8000-000000000001",
                                   "air-temperature", "Cel", 1.0,
                                   "2026-02-30T00:00:00Z")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeMeasurement("00000000-0000-4000-8000-000000000001", "", "Cel")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeMeasurement("00000000-0000-4000-8000-000000000001",
                                   "air-temperature", "")}}},
      json));
  TEST_ASSERT_FALSE(encodeTelemetryPayload(
      {{"sensor", {makeMeasurement("00000000-0000-4000-8000-000000000001",
                                   "air-temperature", "Cel",
                                   std::numeric_limits<double>::quiet_NaN())}}},
      json));
}

void test_station_loads_a_valid_profile_without_pairing_again() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  store.result = ProfileReadResult::Loaded;
  store.profile = singleSensorProfile();
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, "", {&sensor}, store, api, clock, ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_TRUE(station.isReady());
  TEST_ASSERT_EQUAL(0, api.enrollCount);
  TEST_ASSERT_EQUAL(1, store.loadCount);
  TEST_ASSERT_EQUAL(1, station.manifest().size());
}

void test_station_enrolls_and_persists_a_profile_when_none_exists() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  FakeApi api;
  api.enrolledProfile = {kDeviceId, "new-device-credential",
                         {{"temp-humidity", "pi-assigned-sensor"}}};
  api.useCustomEnrolledProfile = true;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_TRUE(station.isReady());
  TEST_ASSERT_EQUAL(1, api.enrollCount);
  TEST_ASSERT_EQUAL_STRING(kPairingToken.c_str(), api.lastPairingToken.c_str());
  TEST_ASSERT_EQUAL(1, store.saveCount);
  TEST_ASSERT_EQUAL_STRING("pi-assigned-sensor", store.profile.sensors[0].sensorId.c_str());
  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_EQUAL(1, api.enrollCount);
}

void test_station_fails_closed_for_invalid_configuration_and_store_errors() {
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});

  WeatherStation emptyId("", kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(emptyId.begin());
  WeatherStation noSensors(kDeviceId, kPairingToken, {}, store, api, clock, ids);
  TEST_ASSERT_FALSE(noSensors.begin());
  WeatherStation nullSensor(kDeviceId, kPairingToken, {nullptr}, store, api, clock, ids);
  TEST_ASSERT_FALSE(nullSensor.begin());
  FakeSensor duplicateKey({"temp-humidity", "wind"});
  WeatherStation duplicateManifest(kDeviceId, kPairingToken,
                                   {&sensor, &duplicateKey}, store, api, clock, ids);
  TEST_ASSERT_FALSE(duplicateManifest.begin());

  store.result = ProfileReadResult::Error;
  WeatherStation storageError(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(storageError.begin());
  TEST_ASSERT_EQUAL(0, api.enrollCount);
}

void test_station_requires_a_valid_pairing_token_for_a_missing_profile() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeClock clock;
  FakeUuidGenerator ids;
  FakeStore store;
  FakeApi api;
  WeatherStation noToken(kDeviceId, "", {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(noToken.begin());
  WeatherStation shortToken(kDeviceId, "short", {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(shortToken.begin());
  WeatherStation paddedToken(kDeviceId, " " + kPairingToken, {&sensor}, store, api, clock,
                             ids);
  TEST_ASSERT_FALSE(paddedToken.begin());
  TEST_ASSERT_EQUAL(0, api.enrollCount);
}

void test_station_rejects_failed_enrollment_bad_profiles_and_failed_persistence() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeClock clock;
  FakeUuidGenerator ids;

  FakeStore noSaveStore;
  noSaveStore.saveSucceeds = false;
  FakeApi api;
  WeatherStation noSave(kDeviceId, kPairingToken, {&sensor}, noSaveStore, api, clock, ids);
  TEST_ASSERT_FALSE(noSave.begin());
  TEST_ASSERT_FALSE(noSave.isReady());

  FakeStore badProfileStore;
  FakeApi badProfileApi;
  badProfileApi.enrolledProfile = {kDeviceId, "credential", {{"temp-humidity", ""}}};
  badProfileApi.useCustomEnrolledProfile = true;
  WeatherStation badProfile(kDeviceId, kPairingToken, {&sensor}, badProfileStore,
                            badProfileApi, clock, ids);
  TEST_ASSERT_FALSE(badProfile.begin());

  FakeStore failedStore;
  FakeApi failedApi;
  failedApi.enrollSucceeds = false;
  WeatherStation failedEnrollment(kDeviceId, kPairingToken, {&sensor}, failedStore,
                                  failedApi, clock, ids);
  TEST_ASSERT_FALSE(failedEnrollment.begin());

  FakeStore storedBadStore;
  storedBadStore.result = ProfileReadResult::Loaded;
  storedBadStore.profile = validProfile();
  storedBadStore.profile.deviceId = "other-device";
  FakeApi unusedApi;
  WeatherStation storedBad(kDeviceId, "", {&sensor}, storedBadStore, unusedApi, clock,
                            ids);
  TEST_ASSERT_FALSE(storedBad.begin());
}

void test_station_does_not_collect_before_ready_or_before_clock_sync() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, sensor.readCount);
  TEST_ASSERT_TRUE(station.begin());

  clock.synchronized = false;
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, sensor.readCount);
  TEST_ASSERT_FALSE(station.hasPendingMeasurements());
  clock.synchronized = true;
  clock.timestamp = "invalid";
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, sensor.readCount);
}

void test_station_skips_failed_or_empty_sensor_reads_without_posting() {
  FakeSensor failed({"temp-humidity", "temperature_humidity"});
  failed.readSucceeds = false;
  FakeSensor empty({"wind", "wind"}, {});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&failed, &empty}, store, api, clock, ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, api.sendCount);
  TEST_ASSERT_FALSE(station.hasPendingMeasurements());
}

void test_station_posts_valid_readings_using_pi_sensor_ids() {
  FakeSensor temperature({"temp-humidity", "temperature_humidity"});
  FakeSensor wind({"wind", "wind"}, {{"wind-speed", "m/s", 4.2}});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&temperature, &wind}, store, api, clock,
                         ids);

  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_TRUE(station.tick());
  TEST_ASSERT_EQUAL(1, api.sendCount);
  TEST_ASSERT_EQUAL(2, api.sentBatches[0].size());
  TEST_ASSERT_EQUAL_STRING("pi-temp-humidity",
                           api.sentBatches[0][0].sensorId.c_str());
  TEST_ASSERT_EQUAL_STRING("pi-wind", api.sentBatches[0][1].sensorId.c_str());
  TEST_ASSERT_EQUAL_STRING(kTimestamp.c_str(),
                           api.sentBatches[0][0].measurements[0].observedAt.c_str());
  TEST_ASSERT_FALSE(station.hasPendingMeasurements());
}

void test_station_retries_the_identical_pending_batch_after_a_failed_post() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"});
  FakeStore store;
  FakeApi api;
  api.sendStatuses = {503, 503, 202};
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_TRUE(station.begin());

  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_TRUE(station.hasPendingMeasurements());
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_TRUE(station.hasPendingMeasurements());
  TEST_ASSERT_EQUAL(1, sensor.readCount);
  TEST_ASSERT_EQUAL(2, api.sendCount);
  TEST_ASSERT_EQUAL_STRING(
      api.sentBatches[0][0].measurements[0].id.c_str(),
      api.sentBatches[1][0].measurements[0].id.c_str());
  TEST_ASSERT_TRUE(station.tick());
  TEST_ASSERT_EQUAL(3, api.sendCount);
  TEST_ASSERT_EQUAL_STRING(
      api.sentBatches[0][0].measurements[0].id.c_str(),
      api.sentBatches[2][0].measurements[0].id.c_str());
  TEST_ASSERT_FALSE(station.hasPendingMeasurements());
}

void test_station_rejects_invalid_readings_uuids_and_duplicate_measurement_ids() {
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;

  FakeSensor invalidName({"temp-humidity", "temperature_humidity"},
                         {{"", "Cel", 20}});
  WeatherStation badName(kDeviceId, kPairingToken, {&invalidName}, store, api, clock, ids);
  TEST_ASSERT_TRUE(badName.begin());
  TEST_ASSERT_FALSE(badName.tick());

  FakeSensor nonFinite({"temp-humidity", "temperature_humidity"},
                       {{"air-temperature", "Cel",
                         std::numeric_limits<double>::infinity()}});
  FakeStore nonFiniteStore;
  FakeApi nonFiniteApi;
  WeatherStation badValue(kDeviceId, kPairingToken, {&nonFinite}, nonFiniteStore,
                          nonFiniteApi, clock, ids);
  TEST_ASSERT_TRUE(badValue.begin());
  TEST_ASSERT_FALSE(badValue.tick());

  FakeSensor valid({"temp-humidity", "temperature_humidity"},
                   {{"air-temperature", "Cel", 20}});
  FakeStore badIdStore;
  FakeApi badIdApi;
  FakeUuidGenerator badId;
  badId.ids = {"not-a-uuid"};
  WeatherStation invalidId(kDeviceId, kPairingToken, {&valid}, badIdStore, badIdApi,
                           clock, badId);
  TEST_ASSERT_TRUE(invalidId.begin());
  TEST_ASSERT_FALSE(invalidId.tick());

  FakeStore duplicateStore;
  FakeApi duplicateApi;
  FakeUuidGenerator duplicateIds;
  duplicateIds.ids = {"00000000-0000-4000-8000-000000000001",
                      "00000000-0000-4000-8000-000000000001"};
  FakeSensor twoReadings({"temp-humidity", "temperature_humidity"});
  WeatherStation duplicate(kDeviceId, kPairingToken, {&twoReadings}, duplicateStore,
                           duplicateApi, clock, duplicateIds);
  TEST_ASSERT_TRUE(duplicate.begin());
  TEST_ASSERT_FALSE(duplicate.tick());
}

void test_station_rejects_a_sensor_manifest_changed_after_enrollment() {
  FakeSensor sensor({"temp-humidity", "temperature_humidity"},
                    {{"air-temperature", "Cel", 20}});
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_TRUE(station.begin());
  sensor.definition_.key = "changed-key";
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, api.sendCount);
}

void test_station_rejects_more_measurements_than_the_request_limit() {
  std::vector<Reading> tooMany(kMaxMeasurementsPerRequest + 1,
                               {"air-temperature", "Cel", 20});
  FakeSensor sensor({"temp-humidity", "temperature_humidity"}, tooMany);
  FakeStore store;
  FakeApi api;
  FakeClock clock;
  FakeUuidGenerator ids;
  WeatherStation station(kDeviceId, kPairingToken, {&sensor}, store, api, clock, ids);
  TEST_ASSERT_TRUE(station.begin());
  TEST_ASSERT_FALSE(station.tick());
  TEST_ASSERT_EQUAL(0, api.sendCount);
}

int main(int, char**) {
  UNITY_BEGIN();
  RUN_TEST(test_identifier_rejects_empty_oversized_whitespace_and_control_values);
  RUN_TEST(test_plain_http_base_url_requires_a_host_and_rejects_credentials_and_tls);
  RUN_TEST(test_manifest_requires_unique_bounded_sensor_definitions);
  RUN_TEST(test_device_profile_must_match_manifest_and_use_unique_bindings);
  RUN_TEST(test_uuid_format_sets_v4_and_rfc_variant_bits);
  RUN_TEST(test_uuid_validation_rejects_bad_shape_version_variant_and_hex);
  RUN_TEST(test_utc_timestamp_accepts_valid_dates_and_leap_day);
  RUN_TEST(test_utc_timestamp_rejects_invalid_format_and_calendar_values);
  RUN_TEST(test_device_id_uses_the_stable_lowercase_efuse_mac);
  RUN_TEST(test_enrollment_request_encodes_device_and_sensor_manifest);
  RUN_TEST(test_enrollment_request_rejects_invalid_arguments_and_clears_old_output);
  RUN_TEST(test_enrollment_response_decodes_pi_assigned_sensor_ids);
  RUN_TEST(test_enrollment_response_rejects_invalid_json_and_wrong_root_shape);
  RUN_TEST(test_enrollment_response_rejects_mismatched_identity_and_sensor_manifest);
  RUN_TEST(test_profile_persistence_json_round_trips_and_rejects_corruption);
  RUN_TEST(test_telemetry_json_encodes_multiple_sensors_with_senml_records);
  RUN_TEST(test_telemetry_json_rejects_empty_and_oversized_sensor_batches);
  RUN_TEST(test_telemetry_json_rejects_duplicate_or_invalid_sensor_identifiers);
  RUN_TEST(test_telemetry_json_rejects_too_many_and_duplicate_measurement_ids);
  RUN_TEST(test_telemetry_json_rejects_invalid_measurement_fields);
  RUN_TEST(test_station_loads_a_valid_profile_without_pairing_again);
  RUN_TEST(test_station_enrolls_and_persists_a_profile_when_none_exists);
  RUN_TEST(test_station_fails_closed_for_invalid_configuration_and_store_errors);
  RUN_TEST(test_station_requires_a_valid_pairing_token_for_a_missing_profile);
  RUN_TEST(test_station_rejects_failed_enrollment_bad_profiles_and_failed_persistence);
  RUN_TEST(test_station_does_not_collect_before_ready_or_before_clock_sync);
  RUN_TEST(test_station_skips_failed_or_empty_sensor_reads_without_posting);
  RUN_TEST(test_station_posts_valid_readings_using_pi_sensor_ids);
  RUN_TEST(test_station_retries_the_identical_pending_batch_after_a_failed_post);
  RUN_TEST(test_station_rejects_invalid_readings_uuids_and_duplicate_measurement_ids);
  RUN_TEST(test_station_rejects_a_sensor_manifest_changed_after_enrollment);
  RUN_TEST(test_station_rejects_more_measurements_than_the_request_limit);
  return UNITY_END();
}
