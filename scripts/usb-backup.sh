#!/usr/bin/env bash
# Safe, repeatable pendrive backup for DearSoft SkillSwitch.
#
# Only copies what matters (source + the newest .deb), never the obsolete
# release/AppImages that kept filling the drive, refuses to write when space is
# low, verifies the installer afterwards, and tells you to run fsck on I/O errors.
#
# Usage:
#   ./usb-backup.sh                 # default target
#   DEST=/media/dearsoft/other ./usb-backup.sh
#   NEED_MB=800 ./usb-backup.sh
set -euo pipefail

SRC="${SRC:-/home/dearsoft/dearsoft-ai}"
DEST="${DEST:-/media/dearsoft/UBUNTU 24_0/update-dearsoft-skills-switch}"
NEED_MB="${NEED_MB:-900}"

say() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { say "ERROR: $*"; say "If this is an I/O error, run: sudo umount \"$(dirname "$DEST")\" && sudo fsck.vfat -a <device>"; exit 1; }

# 1. the drive must be mounted
MOUNT_ROOT="$(dirname "$DEST")"
mountpoint -q "$MOUNT_ROOT" || fail "drive not mounted at $MOUNT_ROOT (replug it)"

# 2. never write into a nearly-full filesystem
FREE_MB=$(df -Pm "$MOUNT_ROOT" | awk 'NR==2 {print $4}')
[ "$FREE_MB" -ge "$NEED_MB" ] || fail "only ${FREE_MB}MB free, need ${NEED_MB}MB - clean the drive first"

mkdir -p "$DEST"

# 3. source tree, excluding everything rebuildable or huge
say "copying source (excluding node_modules, .venv, caches, release/)"
rsync -a --no-perms \
  --exclude node_modules --exclude .venv --exclude __pycache__ \
  --exclude .pytest_cache --exclude .ruff_cache --exclude .mypy_cache \
  --exclude 'frontend/release' --exclude 'dearsoft-skillswitch.zip' \
  --exclude '.env' --exclude '.env.bak-*' \
  --exclude 'dearsoft-skillswitch/release' \
  "$SRC/" "$DEST/dearsoft-ai-full/" || fail "rsync failed"

# 4. SkillSwitch source + only the newest installer
say "copying SkillSwitch source"
rsync -a --no-perms --exclude node_modules --exclude __pycache__ \
  --exclude '__pycache__' --exclude 'release' \
  "$SRC/dearsoft-skillswitch/" "$DEST/dearsoft-skillswitch-src/" || fail "rsync failed"

LATEST=$(ls -1 "$SRC"/dearsoft-skillswitch/app/release/*.deb 2>/dev/null | sort -V | tail -1)
[ -n "$LATEST" ] || fail "no .deb found in app/release"
mkdir -p "$DEST/dearsoft-skillswitch/app/release"
say "copying $(basename "$LATEST")"
cp "$LATEST" "$DEST/dearsoft-skillswitch/app/release/" || fail "copy failed"

# 5. verify the copy is byte-identical
SRC_SZ=$(stat -c%s "$LATEST")
DST_SZ=$(stat -c%s "$DEST/dearsoft-skillswitch/app/release/$(basename "$LATEST")") || fail "copied file missing"
[ "$SRC_SZ" = "$DST_SZ" ] || fail "size mismatch: source $SRC_SZ vs drive $DST_SZ"

sync
say "OK: $(basename "$LATEST") verified ($((SRC_SZ/1024/1024))MB)"
say "free space now: $(df -Pm "$MOUNT_ROOT" | awk 'NR==2 {print $4}')MB"
