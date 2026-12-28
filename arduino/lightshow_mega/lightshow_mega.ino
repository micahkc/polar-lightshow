/*
  Santa's Workshop / Vixen "Generic Serial" receiver for Arduino Mega.

  You only need this if you don't already have a working Vixen sketch:
  Santa's Workshop speaks the same protocol, so an existing Vixen sketch works as-is.

  Protocol: [HEADER] + one byte per channel (0-255), repeated ~40x per second.
  Settings in Santa's Workshop (Setup page) must match the values below:
    Baud rate = BAUD, Channels = NUM_CHANNELS, Header = ~!
*/

#define BAUD 115200
#define NUM_CHANNELS 14
const char HEADER[] = "~!";          // set "" to disable (not recommended: frames can drift)

// Channel -> pin. RGB strips need PWM pins (Mega PWM: 2-13, 44-46).
// Relays can use any digital pin.
const uint8_t PINS[NUM_CHANNELS] = {
  2, 3, 4,          // ch 1-3  : Strip 1 R,G,B  (through MOSFETs)
  5, 6, 7,          // ch 4-6  : Strip 2 R,G,B
  22, 23, 24, 25,   // ch 7-10 : Relays 1-4
  26, 27, 28, 29    // ch 11-14: Relays 5-8
};
// true = PWM (dimmable), false = on/off (relay). On/off pins switch at 50%.
const bool PWM_PIN[NUM_CHANNELS] = {
  true, true, true, true, true, true,
  false, false, false, false, false, false, false, false
};
// Most cheap relay boards are "active LOW" (pin LOW = relay on). You can
// instead tick "Invert" per relay in Santa's Workshop; don't do both.
const bool RELAY_ACTIVE_LOW = false;

uint8_t values[NUM_CHANNELS];
unsigned long lastFrame = 0;

void apply() {
  for (int i = 0; i < NUM_CHANNELS; i++) {
    if (PWM_PIN[i]) analogWrite(PINS[i], values[i]);
    else {
      bool on = values[i] >= 128;
      digitalWrite(PINS[i], (on != RELAY_ACTIVE_LOW) ? HIGH : LOW);
    }
  }
}

void setup() {
  Serial.begin(BAUD);
  for (int i = 0; i < NUM_CHANNELS; i++) { pinMode(PINS[i], OUTPUT); values[i] = 0; }
  apply();
}

bool waitHeader() {
  for (size_t k = 0; HEADER[k]; ) {
    while (!Serial.available()) { if (millis() - lastFrame > 2000) return false; }
    char c = Serial.read();
    if (c == HEADER[k]) k++;
    else k = (c == HEADER[0]) ? 1 : 0;
  }
  return true;
}

void loop() {
  if (!waitHeader()) {                 // no data for 2s: lights off (safety)
    for (int i = 0; i < NUM_CHANNELS; i++) values[i] = 0;
    apply();
    lastFrame = millis();
    return;
  }
  if (Serial.readBytes(values, NUM_CHANNELS) == NUM_CHANNELS) {
    apply();
    lastFrame = millis();
  }
}
