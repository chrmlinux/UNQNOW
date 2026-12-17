# UNQNOW — ESP-NOW with only the Arduino UNO Q's built-in Wi-Fi

[日本語](README.md)

Video: [UNQNOW.mp4](https://drive.google.com/file/d/1ZOHAnR7rT-uHiBNWiMekzWc409K5ALlj/view)

Sister project: [RPINOW](https://github.com/chrmlinux/RPINOW) (ESP-NOW with only a Raspberry Pi Zero W's built-in Wi-Fi)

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

```
Arduino UNO Q                              ESP32-S3
+----------------------------+             +--------------+
| Linux                      |  ESP-NOW    |              |
|  unqNow.py                 | ----------> | esp_now      |
|   P2P-device (TX, ch1)     |  broadcast  |              |
|   wlan0 registration (RX)  | <---------- | unicast reply|
|  gate: cfg80211 + mac80211 |             +--------------+
|  SSH (5 GHz wlan0)         |
+----------------------------+
        Not an access point
```

On the UNO Q, `src/unqNow.py` drives nl80211 using only the Python standard library. It starts a P2P-Device, stays on channel 1 (REMAIN_ON_CHANNEL, 0.9 s every 2 s), and throws ESP-NOW frames. The stay is kept short because a long stay drops SSH on wlan0, which shares the same radio. With wlan0 connected on 5 GHz, SSH packets pass between the channel-1 stays.

The frame has the same form as a real ESP: subtype 13 (Action), category 127, Espressif OUI `18 FE 34`, 4 random bytes, and inside vendor element `DD` a type 4, version, and payload. ESP-NOW v2 (up to 1470 bytes) is supported, and `--espnow-version 1` switches to v1. Destination is broadcast, source is the UNO Q's MAC, address 3 is broadcast.

Transmission was stopped in two places. First, the subtype: it was first sent as subtype 14 (Action No Ack), visible on a sniffer but not received by ESP nodes; a real ESP32-S3 seen on the sniffer used subtype 13. Second, cfg80211: with subtype 13 it was rejected with `-95` (EOPNOTSUPP), because cfg80211 drops non-public action frames (category other than 4) from a P2P-device before transmission. The first gate hunk (`net/wireless/mlme.c`) opens that classification check.

Reception was stopped too. The ESP side learns the UNO Q's MAC from the frame header of `hello from unoQ N`, registers it as a peer, and replies unicast — but nothing reached the UNO Q. ath10k passes frames to the host, but mac80211 dropped vendor-specific action frames from unassociated senders before userspace delivery. The second gate hunk (`net/mac80211/rx.c`) opens that. Reception is registered on both the P2P-device and wlan0; delivery actually arrives on wlan0, which shares the same MAC. Keep wlan0 up.

No prebuilt gate binary is shipped; `src/gate/buildGate.sh` generates it for your kernel, checks vermagic against the running kernel before replacing anything, and backs up the stock modules as `.gate-stock`. The radio firmware is not touched, and frequency, power, and modulation are unchanged — only two host-kernel classification checks.

## Contents

- `src/unqNow.py` — UNO Q side (standard library only)
- `examples/espNowNode/espNowNode.ino` — ESP node (ESP32 / C3 / S3 / C6, Arduino core 3.x)
- `examples/espnow_sniff.ino` — ESP sniffer (for diagnosis)
- `src/gate/gate.patch` / `src/gate/buildGate.sh` — host-side gate (cfg80211 TX + mac80211 RX)

## Usage

First install the gate on the UNO Q and reboot. No prebuilt binary is shipped; it is generated for your kernel.

```
sh src/gate/buildGate.sh
sudo reboot
```

Flash `examples/espNowNode/espNowNode.ino` to the ESP side, and on the UNO Q, over SSH as-is:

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

1. Flash `examples/espNowNode/espNowNode.ino` to an ESP32-C6.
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

Sorry to ask this of everyone who uses it, but please be "guinea pigs" and verify it. Verified on one UNO Q with ESP32-S3 / C6. The ESP side uses the bundled sketch, modified to read the source MAC from the header, remember the UNO Q, and reply unicast. Other ESP models are unverified. After a UNO Q kernel update, the gate must be rebuilt.

The STM32 side cannot use it directly, because the radio belongs to the Linux side. With effort, the STM32 could bridge to the Linux side and have `unqNow.py` send for it. You can do it!

## Differences from RPINOW

| Item | RPINOW | UNQNOW |
|---|---|---|
| Board | Raspberry Pi Zero W | Arduino UNO Q |
| Radio | BCM43438 (2.4 GHz) | WCN3990 (2.4 / 5 GHz) |
| Method | P2P-device, not an AP | P2P-device, not an AP |
| Gate | cfg80211 TX + brcmfmac classification | cfg80211 TX + mac80211 RX |
| Wi-Fi / SSH | Must stop | SSH coexists on 5 GHz connection |
| Reception from ESP | Unicast | Unicast |
