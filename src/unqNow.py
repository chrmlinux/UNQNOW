#!/usr/bin/env python3
"""UNQNOW: ESP-NOW node for Arduino UNO Q on stock firmware.

Test program for the certified-configuration route: no monitor
mode, no patched firmware. It uses the driver's normal P2P
machinery through nl80211 from pure Python (standard library
only):

  - creates and starts a P2P-Device wdev (the Wi-Fi Direct
    device interface the stock firmware supports),
  - registers for vendor-specific action frames whose body
    starts with the Espressif OUI (NL80211_CMD_REGISTER_FRAME),
  - sits in P2P listen on channel 1 (REMAIN_ON_CHANNEL),
  - transmits ESP-NOW broadcasts as management frames
    (NL80211_CMD_FRAME -> driver mgmt_tx -> firmware "actframe").

Whether the stock firmware reports received ESP-NOW broadcasts
to the host, and whether it transmits an Espressif-OUI action
frame outside a P2P session, is exactly what this test answers.
All kernel answers (errors, TX status) are printed verbatim.

Frame layout is the same proven code as unqNow.py.

Hardware result 2026-12-10: broadcast TX works, broadcast RX
does not reach the host (the stock firmware only reports
action frames addressed to this device), unicast RX works.
So ESP nodes send the unoQ a unicast copy as well.

ESP-NOW v2 (default): up to 1470 bytes per packet, split into
up to 6 vendor elements of at most 250 bytes each (ESP-IDF
Programming Guide v5.4, Frame Format). Each element's version
byte is 0x02, with bit 4 (0x10) set on every element except
the last ("more data"). v1 is one element, version byte 0x01,
at most 250 bytes. The management subtype is 13 (Action, 0xD0)
for both v1 and v2, as a real ESP32-S3 transmits
(sniffer-confirmed 2026-12-17). v2 devices receive v1 packets; v1 devices only see
the first element of a v2 packet.

Usage:
  sudo python3 unqNow.py [--iface wlan0] [--interval 5]
  sudo python3 unqNow.py --espnow-version 1
  python3 unqNow.py --selftest
"""

import argparse
import os
import select
import socket
import struct
import sys
import time

# --- ESP-NOW constants (same as unqNow.py) ---
ESP_NOW_OUI = b"\x18\xfe\x34"
CATEGORY_VENDOR_SPECIFIC = 0x7F
ELEMENT_ID_VENDOR = 0xDD
ESP_NOW_TYPE = 0x04
ESP_NOW_RESVER = 0x01
MAX_PAYLOAD_V1 = 250
MAX_PAYLOAD_V2 = 1470
MAX_PAYLOAD = MAX_PAYLOAD_V2
ELEMENT_MAX_BODY = 250
MAX_ELEMENTS = 6
BROADCAST = b"\xff" * 6
MAC_HDR_LEN = 24
PAYLOAD_OFFSET = MAC_HDR_LEN + 15


def mac_str(mac):
    return ":".join("%02X" % b for b in mac)


def node_label(text):
    parts = text.split()
    if len(parts) >= 3 and parts[0] == "hello" and parts[1] == "from":
        name = parts[2]
        return {"ESP32-S3": "S3", "ESP32-C3": "C3",
                "ESP32": "ESP32", "ESP": "ESP", "unoQ": "unoQ"}.get(name, name)
    return None


def disp_mac(mac, label=None, mask=False):
    if not mask:
        return mac_str(mac)
    s = mac_str(mac[:3]) + ":XX:XX:XX"
    if label:
        s += "(%s)" % label
    return s


def build_action_frame(src_mac, dst_mac, payload, seq=0,
                       random_values=None, version=2, subtype=14):
    if version not in (1, 2):
        raise ValueError("ESP-NOW version must be 1 or 2")
    max_len = MAX_PAYLOAD_V1 if version == 1 else MAX_PAYLOAD_V2
    if len(payload) > max_len:
        raise ValueError("payload too long: %d > %d"
                         % (len(payload), max_len))
    if random_values is None:
        random_values = os.urandom(4)
    # ESP transmits Action (subtype 13) for both v1 and v2
    # (confirmed by sniffer 2026-12-17: S3 v2 frame is D0)
    frame_control = bytes([0xD0 if subtype == 13 else 0xE0, 0x00])
    duration = b"\x00\x00"
    seq_ctrl = struct.pack("<H", (seq & 0xFFF) << 4)
    header = frame_control + duration + dst_mac + src_mac + BROADCAST + seq_ctrl
    # v2: payload split into elements of at most 250 bytes; the
    # version byte carries the "more data" flag (bit 4) on every
    # element except the last. v1: a single element, byte 0x01.
    chunks = [payload[i:i + ELEMENT_MAX_BODY]
              for i in range(0, len(payload), ELEMENT_MAX_BODY)] \
        or [b""]
    elements = b""
    for i, chunk in enumerate(chunks):
        if version == 1:
            ver_byte = 0x01
        else:
            ver_byte = 0x02 | (0x10 if i + 1 < len(chunks) else 0x00)
        elements += (
            bytes([ELEMENT_ID_VENDOR, 5 + len(chunk)])
            + ESP_NOW_OUI
            + bytes([ESP_NOW_TYPE, ver_byte])
            + chunk
        )
    body = (
        bytes([CATEGORY_VENDOR_SPECIFIC])
        + ESP_NOW_OUI
        + random_values
        + elements
    )
    return header + body


def parse_action_frame(frame):
    if len(frame) < PAYLOAD_OFFSET:
        return None
    if (frame[0] >> 2) & 0x03 != 0 or (frame[0] >> 4) not in (0x0D, 0x0E):
        return None
    dst = frame[4:10]
    src = frame[10:16]
    body = frame[MAC_HDR_LEN:]
    if body[0] != CATEGORY_VENDOR_SPECIFIC:
        return None
    if body[1:4] != ESP_NOW_OUI:
        return None
    # Walk the vendor elements from body offset 8, concatenating
    # their bodies. Stops at the element whose "more data" bit
    # (bit 4 of the version byte) is clear; a v1 frame has one.
    payload = b""
    off = 8
    while True:
        if len(body) < off + 7:
            return None
        if body[off] != ELEMENT_ID_VENDOR:
            return None
        element_len = body[off + 1]
        if element_len < 5 or len(body) < off + 2 + element_len:
            return None
        if body[off + 2:off + 5] != ESP_NOW_OUI:
            return None
        if body[off + 5] != ESP_NOW_TYPE:
            return None
        ver_byte = body[off + 6]
        if ver_byte & 0x0F not in (1, 2):
            return None
        payload += body[off + 7:off + 2 + element_len]
        if not (ver_byte & 0x10):
            break
        off += 2 + element_len
    return {"src": src, "dst": dst, "payload": payload}


# --- generic netlink (nl80211) minimal client ---
NETLINK_GENERIC = 16
GENL_ID_CTRL = 16
NLM_F_REQUEST = 0x01
NLM_F_ACK = 0x04
NLMSG_ERROR = 2
NLMSG_DONE = 3
SOL_NETLINK = 270
NETLINK_ADD_MEMBERSHIP = 1

CTRL_CMD_GETFAMILY = 3
CTRL_ATTR_FAMILY_ID = 1
CTRL_ATTR_FAMILY_NAME = 2
CTRL_ATTR_MCAST_GROUPS = 7
CTRL_ATTR_MCAST_GRP_NAME = 1
CTRL_ATTR_MCAST_GRP_ID = 2

# nl80211 commands (include/uapi/linux/nl80211.h, kernel 6.18)
CMD_GET_INTERFACE = 5
CMD_NEW_INTERFACE = 7
CMD_DEL_INTERFACE = 8
CMD_REMAIN_ON_CHANNEL = 55
CMD_CANCEL_REMAIN_ON_CHANNEL = 56
# the ready event is reported as CMD_REMAIN_ON_CHANNEL itself
CMD_READY_ON_CHANNEL = 55
CMD_REGISTER_FRAME = 58
CMD_FRAME = 59
CMD_FRAME_TX_STATUS = 60
CMD_START_P2P_DEVICE = 89
CMD_STOP_P2P_DEVICE = 90

# nl80211 attributes
ATTR_WIPHY = 1
ATTR_IFINDEX = 3
ATTR_IFNAME = 4
ATTR_IFTYPE = 5
ATTR_MAC = 6
ATTR_WIPHY_FREQ = 38
ATTR_FRAME = 51
ATTR_DURATION = 87
ATTR_COOKIE = 88
ATTR_FRAME_MATCH = 91
ATTR_ACK = 92
ATTR_FRAME_TYPE = 101
ATTR_OFFCHANNEL_TX_OK = 108
ATTR_DONT_WAIT_FOR_ACK = 142
ATTR_WDEV = 153

IFTYPE_P2P_DEVICE = 10
IFTYPE_MONITOR = 6
FREQ_CH1 = 2412
ACTION_FRAME_TYPE = 0x00D0  # mgmt, subtype 13


def attr(atype, payload):
    n = 4 + len(payload)
    pad = (4 - n % 4) % 4
    return struct.pack("<HH", n, atype) + payload + b"\x00" * pad


def attr_u32(atype, val):
    return attr(atype, struct.pack("<I", val))


def attr_u64(atype, val):
    return attr(atype, struct.pack("<Q", val))


def attr_u16(atype, val):
    return attr(atype, struct.pack("<H", val))


def attr_str(atype, s):
    return attr(atype, s.encode() + b"\x00")


def parse_attrs(buf, off=0):
    attrs = {}
    while off + 4 <= len(buf):
        n, t = struct.unpack_from("<HH", buf, off)
        if n < 4:
            break
        attrs.setdefault(t, []).append(buf[off + 4:off + n])
        off += (n + 3) & ~3
    return attrs


class Genl:
    def __init__(self):
        self.sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW,
                                  NETLINK_GENERIC)
        self.sock.bind((0, 0))
        self.seq = 0

    def dump(self, family, cmd, attrs=b"", timeout=3.0):
        """NLM_F_DUMP request; returns a list of (cmd, attrs)."""
        seq = self.send(family, cmd, attrs,
                        NLM_F_REQUEST | NLM_F_ACK | 0x0300)
        out = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for (mtype, mseq, mcmd, mattrs, err) in \
                    self.recv_all(deadline - time.monotonic()):
                if mtype == NLMSG_ERROR:
                    if err:
                        raise RuntimeError("dump cmd %d failed: %d"
                                           % (cmd, err))
                    continue
                if mtype == NLMSG_DONE:
                    return out
                if mcmd is not None:
                    out.append((mcmd, mattrs))
        return out

    def send(self, family, cmd, attrs=b"", flags=NLM_F_REQUEST):
        self.seq += 1
        genl = struct.pack("<BBH", cmd, 1, 0)
        msg = genl + attrs
        hdr = struct.pack("<IHHII", 16 + len(msg), family, flags,
                          self.seq, 0)
        self.sock.send(hdr + msg)
        return self.seq

    def recv_all(self, timeout=0.0):
        """Return list of (type, seq, cmd, attrs, err) tuples."""
        out = []
        r, _, _ = select.select([self.sock], [], [], timeout)
        if not r:
            return out
        data = self.sock.recv(65535)
        off = 0
        while off + 16 <= len(data):
            mlen, mtype, mflags, mseq, mpid = struct.unpack_from(
                "<IHHII", data, off)
            if mlen < 16:
                break
            payload = data[off + 16:off + mlen]
            if mtype == NLMSG_ERROR:
                err = struct.unpack_from("<i", payload, 0)[0]
                # the embedded copy of the original request header
                # carries its sequence number at payload+4+8
                eseq = mseq
                if len(payload) >= 16:
                    eseq = struct.unpack_from("<I", payload, 12)[0]
                out.append((mtype, eseq, None, {}, err))
            elif mtype == NLMSG_DONE:
                out.append((mtype, mseq, None, {}, 0))
            else:
                cmd = payload[0] if payload else None
                attrs = parse_attrs(payload, 4)
                out.append((mtype, mseq, cmd, attrs, 0))
            off += (mlen + 3) & ~3
        return out

    def request(self, family, cmd, attrs=b"", timeout=3.0,
                expect_response=True):
        """Send a request, wait for its response or error. Some
        commands have no response message and finish with the
        bare ACK; pass expect_response=False for those."""
        seq = self.send(family, cmd, attrs,
                        NLM_F_REQUEST | NLM_F_ACK)
        deadline = time.monotonic() + timeout
        events = []
        acked = False
        while time.monotonic() < deadline:
            for (mtype, mseq, mcmd, mattrs, err) in self.recv_all(
                    max(0.0, deadline - time.monotonic())):
                if mtype == NLMSG_ERROR:
                    if mseq != seq:
                        events.append((mtype, mcmd, mattrs))
                        continue
                    if err == 0:
                        acked = True
                        if not expect_response:
                            return (0, {}, events)
                        continue
                    return (err, {}, events)
                if mseq == seq and mtype == family:
                    return (0, mattrs, events)
                events.append((mtype, mcmd, mattrs))
        if acked:
            return (0, {}, events)
        return (-110, {}, events)  # ETIMEDOUT


def resolve_family(g, name):
    err, attrs, _ = g.request(
        GENL_ID_CTRL, CTRL_CMD_GETFAMILY,
        attr_str(CTRL_ATTR_FAMILY_NAME, name))
    if err:
        raise RuntimeError("GETFAMILY %s failed: %d" % (name, err))
    fam_id = struct.unpack("<H", attrs[CTRL_ATTR_FAMILY_ID][0])[0]
    grps = []
    if CTRL_ATTR_MCAST_GROUPS in attrs:
        outer = attrs[CTRL_ATTR_MCAST_GROUPS][0]
        # nested: each entry is itself an attribute list
        off = 0
        while off + 4 <= len(outer):
            n, t = struct.unpack_from("<HH", outer, off)
            if n < 4:
                break
            sub = parse_attrs(outer[off + 4:off + n], 0)
            if CTRL_ATTR_MCAST_GRP_ID in sub:
                grps.append(struct.unpack(
                    "<I", sub[CTRL_ATTR_MCAST_GRP_ID][0])[0])
            off += (n + 3) & ~3
    return fam_id, grps


def run_node(iface, interval, mask=True, version=2, subtype=13, via='p2p', rx_monitor=False):
    g = Genl()
    fam, grps = resolve_family(g, "nl80211")
    # mgmt frame RX and remain-on-channel events are multicast
    # on the "mlme" group; join every group to be safe
    for grp in grps:
        try:
            g.sock.setsockopt(SOL_NETLINK, NETLINK_ADD_MEMBERSHIP,
                              grp)
        except OSError as e:
            print("[diag] group %d join failed: %s" % (grp, e))

    # wlan0: wiphy via ifindex (GET_INTERFACE does not accept
    # an interface name, only an index or wdev id)
    with open("/sys/class/net/%s/ifindex" % iface) as f:
        ifindex = int(f.read().strip())
    err, attrs, _ = g.request(
        fam, CMD_GET_INTERFACE,
        attr_u32(ATTR_IFINDEX, ifindex))
    if err:
        raise RuntimeError("GET_INTERFACE %s failed: %d" % (iface, err))
    wiphy = struct.unpack("<I", attrs[ATTR_WIPHY][0])[0]

    # Prefer the P2P-Device wdev the driver itself created
    # (p2p-dev-wlan0): it owns the driver's single P2P device
    # slot. Only create our own when none exists.
    if via == 'sta':
        wdev = struct.unpack("<Q", attrs[ATTR_WDEV][0])[0]
        own_mac = attrs[ATTR_MAC][0]
        p2p_name = iface
        created = False
        print("using STA %s, MAC %s" % (iface, disp_mac(own_mac, "unoQ", mask)))
        return run_loop(g, fam, wdev, own_mac, p2p_name, interval, mask, version, subtype, created, via, sta_wdev=wdev, wiphy=wiphy if rx_monitor else None)
    sta_wdev = struct.unpack("<Q", attrs[ATTR_WDEV][0])[0] if ATTR_WDEV in attrs else None
    candidates = []
    created = False
    for (dcmd, dattrs) in g.dump(fam, CMD_GET_INTERFACE):
        if ATTR_IFTYPE not in dattrs or ATTR_WDEV not in dattrs:
            continue
        itype = struct.unpack("<I", dattrs[ATTR_IFTYPE][0])[0]
        iname = dattrs.get(ATTR_IFNAME, [b""])[0].rstrip(b"\0").decode(
            "utf-8", "replace")
        print("[diag] interface %s type %d" % (iname, itype))
        if itype == IFTYPE_P2P_DEVICE:
            candidates.append(
                (struct.unpack("<Q", dattrs[ATTR_WDEV][0])[0],
                 dattrs[ATTR_MAC][0], iname))
    if not candidates:
        p2p_name = "p2p-stock0"
        err, attrs, _ = g.request(
            fam, CMD_NEW_INTERFACE,
            attr_u32(ATTR_WIPHY, wiphy)
            + attr_str(ATTR_IFNAME, p2p_name)
            + attr_u32(ATTR_IFTYPE, IFTYPE_P2P_DEVICE))
        if err:
            raise RuntimeError("NEW_INTERFACE p2p failed: %d" % err)
        candidates.append(
            (struct.unpack("<Q", attrs[ATTR_WDEV][0])[0],
             attrs[ATTR_MAC][0], p2p_name))
        created = True

    # wpa_supplicant may already have started its own P2P
    # device (START then fails with -EBUSY): try each
    # candidate until one starts.
    wdev = None
    own_mac = None
    p2p_name = None
    last_err = None
    for (cwdev, cmac, cname) in candidates:
        err, _, ev = g.request(fam, CMD_START_P2P_DEVICE,
                               attr_u64(ATTR_WDEV, cwdev),
                               expect_response=False)
        for (etype, ecmd, eattrs) in ev:
            print("[diag] during START: type=%s cmd=%s"
                  % (etype, ecmd))
        if err:
            print("[diag] START_P2P_DEVICE wdev 0x%x failed: %d"
                  % (cwdev, err))
            last_err = err
            continue
        wdev, own_mac, p2p_name = cwdev, cmac, cname
        break
    if wdev is None:
        raise RuntimeError("START_P2P_DEVICE failed: %d" % last_err)
    print("[diag] P2P device started")
    print("using P2P device %s, MAC %s"
          % (p2p_name, disp_mac(own_mac, "unoQ", mask)))

    # show the started wdev as the kernel reports it now
    for (dcmd, dattrs) in g.dump(fam, CMD_GET_INTERFACE):
        if ATTR_WDEV in dattrs and \
                struct.unpack("<Q", dattrs[ATTR_WDEV][0])[0] == wdev:
            itype = struct.unpack("<I", dattrs[ATTR_IFTYPE][0])[0]
            print("[diag] target wdev iftype is %d" % itype)

    return run_loop(g, fam, wdev, own_mac, p2p_name, interval, mask, version, subtype, created, via, sta_wdev=sta_wdev, wiphy=wiphy if rx_monitor else None)


def run_loop(g, fam, wdev, own_mac, p2p_name, interval, mask, version, subtype, created, via, sta_wdev=None, wiphy=None):
    try:
        # register for ESP-NOW frames (vendor action, Espressif OUI)
        for ftype, match in [(ACTION_FRAME_TYPE, bytes([CATEGORY_VENDOR_SPECIFIC]) + ESP_NOW_OUI),
                             (ACTION_FRAME_TYPE, b""),
                             (0x00E0, b"")]:
            err, _, _ = g.request(
                fam, CMD_REGISTER_FRAME,
                attr_u64(ATTR_WDEV, wdev)
                + attr_u16(ATTR_FRAME_TYPE, ftype)
                + attr(ATTR_FRAME_MATCH, match),
                expect_response=False)
            print("[diag] register type %04x match %d: %s" % (ftype, len(match), "ok" if not err else err))
        # ath10k may deliver mgmt frames to the STA vdev
        # instead of the P2P-device vdev: register there too.
        if sta_wdev is not None and sta_wdev != wdev:
            err, _, _ = g.request(
                fam, CMD_REGISTER_FRAME,
                attr_u64(ATTR_WDEV, sta_wdev)
                + attr_u16(ATTR_FRAME_TYPE, ACTION_FRAME_TYPE)
                + attr(ATTR_FRAME_MATCH,
                       bytes([CATEGORY_VENDOR_SPECIFIC]) + ESP_NOW_OUI),
                expect_response=False)
            print("[diag] STA register: %s" % ("ok" if not err else err))

        mon_sock = None
        mon_wdev = None
        if wiphy is not None:
            err, mattrs2, _ = g.request(
                fam, CMD_NEW_INTERFACE,
                attr_u32(ATTR_WIPHY, wiphy)
                + attr_str(ATTR_IFNAME, "unqmon0")
                + attr_u32(ATTR_IFTYPE, IFTYPE_MONITOR))
            if err:
                print("[diag] monitor create failed: %d" % err)
            else:
                mon_wdev = struct.unpack("<Q", mattrs2[ATTR_WDEV][0])[0]
                import fcntl
                sctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                ifr = struct.pack("16sh", b"unqmon0", 0x1 | 0x100)
                fcntl.ioctl(sctl, 0x8914, ifr)  # SIOCSIFFLAGS up+promisc
                mon_sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003))
                mon_sock.bind(("unqmon0", 0))
                mon_sock.setblocking(False)
                print("[diag] monitor unqmon0 up")
        print("ESP-NOW stock-firmware node on %s, broadcast only, "
              "v%d (%d B)" % (p2p_name, version,
                             MAX_PAYLOAD_V1 if version == 1
                             else MAX_PAYLOAD_V2))

        def handle_event(cmd, mattrs):
            if ATTR_FRAME in mattrs and cmd != CMD_FRAME_TX_STATUS:
                if ATTR_FRAME not in mattrs:
                    return  # TX cookie reply, not a received frame
                p = parse_action_frame(mattrs[ATTR_FRAME][0])
                if p is not None:
                    text = p["payload"].decode("utf-8", "replace")
                    print("RX from %s: %s"
                          % (disp_mac(p["src"],
                                      node_label(text), mask),
                             text))
                else:
                    print("[diag] action frame, not ESP-NOW "
                          "(%d bytes)" % len(mattrs[ATTR_FRAME][0]))
            elif cmd == CMD_FRAME_TX_STATUS:
                ack = ATTR_ACK in mattrs
                print("[diag] TX status: %s"
                      % ("ACK (sent)" if ack else "no ACK"))
            elif cmd == CMD_READY_ON_CHANNEL:
                print("[diag] ready on channel")
            elif cmd == CMD_CANCEL_REMAIN_ON_CHANNEL:
                print("[diag] remain-on-channel ended")
            elif cmd is not None:
                print("[diag] nl80211 event cmd=%d attrs=%s" % (cmd, sorted(mattrs.keys())))

        counter = 0
        next_roc = 0.0
        next_tx = time.monotonic() + 1.0
        while True:
            now = time.monotonic()
            if now >= next_roc:
                err, rattrs, ev = g.request(
                    fam, CMD_REMAIN_ON_CHANNEL,
                    attr_u64(ATTR_WDEV, wdev)
                    + attr_u32(ATTR_WIPHY_FREQ, FREQ_CH1)
                    + attr_u32(ATTR_DURATION, 900),
                    timeout=2.0)
                if err:
                    print("[diag] REMAIN_ON_CHANNEL error: %d" % err)
                else:
                    print("[diag] listening on channel 1 (0.9 s)")
                for (etype, ecmd, eattrs) in ev:
                    if etype != NLMSG_ERROR and ecmd is not None:
                        handle_event(ecmd, eattrs)
                next_roc = now + 2.0
            if now >= next_tx:
                msg = ("hello from unoQ %d" % counter).encode()
                frame = build_action_frame(own_mac, BROADCAST, msg,
                                           seq=counter, version=version, subtype=subtype)
                g.send(fam, CMD_FRAME,
                       attr_u64(ATTR_WDEV, wdev)
                       + attr_u32(ATTR_WIPHY_FREQ, FREQ_CH1)
                       + attr(ATTR_OFFCHANNEL_TX_OK, b"")
                       + attr(ATTR_DONT_WAIT_FOR_ACK, b"")
                       + attr(ATTR_FRAME, frame),
                       NLM_F_REQUEST)
                print("TX broadcast: hello from unoQ %d" % counter)
                counter += 1
                next_tx = now + interval
            if mon_sock is not None:
                try:
                    while True:
                        pkt = mon_sock.recv(65535)
                        if len(pkt) > 4:
                            rt_len = struct.unpack_from("<H", pkt, 2)[0]
                            frame = pkt[rt_len:]
                            p = parse_action_frame(frame)
                            if p is not None and p["src"] != own_mac:
                                text = p["payload"].decode("utf-8", "replace")
                                print("RX(mon) from %s: %s" % (disp_mac(p["src"], node_label(text), mask), text))
                except BlockingIOError:
                    pass
            for (mtype, mseq, cmd, mattrs, err) in g.recv_all(0.3):
                if mtype == NLMSG_ERROR:
                    if err:
                        print("[diag] netlink error: %d" % err)
                    continue
                handle_event(cmd, mattrs)
    except KeyboardInterrupt:
        pass
    finally:
        if via == 'p2p':
            g.send(fam, CMD_STOP_P2P_DEVICE, attr_u64(ATTR_WDEV, wdev))
        if mon_wdev is not None:
            g.send(fam, CMD_DEL_INTERFACE, attr_u64(ATTR_WDEV, mon_wdev))
        if created:
            g.send(fam, CMD_DEL_INTERFACE, attr_u64(ATTR_WDEV, wdev))
        print("stopped")


def selftest():
    ok = 0
    total = 0

    def check(name, cond):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
        else:
            print("FAIL: %s" % name)

    src = bytes.fromhex("B827EB112233")
    payload = b"hello from unoQ 42"
    f = build_action_frame(src, BROADCAST, payload, seq=7,
                           random_values=b"\x01\x02\x03\x04", version=1)
    p = parse_action_frame(f)
    check("round-trip src", p is not None and p["src"] == src)
    check("round-trip payload", p is not None and p["payload"] == payload)
    check("subtype 14 default", f[0] == 0xE0)
    f2 = bytearray(f)
    f2[0] = 0xE0  # subtype 14 (action no ack), ESP-IDF v2 form
    p2 = parse_action_frame(bytes(f2))
    check("subtype 14 accepted", p2 is not None and p2["payload"] == payload)
    bad = bytearray(f)
    bad[25] = 0x00  # break the OUI
    check("bad OUI rejected", parse_action_frame(bytes(bad)) is None)
    check("masked unoQ label",
          disp_mac(src, node_label("hello from unoQ 1"), True)
          == "B8:27:EB:XX:XX:XX(unoQ)")
    check("nl attr round-trip",
          parse_attrs(attr_u32(ATTR_WIPHY_FREQ, FREQ_CH1))[ATTR_WIPHY_FREQ][0]
          == struct.pack("<I", FREQ_CH1))
    # v2: short payload, single element, subtype 14, version 0x02
    f_v2 = build_action_frame(src, BROADCAST, payload, seq=7,
                              random_values=b"\x01\x02\x03\x04", version=2)
    p_v2 = parse_action_frame(f_v2)
    check("v2 short round-trip",
          p_v2 is not None and p_v2["payload"] == payload
          and f_v2[0] == 0xE0 and f_v2[MAC_HDR_LEN + 14] == 0x02)
    # v2: 300 bytes -> 2 elements, first has "more data" (0x12)
    big300 = bytes(range(256)) + b"x" * 44
    f300 = build_action_frame(src, BROADCAST, big300, seq=8,
                              random_values=b"\x01\x02\x03\x04", version=2)
    p300 = parse_action_frame(f300)
    check("v2 300-byte round-trip",
          p300 is not None and p300["payload"] == big300
          and f300[MAC_HDR_LEN + 14] == 0x12)
    # v2: 1470 bytes -> 6 elements, first five 0x12, last 0x02
    big1470 = bytes((i * 7) % 256 for i in range(1470))
    f1470 = build_action_frame(src, BROADCAST, big1470, seq=9,
                               random_values=b"\x01\x02\x03\x04", version=2)
    p1470 = parse_action_frame(f1470)
    last_off = MAC_HDR_LEN + 8 + 5 * (2 + 255)
    check("v2 1470-byte round-trip",
          p1470 is not None and p1470["payload"] == big1470
          and f1470[last_off + 6] == 0x02
          and f1470[MAC_HDR_LEN + 14] == 0x12)
    check("v2 too long rejected",
          _raises(lambda: build_action_frame(
              src, BROADCAST, b"x" * 1471, version=2)))
    check("v1 too long rejected",
          _raises(lambda: build_action_frame(
              src, BROADCAST, b"x" * 251, version=1)))
    print("selftest: %d/%d passed" % (ok, total))
    return 0 if ok == total else 1


def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--iface", default="wlan0")
    ap.add_argument("--interval", type=float, default=5.0)
    ap.add_argument("--espnow-version", type=int, default=2,
                    choices=[1, 2])
    ap.add_argument("--subtype", type=int, default=13, choices=[13, 14])
    ap.add_argument("--rx-monitor", action="store_true")
    ap.add_argument("--via", default="p2p", choices=["p2p", "sta"])
    ap.add_argument("--mask", action="store_true", default=True)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if os.geteuid() != 0:
        print("run with sudo", file=sys.stderr)
        return 1
    run_node(args.iface, args.interval, mask=args.mask,
             version=args.espnow_version, subtype=args.subtype, via=args.via, rx_monitor=args.rx_monitor)
    return 0


if __name__ == "__main__":
    sys.exit(main())
