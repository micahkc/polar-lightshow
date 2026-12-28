/*
  Santa's Workshop - Arduino Mega 2560 controller (see WIRING.md)

  Receives Vixen "Generic Serial" frames from the app over USB and drives:
    - 16 relays (two active-LOW 8-relay boards)          channels 1-16
    - RGB strips 3-7 through MOSFETs on PWM pins          channels 23-37
  and forwards strips 1-2 (channels 17-22) to the Nano over I2C.

  Frame: "~!" + 37 bytes (one per channel, 0-255), about 40 per second.
  App settings (Settings -> Controllers) must match:
    Baud rate 115200, Channels 37, Header ~!   (no footer)
  Relays: 128 or more = ON. Do NOT tick "Invert" on the relay lights in the app;
  this sketch already handles the boards being active-LOW.

  Safety: if no complete frame arrives for 2 seconds, everything turns off
  (the Nano has its own 2-second timeout too).
*/

#include <Wire.h>

#define BAUD          115200
#define NUM_CHANNELS  37
#define NUM_RELAYS    16
#define NANO_ADDR     0x08
#define TIMEOUT_MS    2000    // no frames for this long -> all off
#define BYTE_GAP_MS   100     // a frame that stalls mid-way is dropped

const char HEADER[] = "~!";

// Relay channel 1..16 -> Mega pin. Board 1 on even pins, board 2 on odd pins.
const uint8_t RELAY_PINS[NUM_RELAYS] = {
  22, 24, 26, 28, 30, 32, 34, 36,   // ch 1-8  : board 1 IN1-IN8
  23, 25, 27, 29, 31, 33, 35, 37    // ch 9-16 : board 2 IN1-IN8
};
const bool RELAY_ACTIVE_LOW = true;  // relay ON when the pin is LOW

// Strips handled by the Mega, in channel order (strip 3 = ch 23-25 ... strip 7 = ch 35-37).
// All are hardware PWM pins on the Mega (2-13, 44-46). Swap entries here if colours come out swapped.
#define MEGA_FIRST_STRIP_CH 23
#define MEGA_STRIPS 5
const uint8_t MEGA_PWM_PINS[MEGA_STRIPS][3] = {
  {44, 45, 46},   // strip 3  R,G,B
  { 2,  3,  4},   // strip 4
  {11, 12, 13},   // strip 5  (pin 13 also has the on-board LED; it flashes during reset/upload)
  { 8,  9, 10},   // strip 6
  { 5,  6,  7},   // strip 7
};

// Strips 1-2 live on the Nano.
#define NANO_FIRST_CH 17
#define NANO_CHANNELS 6

uint8_t values[NUM_CHANNELS];   // last applied frame
uint8_t buf[NUM_CHANNELS];      // frame being received
uint8_t headerPos = 0;          // how much of HEADER we've matched
uint8_t got = 0;                // bytes of the current frame received
unsigned long lastByte = 0;
unsigned long lastFrame = 0;
bool blackedOut = true;

void sendToNano() {
  // 6 values + XOR checksum, so the Nano can ignore a corrupted transfer
  uint8_t sum = 0x5A;
  Wire.beginTransmission(NANO_ADDR);
  for (uint8_t i = 0; i < NANO_CHANNELS; i++) {
    uint8_t v = values[NANO_FIRST_CH - 1 + i];
    Wire.write(v);
    sum ^= v;
  }
  Wire.write(sum);
  Wire.endTransmission();   // if the Nano is missing this just fails; the Mega keeps running
}

void apply() {
  for (uint8_t i = 0; i < NUM_RELAYS; i++) {
    bool on = values[i] >= 128;
    digitalWrite(RELAY_PINS[i], (on != RELAY_ACTIVE_LOW) ? HIGH : LOW);
  }
  for (uint8_t s = 0; s < MEGA_STRIPS; s++) {
    for (uint8_t c = 0; c < 3; c++) {
      analogWrite(MEGA_PWM_PINS[s][c], values[MEGA_FIRST_STRIP_CH - 1 + s * 3 + c]);
    }
  }
  sendToNano();
}

void allOff() {
  memset(values, 0, sizeof(values));
  apply();
}

void setup() {
  // Relays first: drive the pin to "off" BEFORE making it an output, so nothing clicks on at boot.
  for (uint8_t i = 0; i < NUM_RELAYS; i++) {
    digitalWrite(RELAY_PINS[i], RELAY_ACTIVE_LOW ? HIGH : LOW);
    pinMode(RELAY_PINS[i], OUTPUT);
  }
  for (uint8_t s = 0; s < MEGA_STRIPS; s++) {
    for (uint8_t c = 0; c < 3; c++) {
      digitalWrite(MEGA_PWM_PINS[s][c], LOW);
      pinMode(MEGA_PWM_PINS[s][c], OUTPUT);
    }
  }
  Wire.begin();                       // I2C master on pins 20 (SDA) / 21 (SCL)
#if defined(WIRE_HAS_TIMEOUT)
  Wire.setWireTimeout(3000, true);    // never hang if the I2C wire is unplugged or noisy
#endif
  Serial.begin(BAUD);
  allOff();
  lastFrame = millis();
}

void loop() {
  unsigned long now = millis();

  while (Serial.available()) {
    uint8_t b = Serial.read();
    lastByte = now;
    if (headerPos < sizeof(HEADER) - 1) {          // still looking for the header
      if (b == (uint8_t)HEADER[headerPos]) headerPos++;
      else headerPos = (b == (uint8_t)HEADER[0]) ? 1 : 0;
      got = 0;
      continue;
    }
    buf[got++] = b;
    if (got == NUM_CHANNELS) {                     // complete frame
      memcpy(values, buf, NUM_CHANNELS);
      apply();
      lastFrame = now;
      blackedOut = false;
      headerPos = 0;
      got = 0;
    }
  }

  // drop a half-received frame if the data stops mid-way, and look for the next header
  if (headerPos > 0 && now - lastByte > BYTE_GAP_MS) {
    headerPos = 0;
    got = 0;
  }

  // safety: no frames -> all off (once; then repeat every second so the Nano stays off too)
  if (now - lastFrame > TIMEOUT_MS) {
    if (!blackedOut || now - lastFrame > TIMEOUT_MS + 1000) {
      allOff();
      blackedOut = true;
      lastFrame = now - TIMEOUT_MS;   // next repeat in 1 s
    }
  }
}
