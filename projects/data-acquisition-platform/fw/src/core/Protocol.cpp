#include "Protocol.h"

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <set>

namespace data_acquisition {
namespace {

bool isHexDigit(char value) {
  return (value >= '0' && value <= '9') || (value >= 'a' && value <= 'f') ||
         (value >= 'A' && value <= 'F');
}

bool isWhitespace(char value) {
  return std::isspace(static_cast<unsigned char>(value)) != 0;
}

bool containsControlCharacter(const std::string& value) {
  return std::any_of(value.begin(), value.end(), [](char character) {
    return std::iscntrl(static_cast<unsigned char>(character)) != 0;
  });
}

bool allDigits(const std::string& value, std::size_t start, std::size_t count) {
  return std::all_of(value.begin() + start, value.begin() + start + count,
                     [](char character) {
                       return character >= '0' && character <= '9';
                     });
}

int parseDigits(const std::string& value, std::size_t start, std::size_t count) {
  int result = 0;
  for (std::size_t index = start; index < start + count; ++index) {
    result = result * 10 + value[index] - '0';
  }
  return result;
}

bool isLeapYear(int year) {
  return year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
}

}  // namespace

bool isValidIdentifier(const std::string& value, std::size_t maxLength) {
  if (value.empty() || value.size() > maxLength || isWhitespace(value.front()) ||
      isWhitespace(value.back())) {
    return false;
  }
  return !containsControlCharacter(value);
}

bool isValidPlainHttpBaseUrl(const std::string& value) {
  constexpr char kScheme[] = "http://";
  if (value.compare(0, sizeof(kScheme) - 1, kScheme) != 0 ||
      containsControlCharacter(value) ||
      std::any_of(value.begin(), value.end(), isWhitespace)) {
    return false;
  }
  const std::size_t authorityStart = sizeof(kScheme) - 1;
  if (value.find_first_of("?#", authorityStart) != std::string::npos) return false;
  const std::size_t authorityEnd = value.find_first_of("/?#", authorityStart);
  const std::string authority = value.substr(
      authorityStart, authorityEnd == std::string::npos ? std::string::npos
                                                        : authorityEnd - authorityStart);
  if (authority.empty() || authority.find('@') != std::string::npos ||
      containsControlCharacter(authority)) {
    return false;
  }
  return true;
}

bool isValidManifest(const std::vector<InstrumentDefinition>& manifest) {
  if (manifest.empty() || manifest.size() > kMaxInstrumentsPerNode) return false;

  std::set<std::string> keys;
  return std::all_of(
      manifest.begin(), manifest.end(),
      [&keys](const InstrumentDefinition& instrument) {
        return isValidIdentifier(instrument.instrumentKey) &&
               isValidIdentifier(instrument.instrumentType, 64) &&
               keys.insert(instrument.instrumentKey).second;
      });
}

bool isValidNodeProfile(const NodeProfile& profile, const std::string& nodeId,
                          const std::vector<InstrumentDefinition>& manifest) {
  if (!isValidIdentifier(nodeId) || profile.nodeId != nodeId ||
      !isValidIdentifier(profile.credential, 256) || !isValidManifest(manifest) ||
      profile.instruments.size() != manifest.size()) {
    return false;
  }

  std::set<std::string> seenKeys;
  std::set<std::string> seenInstrumentIds;
  for (const InstrumentBinding& binding : profile.instruments) {
    if (!isValidIdentifier(binding.instrumentKey) ||
        !isValidIdentifier(binding.instrumentId) ||
        !seenKeys.insert(binding.instrumentKey).second ||
        !seenInstrumentIds.insert(binding.instrumentId).second) {
      return false;
    }
    const auto expected = std::find_if(
        manifest.begin(), manifest.end(), [&binding](const InstrumentDefinition& instrument) {
          return instrument.instrumentKey == binding.instrumentKey;
        });
    if (expected == manifest.end()) return false;
  }

  return seenKeys.size() == manifest.size();
}

bool isValidUuidV4(const std::string& value) {
  if (value.size() != 36) return false;
  for (std::size_t index = 0; index < value.size(); ++index) {
    if (index == 8 || index == 13 || index == 18 || index == 23) {
      if (value[index] != '-') return false;
    } else if (!isHexDigit(value[index])) {
      return false;
    }
  }
  if (value[14] != '4') return false;
  const char variant = static_cast<char>(std::tolower(static_cast<unsigned char>(value[19])));
  return variant == '8' || variant == '9' || variant == 'a' || variant == 'b';
}

std::string formatUuidV4(std::array<std::uint8_t, 16> bytes) {
  bytes[6] = static_cast<std::uint8_t>((bytes[6] & 0x0f) | 0x40);
  bytes[8] = static_cast<std::uint8_t>((bytes[8] & 0x3f) | 0x80);

  constexpr char kHexDigits[] = "0123456789abcdef";
  std::string value;
  value.reserve(36);
  for (std::size_t index = 0; index < bytes.size(); ++index) {
    if (index == 4 || index == 6 || index == 8 || index == 10) value.push_back('-');
    value.push_back(kHexDigits[bytes[index] >> 4]);
    value.push_back(kHexDigits[bytes[index] & 0x0f]);
  }
  return value;
}

bool isValidUtcTimestamp(const std::string& value) {
  if (value.size() != 20 || value[4] != '-' || value[7] != '-' || value[10] != 'T' ||
      value[13] != ':' || value[16] != ':' || value[19] != 'Z') {
    return false;
  }
  if (!allDigits(value, 0, 4) || !allDigits(value, 5, 2) || !allDigits(value, 8, 2) ||
      !allDigits(value, 11, 2) || !allDigits(value, 14, 2) || !allDigits(value, 17, 2)) {
    return false;
  }

  const int year = parseDigits(value, 0, 4);
  const int month = parseDigits(value, 5, 2);
  const int day = parseDigits(value, 8, 2);
  const int hour = parseDigits(value, 11, 2);
  const int minute = parseDigits(value, 14, 2);
  const int second = parseDigits(value, 17, 2);
  if (year < 2020 || month < 1 || month > 12 || hour > 23 || minute > 59 ||
      second > 59) {
    return false;
  }

  constexpr int daysPerMonth[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
  int maxDay = daysPerMonth[month - 1];
  if (month == 2 && isLeapYear(year)) ++maxDay;
  return day >= 1 && day <= maxDay;
}

std::string formatNodeId(std::uint64_t efuseMac) {
  char value[19] = {};
  std::snprintf(value, sizeof(value), "esp32-%012llx",
                static_cast<unsigned long long>(efuseMac & 0xFFFFFFFFFFFFULL));
  return value;
}

}  // namespace data_acquisition
