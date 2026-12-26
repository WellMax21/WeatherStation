#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <Adafruit_BMP280.h>
#include <DHT.h>

#define SCREEN_WIDTH     128
#define SCREEN_HEIGHT    64
#define OLED_RESET       -1
#define OLED_ADDR        0x3C

#define BT_SERIAL        Serial1
#define BT_BAUD          38400
#define USB_BAUD         115200

#define LM75A_ADDR       0x48
#define BMP280_ADDR      0x76

#define DHT_PIN          2
#define DHT_TYPE         DHT22

#define SEND_PERIOD_MS   2000
#define BT_TIMEOUT_MS    5000

Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);
Adafruit_BMP280 bmp;
DHT dht(DHT_PIN, DHT_TYPE);

bool bmpOk = false;
bool oledOk = false;
unsigned long lastSend = 0;

String currentTime = "NaN";
unsigned long lastBtTimeMs = 0;

float readLM75A() {
  Wire.beginTransmission(LM75A_ADDR);
  Wire.write(0x00);
  if (Wire.endTransmission(false) != 0) return NAN;

  if (Wire.requestFrom((uint8_t)LM75A_ADDR, (uint8_t)2) != 2) return NAN;

  int16_t raw = (Wire.read() << 8) | Wire.read();
  raw >>= 5;
  if (raw & 0x0400) raw |= 0xF800;
  return raw * 0.125f;
}

void checkBluetooth() {
  while (BT_SERIAL.available()) {
    String incoming = BT_SERIAL.readStringUntil('\n');
    incoming.trim();
    if (incoming.length() > 0) {
      Serial.print(F("BT RX: "));   // добавить
      Serial.println(incoming);     // добавить
      currentTime = incoming;
      lastBtTimeMs = millis();
    }
  }

  if (lastBtTimeMs == 0 || (millis() - lastBtTimeMs > BT_TIMEOUT_MS)) {
    currentTime = "NaN";
  }
}

void updateOled(float tLM, float hDHT, float pBMP, const String &timeStr) {
  if (!oledOk) return;

  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);

  display.setCursor(0, 2);
  display.print(F("Temp: "));
  if (isnan(tLM)) display.print(F("ERR"));
  else { display.print(tLM, 1); display.print(F(" C")); }

  display.setCursor(0, 18);
  display.print(F("Hum:  "));
  if (isnan(hDHT)) display.print(F("ERR"));
  else { display.print(hDHT, 1); display.print(F(" %")); }

  display.setCursor(0, 34);
  display.print(F("Pres: "));
  if (isnan(pBMP)) display.print(F("ERR"));
  else { display.print(pBMP, 1); display.print(F(" hPa")); }

  display.setCursor(0, 50);
  display.print(F("Time: "));
  display.print(timeStr);

  display.display();
}

void setup() {
  Serial.begin(USB_BAUD);
  BT_SERIAL.begin(BT_BAUD);
  Wire.begin();
  dht.begin();

  oledOk = display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR);
  if (oledOk) {
    display.clearDisplay();
    display.display();
  }

  bmpOk = bmp.begin(BMP280_ADDR);
  if (bmpOk) {
    bmp.setSampling(Adafruit_BMP280::MODE_NORMAL,
                    Adafruit_BMP280::SAMPLING_X2,
                    Adafruit_BMP280::SAMPLING_X16,
                    Adafruit_BMP280::FILTER_X16,
                    Adafruit_BMP280::STANDBY_MS_500);
  } else {
    Serial.println(F("BMP280 not found"));
    BT_SERIAL.println(F("BMP280 not found"));
  }
}

void sendLine(Print &out, float tLM, float tDHT, float hDHT, float tBMP, float pBMP) {
  out.print(F("LM75A T="));
  if (isnan(tLM)) out.print(F("ERR")); else { out.print(tLM, 2); out.print(F(" C")); }

  out.print(F(" | DHT22 T="));
  if (isnan(tDHT)) out.print(F("ERR")); else { out.print(tDHT, 1); out.print(F(" C")); }
  out.print(F(" H="));
  if (isnan(hDHT)) out.print(F("ERR")); else { out.print(hDHT, 1); out.print(F(" %")); }

  out.print(F(" | BMP280 T="));
  if (isnan(tBMP)) out.print(F("ERR")); else { out.print(tBMP, 2); out.print(F(" C")); }
  out.print(F(" P="));
  if (isnan(pBMP)) out.print(F("ERR")); else { out.print(pBMP, 2); out.print(F(" hPa")); }
  out.println();
}

void sendCsv(Print &out, float tLM, float tDHT, float tBMP, float hDHT, float pBMP) {
  out.print(tLM, 2);   out.print(';');
  out.print(tDHT, 1);  out.print(';');
  out.flush();
  delay(40);
  
  out.print(tBMP, 2);  out.print(';');
  out.print(hDHT, 1);  out.print(';');
  out.println(pBMP, 2);
  out.flush();
}


void loop() {
  checkBluetooth();

  if (millis() - lastSend < SEND_PERIOD_MS) return;
  lastSend = millis();

  float tLM  = readLM75A();
  float tDHT = dht.readTemperature();
  float hDHT = dht.readHumidity();

  float tBMP = NAN, pBMP = NAN;
  if (bmpOk) {
    tBMP = bmp.readTemperature();
    pBMP = bmp.readPressure() / 100.0f;
  }

  sendLine(Serial,    tLM, tDHT, hDHT, tBMP, pBMP);
  sendCsv(BT_SERIAL,  tLM, tDHT, tBMP, hDHT, pBMP);
  updateOled(tLM, hDHT, pBMP, currentTime);
}
