
#include <Arduino.h>
#include <math.h>
#include <stdint.h>

// ============================================================
// CIC UART Simulator - ESP32-C3 Super Mini
// ============================================================

static const uint32_t PACKET_PERIOD_US = 512;

static const float SIGNAL_AMPLITUDE = 1000.0f;
static const float SIGNAL_FREQUENCY = 100.0f;
static const float SAMPLE_INTERVAL_S = 0.000512f;
static const float TWO_PI_F = 6.28318530718f;

// Start phase chosen to produce an initial sample near 297.
static float phase = 0.0f;

static const float PHASE_STEP =
    TWO_PI_F * SIGNAL_FREQUENCY * SAMPLE_INTERVAL_S;

static uint32_t next_packet_time = 0;
static uint32_t sample_count = 0;

// ------------------------------------------------------------
// Create packet:
// [0] 0xA5
// [1] 0x5A
// [2] Sample low byte
// [3] Sample high byte
// [4] XOR checksum
// ------------------------------------------------------------
void sendPacket(int16_t sample)
{
    uint16_t raw = (uint16_t)sample;

    uint8_t packet[5];

    packet[0] = 0xA5;
    packet[1] = 0x5A;
    packet[2] = raw & 0xFF;
    packet[3] = (raw >> 8) & 0xFF;

    packet[4] = packet[0] ^
                packet[1] ^
                packet[2] ^
                packet[3];

    // Send binary data. Do not use Serial.println().
    Serial.write(packet, sizeof(packet));
}

// ------------------------------------------------------------
// Generate one sine sample
// ------------------------------------------------------------
int16_t generateSample()
{
    float value = SIGNAL_AMPLITUDE * sinf(phase);

    int16_t sample = (int16_t)lroundf(value);

    phase += PHASE_STEP;

    if (phase >= TWO_PI_F)
        phase -= TWO_PI_F;

    return sample;
}

// ------------------------------------------------------------
// Setup
// ------------------------------------------------------------
void setup()
{
    Serial.begin(115200);

    delay(1000);

    phase = asinf(0.297f);
    next_packet_time = micros();
}

// ------------------------------------------------------------
// Main loop
// ------------------------------------------------------------
void loop()
{
    uint32_t now = micros();

    if ((int32_t)(now - next_packet_time) >= 0)
    {
        int16_t sample = generateSample();

        sendPacket(sample);

        sample_count++;

        next_packet_time += PACKET_PERIOD_US;
    }
}
