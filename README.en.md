# UNQNOW — ESP-NOW with only the Arduino UNO Q's built-in Wi-Fi

[日本語](README.md)

I squeezed out another one: the next form of RPINOW (ESP-NOW with only a Raspberry Pi Zero W's built-in Wi-Fi). This time it is the Arduino UNO Q, sending ESP-NOW frames with only its built-in Wi-Fi — no dongle, no ESP32 bridge, no access point, stock radio firmware. A gate that opens two host-kernel classification checks, and one Python file. And unlike RPINOW, Wi-Fi does not have to stop: you can send while logged in over SSH, and that is the biggest difference. ESP-NOW is really just an 802.11 vendor-specific action frame, so if the format matches, the other side receives it even when the chip is not made by Espressif; doing that on a Pi was RPINOW, and doing it on the UNO Q is UNQNOW.

## Verified and unverified

| Item | Status |
|---|---|
| ESP-NOW transmission from UNO Q | ◎ Received by a sniffer (2026-12-17) |
| Not an access point | ◎ P2P-device method |
| Coexistence with SSH | ◎ Sent while operating over SSH |
| Reception by an ESP node | ◎ Verified on ESP32-S3 (2026-12-17) |
| Reception from ESP to UNO Q | ◎ Unicast reception verified (2026-12-17) |
| Bidirectional | ◎ Verified (2026-12-17) |

The transmitted frame looked like this on an ESP32-C6 sniffer (`examples/espnow_sniff.ino`, promiscuous reception, channel 1), with MAC addresses masked.

```
[sniff] subtype 13 len 60 rssi -41 src 14:B5:CD:XX:XX:XX dst broadcast
  ESP-NOW v2: hello from unoQ 9
RX from 14:B5:CD:XX:XX:XX(unoQ): hello from unoQ 9
RX from DC:54:75:XX:XX:XX: hello unicast from ESP32-S3 656
```

## How it works

On the UNO Q, `src/unqNow.py` uses only the Python standard library to drive nl80211, starts a P2P-Device, stays on channel 1 (REMAIN_ON_CHANNEL), and throws ESP-NOW frames. cfg80211 rejects non-public action frames from a P2P-device, so the gate opens that classification check for transmission. mac80211 drops vendor-specific action frames from unassociated senders before userspace delivery, so the gate opens that too for reception. The radio firmware is not touched. ESP-NOW v2 (up to 1470 bytes) is supported, and `--espnow-version 1` switches to v1. The subtype is 13, the same as a real ESP. The frame is category 127, Espressif OUI `18 FE 34`, payload inside vendor element `DD`, the same form as RPINOW. For reception, action frames starting with the Espressif OUI are registered with nl80211. The ESP side learns the UNO Q's MAC from `hello from unoQ N`, also sends unicast, and the UNO Q receives it.

## Contents

- `src/unqNow.py` — UNO Q side (standard library only)
- `examples/espnow_node_unicast.ino` — ESP node (ESP32 / C3 / S3 / C6, Arduino core 3.x)
- `examples/espnow_sniff.ino` — ESP sniffer (for diagnosis)
- `src/gate/gate.patch` / `src/gate/buildGate.sh` — host-side gate (cfg80211 TX + mac80211 RX)

## Usage

First install the gate on the UNO Q and reboot. No prebuilt binary is shipped; it is generated for your kernel.

```
sh src/gate/buildGate.sh
sudo reboot
```

Flash `examples/espnow_node_unicast.ino` to the ESP side, and on the UNO Q, over SSH as-is:

```
sudo python3 src/unqNow.py
sudo python3 src/unqNow.py --iface wlan0 --interval 5
sudo python3 src/unqNow.py --espnow-version 1
python3 src/unqNow.py --selftest
```

Every 5 seconds this appears, with MAC addresses masked by default.

```
TX broadcast: hello from unoQ 0
[diag] TX status: ACK (sent)
```

If `RX from ... (unoQ)` appears on the ESP side and `RX from ...: hello unicast from ESP32-S3` on the UNO Q, it is bidirectional.

## Verification

1. Flash `examples/espnow_node_unicast.ino` to an ESP32-C6.
2. Run `sudo python3 src/unqNow.py` on the UNO Q.
3. If this appears on the C6, ESP-node reception is verified.

```
RX from 14:B5:CD:XX:XX:XX(unoQ): hello from unoQ 0
unoQ peer added: 14:B5:CD:XX:XX:XX(unoQ)
TX unicast to unoQ: hello unicast from ESP 0
```

4. If this appears on the UNO Q, bidirectional operation is verified.

```
RX from XX:XX:XX:XX:XX:XX: hello unicast from ESP 0
```

## History

Transmission was first tried on the UNO Q on 2026-12-10: TX status was ACK but ESP nodes did not receive it, yet the frame was visible on a sniffer. On 2026-12-17 the work resumed as UNQNOW; a real ESP sends subtype 13, transmission was stopped by cfg80211 and reception by mac80211 classification gates, and bidirectional operation was verified. Within the range searched, no prior example was found of bidirectional ESP-NOW using only an Arduino UNO Q's built-in Wi-Fi.

The UNO Q is a board where Linux and a microcontroller live together, and from there it reaches ESP32 nodes directly with no access point and no IP network; sending while logged in over SSH is a form RPINOW did not have.

## Request

Sorry to ask this of everyone who uses it, but please be "guinea pigs" and verify it. Verified on one UNO Q with ESP32-S3 / C6; other ESPs and after kernel updates are unverified.

## Differences from RPINOW

| Item | RPINOW | UNQNOW |
|---|---|---|
| Board | Raspberry Pi Zero W | Arduino UNO Q |
| Radio | BCM43438 (2.4 GHz) | WCN3990 (2.4 / 5 GHz) |
| Method | P2P-device, not an AP | P2P-device, not an AP |
| Gate | cfg80211 TX + brcmfmac classification | cfg80211 TX + mac80211 RX |
| Wi-Fi / SSH | Must stop | SSH coexists on 5 GHz connection |
| Reception from ESP | Unicast | Unicast |
