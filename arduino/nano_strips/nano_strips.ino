/*
  Santa's Workshop - Arduino Nano strip driver (see WIRING.md)

  Drives RGB strips 1 and 2 (app channels 17-22) through MOSFETs.
  It is an I2C slave at address 0x08: the Mega sends 6 brightness values
  (strip 1 R,G,B, strip 2 R,G,B) plus a checksum with every frame.

  Wiring: A4 -> Mega 20 (SDA), A5 -> Mega 21 (SCL), 5V -> Mega 5V, GND -> Mega GND.
  Safety: if nothing valid arrives from the Mega for 2 seconds, both strips turn off.
*/

#include <Wire.h>

#define I2C_ADDR    0x08
#define NUM_PINS    6
#define TIMEOUT_MS  2000

// Strip 1 R,G,B then strip 2 R,G,B. All hardware PWM pins on the Nano.
// Swap entries here if colours come out swapped.
const uint8_t PINS[NUM_PINS] = {
  3, 5, 6,      // strip 1  R,G,B  (app channels 17-19)
  9, 10, 11     // strip 2  R,G,B  (app channels 20-22)
};

volatile uint8_t rx[NUM_PINS];
volatile bool fresh = false;
unsigned long lastFrame = 0;
bool blackedOut = true;

// Runs in the I2C interrupt: keep it short. Accept only a full, valid message.
void onReceive(int n) {
  if (n != NUM_PINS + 1) {
    while (Wire.available()) Wire.read();
    return;
  }
  uint8_t tmp[NUM_PINS];
  uint8_t sum = 0x5A;
  for (uint8_t i = 0; i < NUM_PINS; i++) {
    tmp[i] = Wire.read();
    sum ^= tmp[i];
  }
  if (Wire.read() != sum) return;      // corrupted: ignore
  for (uint8_t i = 0; i < NUM_PINS; i++) rx[i] = tmp[i];
  fresh = true;
}

void setPins(const uint8_t *v) {
  for (uint8_t i = 0; i < NUM_PINS; i++) analogWrite(PINS[i], v[i]);
}

void setup() {
  for (uint8_t i = 0; i < NUM_PINS; i++) {
    digitalWrite(PINS[i], LOW);
    pinMode(PINS[i], OUTPUT);
  }
  Wire.begin(I2C_ADDR);
  Wire.onReceive(onReceive);
  lastFrame = millis();
}

void loop() {
  if (fresh) {
    uint8_t v[NUM_PINS];
    noInterrupts();
    for (uint8_t i = 0; i < NUM_PINS; i++) v[i] = rx[i];
    fresh = false;
    interrupts();
    setPins(v);
    lastFrame = millis();
    blackedOut = false;
  } else if (!blackedOut && millis() - lastFrame > TIMEOUT_MS) {
    const uint8_t off[NUM_PINS] = {0, 0, 0, 0, 0, 0};
    setPins(off);
    blackedOut = true;
  }
}
