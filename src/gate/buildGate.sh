#!/bin/sh
# Build and install the UNQNOW gate modules (cfg80211 TX gate
# and mac80211 RX gate) on this UNO Q.
# No prebuilt binary is shipped.
# The radio firmware is not touched.
set -e
cd "$(dirname "$0")"
HERE=$PWD
KREL=$(uname -r)
KVER=$(echo "$KREL" | cut -d. -f1,2)
echo "kernel: $KREL"
export PATH=$PATH:/sbin:/usr/sbin
command -v modinfo >/dev/null || sudo apt-get install -y kmod
# Both must be loadable modules, not built in.
CFG_DST=$(modinfo -n cfg80211)
MAC_DST=$(modinfo -n mac80211)
echo "cfg80211: $CFG_DST"
echo "mac80211: $MAC_DST"
sudo apt-get update
# Headers must match the running kernel exactly. The Debian
# linux-headers-arm64 fallback is a different kernel, so it is
# not used: a module built against it will not load.
sudo apt-get install -y git build-essential bc bison flex \
  libssl-dev libelf-dev pahole xz-utils zstd "linux-headers-$KREL" || \
  sudo apt-get install -y git build-essential bc bison flex \
  libssl-dev libelf-dev pahole xz-utils zstd
HDR=/lib/modules/$KREL/build
if [ ! -d "$HDR" ]; then
  echo "no build tree for $KREL: $HDR" >&2
  echo "linux-headers-$KREL is not installed; stopping before build." >&2
  exit 1
fi
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git clone --depth 1 --filter=blob:none --sparse -b "v$KVER" \
  https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git "$WORK/linux" || \
git clone --depth 1 --filter=blob:none --sparse \
  https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git "$WORK/linux"
cd "$WORK/linux"
git sparse-checkout set net/wireless net/mac80211 include
git apply "$HERE/gate.patch"
make -C "$HDR" M="$PWD/net/wireless" modules
make -C "$HDR" M="$PWD/net/mac80211" modules
# Do not install a module the running kernel will refuse.
# Check both before installing either.
for KO in net/wireless/cfg80211.ko net/mac80211/mac80211.ko; do
  VERMAGIC=$(modinfo -F vermagic "$KO" | cut -d' ' -f1)
  if [ "$VERMAGIC" != "$KREL" ]; then
    echo "vermagic mismatch: $KO built $VERMAGIC, running $KREL" >&2
    echo "not installing." >&2
    exit 1
  fi
done
install_ko() {
  SRC=$1
  DST=$2
  [ -f "$DST.gate-stock" ] || sudo cp "$DST" "$DST.gate-stock"
  case "$DST" in
    *.xz) xz -c "$SRC" | sudo tee "$DST" >/dev/null ;;
    *.gz) gzip -c "$SRC" | sudo tee "$DST" >/dev/null ;;
    *.zst) zstd -c "$SRC" | sudo tee "$DST" >/dev/null ;;
    *) sudo cp "$SRC" "$DST" ;;
  esac
  echo "installed: $DST"
}
install_ko net/wireless/cfg80211.ko "$CFG_DST"
install_ko net/mac80211/mac80211.ko "$MAC_DST"
sudo depmod -a
echo "reboot to load. If Wi-Fi does not come back, restore from"
echo "a local console:"
echo "sudo cp $CFG_DST.gate-stock $CFG_DST"
echo "sudo cp $MAC_DST.gate-stock $MAC_DST"
echo "sudo depmod -a"
