# UNQNOW — Arduino UNO Q 内蔵 Wi-Fi だけで ESP-NOW

[English](README.en.md)

動画: [UNQNOW.mp4](https://drive.google.com/file/d/1ZOHAnR7rT-uHiBNWiMekzWc409K5ALlj/view)

姉妹プロジェクト: [RPINOW](https://github.com/chrmlinux/RPINOW)（Raspberry Pi Zero W 内蔵 Wi-Fi だけで ESP-NOW）

また捻り出しました、RPINOW（Raspberry Pi Zero W 内蔵 Wi-Fi だけで ESP-NOW）の次の形です。  
今度は Arduino UNO Q です。  
UNO Q の内蔵 Wi-Fi だけで ESPNOW フレームを送ります。  
ドングルなし、ESP32 ブリッジなし、AP にもしない、無線ファームウェアは純正のままです。
ホスト側カーネルの分類ゲートを2箇所開けるgateと、py 1本です。
しかも RPINOW と違って Wi-Fi を止めなくていい、SSH で入ったまま送れます、ここが一番の違い。
ESP-NOW って結局 802.11 のベンダー固有アクションフレームなので、形式さえ合わせればチップが Espressif 製じゃなくても相手は受け取ります。  
それを Pi でやったのが RPINOW で、UNO Q でやるのが UNQNOW です。

## 確認済みと未確認

| 項目 | 状態 |
| :---- | :---- |
| UNO Q からの ESP-NOW 送信 | ◎ スニファで受信確認（2026-12-17） |
| AP ではないこと | ◎ P2P-device 方式 |
| SSH との共存 | ◎ SSH で操作しながら送信 |
| ESP ノードでの受信 | ◎ ESP32-S3 で受信確認（2026-12-17） |
| ESP から UNO Q への受信 | ◎ ユニキャスト受信確認（2026-12-17） |
| 双方向 | ◎ 確認済み（2026-12-17） |

送信フレームは ESP32-C6 のスニファ（`examples/espnow_sniff.ino`、プロミスキャス受信、チャンネル 1）でこう見えました、MAC はマスク表示です。

```
[sniff] subtype 13 len 60 rssi -41 src 14:B5:CD:XX:XX:XX dst broadcast
  ESP-NOW v2: hello from unoQ 9
RX from 14:B5:CD:XX:XX:XX(unoQ): hello from unoQ 9
RX from DC:54:75:XX:XX:XX: hello unicast from ESP32-S3 656
```

## 仕組み

```
Arduino UNO Q                              ESP32-S3
+----------------------------+             +--------------+
| Linux                      |  ESP-NOW    |              |
|  unqNow.py                 | ----------> | esp_now      |
|   P2P-device (送信, 1ch)   |  broadcast  |              |
|   wlan0 登録 (受信)        | <---------- | unicast 返信 |
|  gate: cfg80211 + mac80211 |             +--------------+
|  SSH (5GHz wlan0)          |
+----------------------------+
        AP ではない
```

UNO Q 側は `src/unqNow.py`、Python 標準ライブラリだけで nl80211 を叩きます。まず P2P-Device を起こし、チャンネル 1 に居座って（REMAIN_ON_CHANNEL、0.9秒を2秒周期）ESP-NOW フレームを投げます。居座りを短く切るのは、長く居座ると同じ無線を共有する wlan0 の SSH が落ちるからです。wlan0 が 5GHz 接続なら、1ch 居座りの合間に SSH のパケットが通ります。

フレームは実物の ESP と同じ形です。subtype 13（Action）、カテゴリ 127、Espressif OUI `18 FE 34`、ランダム4バイト、ベンダー要素 `DD` の中にタイプ4・バージョン・ペイロード。ESP-NOW v2（最大 1470 バイト）対応で、`--espnow-version 1` で v1 にもなります。宛先はブロードキャスト、送信元は UNO Q の MAC、アドレス3もブロードキャストです。

送信で止まる場所が2つありました。1つ目は subtype です。最初 subtype 14（Action No Ack）で送っていて、スニファでは見えるのに ESP ノードは受けませんでした。実物の ESP32-S3 をスニファで見たら subtype 13 でした。2つ目は cfg80211 です。subtype 13 に直すと今度は `-95`（EOPNOTSUPP）で弾かれます。cfg80211 は P2P-device からの非公開アクションフレーム（カテゴリ4以外）を送信前に落とすからです。gate の1ハンク目（`net/wireless/mlme.c`）はその分類判定を開けます。

受信も止まる場所がありました。ESP 側は `hello from unoQ N` を受けるとフレームヘッダの送信元から UNO Q の MAC を覚えてピア登録し、ユニキャストで返します。ところが UNO Q 側に何も上がってきません。ath10k はフレームをホストへ渡していますが、mac80211 が未接続送信元の vendor specific アクションをユーザ空間へ渡す手前で落としていました。gate の2ハンク目（`net/mac80211/rx.c`）はそこを開けます。受信登録は P2P-device と wlan0 の両方に掛け、実際に届くのは同じ MAC を持つ wlan0 側です。wlan0 は上げたままにしてください。

gate は完成品いつものようにバイナリを同梱せず、`src/gate/buildGate.sh` を使って自分のカーネルに合わせて生成します。
置き換える前に vermagic が実行中カーネルと一致するか確認し、純正モジュールは `.gate-stock` に退避します。
無線ファームウェアはもちろん触りません。
周波数・出力・変調も変えません。ホスト側カーネルの分類判定2箇所だけです。

## 構成

- `src/unqNow.py` — UNO Q 側（標準ライブラリのみ）  
- `examples/espNowNode/espNowNode.ino` — ESP 側ノード（ESP32 / C3 / S3 / C6、Arduino core 3.x）  
- `examples/espnow_sniff.ino` — ESP 側スニファ（切り分け用）  
- `src/gate/gate.patch` / `src/gate/buildGate.sh` — ホスト側ゲート（cfg80211 送信＋mac80211 受信）

## 使い方

まず UNO Q で gate を入れて再起動します。完成品バイナリは同梱せず、自分のカーネルに合わせて生成します。

```
sh src/gate/buildGate.sh
sudo reboot
```

ESP 側に `examples/espNowNode/espNowNode.ino` を書き込んで、UNO Q 側は SSH のままこれです。

```
sudo python3 src/unqNow.py
sudo python3 src/unqNow.py --iface wlan0 --interval 5
sudo python3 src/unqNow.py --espnow-version 1
python3 src/unqNow.py --selftest
```

5 秒ごとにこう出ます、MAC は既定でマスク表示です。

```
TX broadcast: hello from unoQ 0
[diag] TX status: ACK (sent)
```

ESP 側に `RX from ... (unoQ)`、UNO Q 側に `RX from ...: hello unicast from ESP32-S3` が出れば双方向です。

## 確認手順

1. ESP32-C6 へ `examples/espNowNode/espNowNode.ino` を書き込みます。  
2. UNO Q で `sudo python3 src/unqNow.py` を実行します。  
3. C6 側に次が出れば ESP ノード受信の確認です。

```
RX from 14:B5:CD:XX:XX:XX(unoQ): hello from unoQ 0
unoQ peer added: 14:B5:CD:XX:XX:XX(unoQ)
TX unicast to unoQ: hello unicast from ESP 0
```

4. UNO Q 側に次が出れば双方向の確認です。

```
RX from XX:XX:XX:XX:XX:XX: hello unicast from ESP 0
```

## 経緯

2026-12-10 に UNO Q で初めて送ってみたら TX status は ACK なのに ESP ノードは受けず、でもスニファではフレームが見えていました。
2026-12-17 に UNQNOW として再開し、実物の ESP は subtype 13 で送ること、送信は cfg80211、受信は mac80211 の分類ゲートで止まっていたことを突き止めて、双方向を確認しました。
調べた範囲では、UNO Q の内蔵 Wi-Fi だけで ESP-NOW を双方向にやった先行例は見つかりませんでした。

UNO Q は Linux とマイコンが同居する基板で、そこから AP も IP ネットワークもなしに ESP32 ノードへ直接届く、SSH で入りながら送れるのは RPINOW には無かった形です。

## お願い

使われる皆様には申し訳ないのですが "人柱"となって検証頂きたいです。  
確認済みは UNO Q 1台と ESP32-S3 / C6 です。UNO Q のカーネルが更新されたら gate の作り直しは必要です。

STM32 側からは直接使えません。無線は Linux 側に付いているからです。がんばれば、STM32 から Linux 側へ橋渡しして `unqNow.py` に送らせる形なら使えます。あなたなら出来るっ！

## RPINOW との違い

| 項目 | RPINOW | UNQNOW |
| :---- | :---- | :---- |
| 基板 | Raspberry Pi Zero W | Arduino UNO Q |
| 無線 | BCM43438（2.4GHz） | WCN3990（2.4 / 5GHz） |
| 方式 | P2P-device、AP ではない | P2P-device、AP ではない |
| gate | cfg80211 送信＋brcmfmac 分類 | cfg80211 送信＋mac80211 受信 |
| Wi-Fi / SSH | 止める必要あり | 5GHz 接続のまま SSH 共存 |
| ESP からの受信 | ユニキャスト | ユニキャスト |
