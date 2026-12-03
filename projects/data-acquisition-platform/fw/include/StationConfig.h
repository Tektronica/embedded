#pragma once

#if __has_include("data_acquisition_secrets.h")
#include "data_acquisition_secrets.h"
#endif

#ifndef ACQUISITION_WIFI_SSID
#define ACQUISITION_WIFI_SSID ""
#endif

#ifndef ACQUISITION_WIFI_PASSWORD
#define ACQUISITION_WIFI_PASSWORD ""
#endif

#ifndef ACQUISITION_PAIRING_TOKEN
#define ACQUISITION_PAIRING_TOKEN ""
#endif

#ifndef ACQUISITION_INGESTION_BASE_URL
#define ACQUISITION_INGESTION_BASE_URL "http://acquisition-node.local:8765"
#endif

#ifndef ACQUISITION_AM2302_PIN
#define ACQUISITION_AM2302_PIN 4
#endif
