#pragma once
#define WIFI_SSID ""
#define WIFI_PASSWORD ""
#define SETUP_AP_PASSWORD "change-me-123"
#define COMMUNITY_ID 0UL
#define COMMUNITY_READ_KEY ""
#define H00_ID 0UL
#define H00_READ_KEY ""
#define H01_ID 0UL
#define H01_READ_KEY ""
#define H12_ID 0UL
#define H12_READ_KEY ""
// Paste the verified CA certificate as a C++ raw string (not the leaf certificate).
#define THINGSPEAK_CA_PEM ""
#define JW_API_URL "http://192.168.101.3:8000"
#define JW_API_KEY "822540cfb1282bbd169a8babbc1cd768c8b230fb2a09dfeb50977af0fd25337f"
#define JW_API_CA_PEM ""
// Enable only for an isolated, trusted LAN prototype. Internet deployment requires HTTPS.
#define JW_ALLOW_LAN_HTTP true
