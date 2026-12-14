
#include <Arduino.h>
#include <Wire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <Seeed_Arduino_SSCMA.h>

#include "config.h"
#include "occupancy.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

// Default configuration
#ifndef JW_CAMERA_MOCK
#define JW_CAMERA_MOCK false
#endif

// AI module
static SSCMA ai;

// Internal state
static bool ready = false;
static bool initialized = false;
static bool started = false;

static uint32_t last = 0;
static uint32_t lastAck = 0;

static String state = "UNKNOWN";


// Return the latest occupancy state
String occupancyLabel() {

    if (lastAck && millis() - lastAck <= 90000) {
        return state;
    }

    return String("UNKNOWN");
}


// Initialize occupancy detection
void occupancyBegin() {

    // Mock mode: no physical camera required
    if (JW_CAMERA_MOCK) {
        Serial.println("[Occupancy] MOCK MODE enabled");
        Serial.println("[Occupancy] Physical camera not required");
        return;
    }

    // Camera disabled
    if (!JW_CAMERA_ENABLED) {
        Serial.println("[Occupancy] Camera disabled");
        return;
    }

    // Initialize I2C
    Serial.println("[Occupancy] Initializing I2C...");

    Wire.begin(JW_SDA, JW_SCL, 100000);

    initialized = true;

    // Initialize Grove Vision AI V2
    ready = ai.begin(&Wire, 0x62, 2, 100000);

    if (ready) {
        Serial.println("[Occupancy] AI module initialized");
    } else {
        Serial.println("[Occupancy] AI module initialization failed");
    }
}


// Periodic occupancy detection and server communication
void occupancyTick() {

    // Both modes disabled
    if (!JW_CAMERA_ENABLED && !JW_CAMERA_MOCK) {
        return;
    }

    // Respect the configured detection interval
    if (started && millis() - last < JW_CAMERA_PERIOD_MS) {
        return;
    }

    started = true;
    last = millis();

    bool ok = false;
    int count = 0;


    // ==========================================
    // STEP 1: Person detection
    // ==========================================

    if (JW_CAMERA_MOCK) {

        // Simulated person detection
        ok = true;
        count = 1;

        Serial.printf(
            "[Occupancy][MOCK] Person count: %d\n",
            count
        );

    } else {

        // Reconnect AI module if necessary
        if (!ready && initialized) {
            ready = ai.begin(&Wire, 0x62, 2, 100000);
        }

        // Run inference without requesting image data
        ok = ready && ai.invoke(1, false, false) == 0;

        if (ok) {

            for (const auto& box : ai.boxes()) {

                if (
                    box.target == JW_PERSON_CLASS_ID &&
                    box.score >= JW_SCORE_MIN
                ) {
                    count++;
                }
            }

            Serial.printf(
                "[Occupancy][CAMERA] Person count: %d\n",
                count
            );

        } else {

            ready = false;
            state = "UNKNOWN";
            lastAck = 0;

            Serial.println("[Occupancy] AI inference failed");
        }
    }


    // ==========================================
    // STEP 2: Check network and configuration
    // ==========================================

    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[Occupancy] Wi-Fi disconnected");
        return;
    }

    if (!strlen(JW_API_KEY)) {
        Serial.println("[Occupancy] API key not configured");
        return;
    }

    String url = String(JW_API_URL) + "/v1/occupancy";

    WiFiClient plain;
    WiFiClientSecure secure;
    HTTPClient http;

    bool connected = false;


    // ==========================================
    // STEP 3: Initialize HTTP or HTTPS
    // ==========================================

    if (
        url.startsWith("https://") &&
        strlen(JW_API_CA_PEM)
    ) {

        secure.setCACert(JW_API_CA_PEM);

        connected = http.begin(secure, url);

    } else if (
        url.startsWith("http://") &&
        JW_ALLOW_LAN_HTTP
    ) {

        connected = http.begin(plain, url);

    } else {

        Serial.println(
            "[Occupancy] HTTP/HTTPS configuration invalid"
        );

        return;
    }

    if (!connected) {
        Serial.println("[Occupancy] HTTP initialization failed");
        return;
    }

    http.setConnectTimeout(3000);
    http.setTimeout(3000);

    http.addHeader(
        "Content-Type",
        "application/json"
    );

    http.addHeader(
        "X-API-Key",
        JW_API_KEY
    );


    // ==========================================
    // STEP 4: Create JSON payload
    // ==========================================

    JsonDocument doc;

    doc["device_id"] = JW_CAMERA_MOCK
        ? "sticks3-mock-01"
        : JW_DEVICE_ID;

    doc["household"] = JW_HOUSEHOLD;
    doc["camera_ok"] = ok;

    if (ok) {
        doc["person_count"] = count;
    } else {
        doc["person_count"] = nullptr;
    }

    String payload;

    serializeJson(doc, payload);

    Serial.println("[Occupancy] Sending data to FastAPI");
    Serial.println(payload);


    // ==========================================
    // STEP 5: Send data to FastAPI
    // ==========================================

    int rc = http.POST(payload);

    if (rc == 200) {

        String response = http.getString();

        JsonDocument reply;

        DeserializationError error =
            deserializeJson(reply, response);

        if (!error) {

            const char* s = reply["state"] | "UNKNOWN";

            state = s;
            lastAck = millis();

            Serial.printf(
                "[Occupancy] Server state: %s\n",
                state.c_str()
            );

        } else {

            Serial.println(
                "[Occupancy] Invalid JSON response"
            );
        }

        Serial.println(response);

    } else {

        Serial.printf(
            "[Occupancy] POST failed: %d\n",
            rc
        );

        if (rc > 0) {
            Serial.println(http.getString());
        } else {
            Serial.println(http.errorToString(rc));
        }
    }

    http.end();
}
