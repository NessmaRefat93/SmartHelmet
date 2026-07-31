#include <WiFi.h>
#include <PubSubClient.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <time.h>
#include "DHT.h"
// =====================================================
// WiFi & MQTT Configuration
// Replace the following placeholders with your own credentials.
// =====================================================
// WiFi
#define WIFI_SSID "YOUR_WIFI_NAME"
#define WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// MQTT
#define MQTT_BROKER "YOUR_HIVEMQ_BROKER"
#define MQTT_PORT 8883
#define MQTT_USERNAME "YOUR_MQTT_USERNAME"
#define MQTT_PASSWORD "YOUR_MQTT_PASSWORD"

// ======== Sensors and Actuators ========
#define MQ2_PIN 34
#define PIR_PIN 14
#define DHTPIN 27
#define DHTTYPE DHT11
#define BUZZER_PIN 25
#define LED_PIN 26
#define BUTTON_PIN 32

// ======== Thresholds ========
#define GAS_THRESHOLD 1000
#define TEMP_THRESHOLD 20.0
#define HUMIDITY_THRESHOLD 33.0

// ======== MQTT Buffer Size ========
#define MQTT_MAX_PACKET_SIZE 512

WiFiClientSecure wifiClient;
PubSubClient client(wifiClient);
DHT dht(DHTPIN, DHTTYPE);
HTTPClient http;

// ======== Sensor Variables ========
float temperature;
float humidity;
int gasValue;
int motionValue;

String publicIP = "";

unsigned long lastIPCheck = 0;
const unsigned long ipCheckInterval = 60000;

// ======== MQTT Topics ========
const char* topicSensors = "SmartHelmet/sensors";
const char* topicAlerts  = "SmartHelmet/alerts";

// =====================================================
// TIMESTAMP
// =====================================================
String getTimeStamp() {
  time_t now;
  struct tm timeInfo;

  time(&now);
  localtime_r(&now, &timeInfo);

  char buffer[25];

  snprintf(buffer, sizeof(buffer),
           "%04d-%02d-%02d %02d:%02d:%02d",
           timeInfo.tm_year + 1900,
           timeInfo.tm_mon + 1,
           timeInfo.tm_mday,
           timeInfo.tm_hour,
           timeInfo.tm_min,
           timeInfo.tm_sec);

  return String(buffer);
}

// =====================================================
// EMERGENCY BUTTON
// =====================================================
void checkEmergencyButton() {

  int buttonState = digitalRead(BUTTON_PIN);

  // زر الطوارئ مضغوط
  if (buttonState == LOW) {

    String timeStamp = getTimeStamp();

    Serial.println("🚨 EMERGENCY BUTTON PRESSED!");

    // تشغيل LED والبازر بسرعة
    for (int i = 0; i < 10; i++) {

      digitalWrite(LED_PIN, HIGH);
      digitalWrite(BUZZER_PIN, HIGH);
      delay(200);

      digitalWrite(LED_PIN, LOW);
      digitalWrite(BUZZER_PIN, LOW);
      delay(200);
    }

    // إرسال MQTT Alert
    String payload = "{";
    payload += "\"alert\":\"EMERGENCY_BUTTON\",";
    payload += "\"time\":\"" + timeStamp + "\"";
    payload += "}";

    client.publish(topicAlerts, payload.c_str());

    delay(500);
  }
}

// =====================================================
// SETUP
// =====================================================
void setup() {

  Serial.begin(115200);

  // ===== Pins =====
  pinMode(MQ2_PIN, INPUT);
  pinMode(PIR_PIN, INPUT);

  pinMode(BUZZER_PIN, OUTPUT);
  pinMode(LED_PIN, OUTPUT);

  pinMode(BUTTON_PIN, INPUT_PULLUP);

  digitalWrite(BUZZER_PIN, LOW);
  digitalWrite(LED_PIN, LOW);

  // ===== DHT =====
  dht.begin();

  // ===== WiFi =====
  connectWiFi();

  // ===== Time =====
  configTime(2 * 3600, 0, "pool.ntp.org", "time.nist.gov");
  delay(2000);

  // ===== MQTT =====
  wifiClient.setInsecure();

  client.setServer(MQTT_BROKER, MQTT_PORT);

  client.setKeepAlive(60);

  client.setBufferSize(MQTT_MAX_PACKET_SIZE);

  connectMQTT();

  // ===== Public IP =====
  getPublicIP();

  Serial.println("✅ System Ready");
}

// =====================================================
// LOOP
// =====================================================
void loop() {

  // ===== MQTT =====
  if (!client.connected()) {
    connectMQTT();
  }

  client.loop();

  // ===== Emergency Button =====
  checkEmergencyButton();

  // ===== Read Sensors =====
  gasValue = analogRead(MQ2_PIN);

  motionValue = digitalRead(PIR_PIN);

  float t = dht.readTemperature();
  float h = dht.readHumidity();

  temperature = isnan(t) ? 0 : t;
  humidity = isnan(h) ? 0 : h;

  // ===== Refresh Public IP =====
  if (millis() - lastIPCheck >= ipCheckInterval) {

    getPublicIP();

    lastIPCheck = millis();
  }

  // =====================================================
  // SERIAL MONITOR
  // =====================================================
  Serial.print("Gas: ");
  Serial.print(gasValue);

  Serial.print(" | Motion: ");
  Serial.print(motionValue);

  Serial.print(" | Temp: ");
  Serial.print(temperature);

  Serial.print(" | Humidity: ");
  Serial.print(humidity);

  Serial.print(" | IP: ");
  Serial.println(publicIP);

  // =====================================================
  // MQTT SENSOR DATA
  // =====================================================
  String payload = "{";

  payload += "\"gas\":" + String(gasValue) + ",";
  payload += "\"motion\":" + String(motionValue) + ",";
  payload += "\"temperature\":" + String(temperature, 1) + ",";
  payload += "\"humidity\":" + String(humidity, 1) + ",";
  payload += "\"ip\":\"" + publicIP + "\"";

  payload += "}";

  client.publish(topicSensors, payload.c_str());

  // =====================================================
  // ALERT CONDITIONS
  // =====================================================

  bool gasAlert = gasValue > GAS_THRESHOLD;

  bool tempAlert = temperature > TEMP_THRESHOLD;

  bool humidityAlert = humidity > HUMIDITY_THRESHOLD;

  // =====================================================
  // ALERT ACTIONS
  // =====================================================
  if (gasAlert || tempAlert || humidityAlert) {

    Serial.println("⚠ WARNING CONDITION DETECTED!");

    if (gasAlert) {
      Serial.println("🔥 GAS LEVEL HIGH!");
    }

    if (tempAlert) {
      Serial.println("🌡 HIGH TEMPERATURE!");
    }

    if (humidityAlert) {
      Serial.println("💧 HIGH HUMIDITY!");
    }

    // تشغيل البازر والـ LED
    digitalWrite(BUZZER_PIN, HIGH);
    digitalWrite(LED_PIN, HIGH);

    delay(500);

    digitalWrite(BUZZER_PIN, LOW);
    digitalWrite(LED_PIN, LOW);

    delay(500);
  }

  delay(1500);
}

// =====================================================
// CONNECT WIFI
// =====================================================
void connectWiFi() {

  Serial.print("Connecting to WiFi");

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  while (WiFi.status() != WL_CONNECTED) {

    Serial.print(".");

    delay(500);
  }

  Serial.println("\n✅ WiFi Connected!");
}

// =====================================================
// CONNECT MQTT
// =====================================================
void connectMQTT() {

  Serial.print("Connecting to MQTT...");

  while (!client.connected()) {

    String clientId = "ESP32Client_" + String(random(0xffff), HEX);

    if (client.connect(clientId.c_str(),
                       MQTT_USERNAME,
                       MQTT_PASSWORD)) {

      Serial.println("✅ MQTT Connected");

    } else {

      Serial.print("❌ Failed, rc=");
      Serial.println(client.state());

      delay(2000);
    }
  }
}

// =====================================================
// GET PUBLIC IP
// =====================================================
void getPublicIP() {

  if (WiFi.status() != WL_CONNECTED)
    return;

  http.begin("https://api.ipify.org");

  int httpCode = http.GET();

  if (httpCode == HTTP_CODE_OK) {

    publicIP = http.getString();
  }

  http.end();
}