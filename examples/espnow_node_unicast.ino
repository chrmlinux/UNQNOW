// espnow_node_unicast.ino - ESP-NOW unicast test node
//
// Same broadcast hello as espnow_node.ino, plus a unicast test:
// when a frame from the Pi ("hello from unoQ N") is received, the Pi's
// sender MAC is registered as a peer and this node also sends a unicast
// "hello unicast from <chip> N" to the Pi every 5 s.
//
// Purpose: linapi's stock firmware was shown not to report broadcast
// vendor action frames to the host (Pi TX ok, Pi RX none), so this
// tests whether frames addressed to the Pi's own MAC are reported.
// The Pi side needs no change: the current espnow_stock.py already
// listens and prints received ESP-NOW frames.
//
// One sketch for ESP32, ESP32-C3, ESP32-S3 and ESP32-C6 (Arduino core 3.x).
// Station mode, fixed channel 1. No Wi-Fi AP connection.

#include <WiFi.h>
#include <esp_now.h>
#include <esp_wifi.h>
#include <esp_mac.h>

// NOTE: no custom types are used in any function signature in this file,
// so the Arduino IDE's auto-generated prototypes are safe as-is.

static const uint8_t BROADCAST_MAC[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
static const uint8_t ESPNOW_CHANNEL = 1;

// Display-only option: with ESPNOW_MASK_MAC 1, printed MAC addresses
// show only the OUI (maker) part, as AA:BB:CC:XX:XX:XX(label), so
// serial logs and screenshots carry no device-unique address.
// Communication itself is unchanged.
#define ESPNOW_MASK_MAC 1

static unsigned long sendCounter = 0;
static unsigned long unicastCounter = 0;
static unsigned long lastSendMs = 0;

// Pi peer learned from a received "hello from unoQ N" frame.
// The receive callback only records the MAC; the peer is added from
// loop(), where esp_now_add_peer is safe to call.
static uint8_t piMac[6] = {0};
static uint8_t pendingPiMac[6] = {0};
static bool piPeerKnown = false;
static bool piPeerPending = false;

#if defined(CONFIG_IDF_TARGET_ESP32C3)
static const char *CHIP_NAME = "ESP32-C3";
#elif defined(CONFIG_IDF_TARGET_ESP32S3)
static const char *CHIP_NAME = "ESP32-S3";
#elif defined(CONFIG_IDF_TARGET_ESP32)
static const char *CHIP_NAME = "ESP32";
#else
static const char *CHIP_NAME = "ESP";
#endif

static void printMac(const uint8_t *mac) {
  Serial.printf("%02X:%02X:%02X:%02X:%02X:%02X",
                mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
}

// Short display label for a node name ("ESP32-S3" -> "S3").
static const char *shortLabel(const char *name) {
  if (strcmp(name, "ESP32-S3") == 0) return "S3";
  if (strcmp(name, "ESP32-C3") == 0) return "C3";
  return name;
}

static void printMacMasked(const uint8_t *mac, const char *label) {
  Serial.printf("%02X:%02X:%02X:XX:XX:XX(%s)",
                mac[0], mac[1], mac[2], label);
}

// Node name out of a payload of the form "hello from <NAME> <n>".
// Returns an empty string when the payload has another shape.
static void payloadName(const uint8_t *data, int len, char *out, size_t outSize) {
  char buf[96];
  int n = len < (int)sizeof(buf) - 1 ? len : (int)sizeof(buf) - 1;
  memcpy(buf, data, n);
  buf[n] = '\0';
  out[0] = '\0';
  const char *p = strstr(buf, "hello from ");
  if (p == NULL) {
    return;
  }
  p += strlen("hello from ");
  size_t i = 0;
  while (p[i] != '\0' && p[i] != ' ' && i < outSize - 1) {
    out[i] = p[i];
    i++;
  }
  out[i] = '\0';
}

// Arduino core 3.x receive callback signature (esp_now_recv_info_t).
void onDataRecv(const esp_now_recv_info_t *info, const uint8_t *data, int len) {
  Serial.print("RX from ");
#if ESPNOW_MASK_MAC
  char name[24];
  payloadName(data, len, name, sizeof(name));
  printMacMasked(info->src_addr, shortLabel(name));
#else
  printMac(info->src_addr);
#endif
  Serial.print(": ");
  for (int i = 0; i < len; i++) {
    Serial.print((char)data[i]);
  }
  Serial.println();

  // Learn the Pi's MAC from its broadcast hello. Only record it;
  // the peer is added from loop().
  char sender[24];
  payloadName(data, len, sender, sizeof(sender));
  if (strcmp(sender, "unoQ") == 0) {
    if (!piPeerKnown || memcmp(piMac, info->src_addr, 6) != 0) {
      memcpy(pendingPiMac, info->src_addr, 6);
      piPeerPending = true;
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);

  WiFi.mode(WIFI_STA);
  WiFi.disconnect();

  esp_err_t chErr = esp_wifi_set_channel(ESPNOW_CHANNEL, WIFI_SECOND_CHAN_NONE);
  if (chErr != ESP_OK) {
    Serial.printf("esp_wifi_set_channel failed: %d\n", (int)chErr);
  }

  // WiFi.mode(WIFI_STA) above has started the Wi-Fi driver; read the
  // station MAC from eFuse via esp_read_mac. (WiFi.macAddress() read
  // before the driver is up can return 00:00:00:00:00:00.)
  uint8_t staMac[6] = {0};
  esp_err_t macErr = esp_read_mac(staMac, ESP_MAC_WIFI_STA);
  Serial.print("This node: ");
  Serial.print(CHIP_NAME);
  Serial.print("  MAC: ");
  if (macErr == ESP_OK) {
#if ESPNOW_MASK_MAC
    printMacMasked(staMac, shortLabel(CHIP_NAME));
#else
    printMac(staMac);
#endif
    Serial.println();
  } else {
    Serial.printf("esp_read_mac failed: %d\n", (int)macErr);
  }

  if (esp_now_init() != ESP_OK) {
    Serial.println("esp_now_init failed");
    return;
  }
  esp_now_register_recv_cb(onDataRecv);

  // The broadcast peer: unencrypted.
  esp_now_peer_info_t peer = {};
  memcpy(peer.peer_addr, BROADCAST_MAC, 6);
  peer.channel = ESPNOW_CHANNEL;
  peer.encrypt = false;
  peer.ifidx = WIFI_IF_STA;
  if (esp_now_add_peer(&peer) != ESP_OK) {
    Serial.println("esp_now_add_peer (broadcast) failed");
    return;
  }

  Serial.println("ESP-NOW unicast test node ready (channel 1)");
}

void loop() {
  // Add the Pi as a unicast peer once its MAC was learned.
  if (piPeerPending) {
    piPeerPending = false;
    esp_now_peer_info_t peer = {};
    memcpy(peer.peer_addr, pendingPiMac, 6);
    peer.channel = ESPNOW_CHANNEL;
    peer.encrypt = false;
    peer.ifidx = WIFI_IF_STA;
    esp_err_t err = esp_now_add_peer(&peer);
    if (err == ESP_OK || err == ESP_ERR_ESPNOW_EXIST) {
      memcpy(piMac, pendingPiMac, 6);
      piPeerKnown = true;
      Serial.print("unoQ peer added: ");
#if ESPNOW_MASK_MAC
      printMacMasked(piMac, "unoQ");
#else
      printMac(piMac);
#endif
      Serial.println();
    } else {
      Serial.printf("esp_now_add_peer (unoQ) failed: %d\n", (int)err);
    }
  }

  unsigned long now = millis();
  if (now - lastSendMs >= 5000) {
    lastSendMs = now;
    char msg[64];
    int n = snprintf(msg, sizeof(msg), "hello from %s %lu",
                     CHIP_NAME, sendCounter++);
    esp_now_send(BROADCAST_MAC, (const uint8_t *)msg, n);
    Serial.printf("TX broadcast: %s\n", msg);

    if (piPeerKnown) {
      char umsg[64];
      int un = snprintf(umsg, sizeof(umsg), "hello unicast from %s %lu",
                        CHIP_NAME, unicastCounter++);
      esp_now_send(piMac, (const uint8_t *)umsg, un);
      Serial.printf("TX unicast to unoQ: %s\n", umsg);
    }
  }
}
