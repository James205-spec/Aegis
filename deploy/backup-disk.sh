#!/usr/bin/env bash
# shellcheck disable=SC1111  # the typographic quotes are intended
# Connects a disk permanently for the encrypted backups of Ægis (docs/backups.md). Started by deploy/install.sh:
#
#   sudo ./deploy/install.sh --backup-disk /dev/sda1    a partition: mounted at /mnt/aegisbackup whenever it is plugged in
#   sudo ./deploy/install.sh --backup-disk /mnt/disk    a folder that is already mounted
#
# Never formats, never deletes. Ægis itself may only write to its data directory and to this one place.
set -euo pipefail

SERVICE_USER="${AEGIS_USER:-aegis}"
SYSTEMD="${AEGIS_SYSTEMD_DIR:-/etc/systemd/system}"
MOUNT="${AEGIS_BACKUP_MOUNT:-/mnt/aegisbackup}"
DROPIN="$SYSTEMD/aegis.service.d/sicherung.conf"
MARK="Set up by Ægis"
OLD_MARK="Von Ægis eingerichtet"  # up to 0.153
FOLDER=Aegis-Sicherung

say() { printf '\033[1;36m▸\033[0m %s\n' "$*"; }
ok() { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }
has_systemd() { [ -d /run/systemd/system ]; }

unit_name() { systemd-escape -p --suffix="$2" "$1"; }

remove_units() {
  local unit
  unit="$SYSTEMD/$(unit_name "$MOUNT" mount)"
  if [ -f "$unit" ] && grep -q -e "$MARK" -e "$OLD_MARK" "$unit"; then
    if has_systemd; then systemctl disable --now "$(basename "$unit")" >/dev/null 2>&1 || true; fi
    rm -f "$unit"
  fi
  rm -f "$DROPIN"
  rmdir "$(dirname "$DROPIN")" 2>/dev/null || true
  if has_systemd; then systemctl daemon-reload; fi
}

[ "$(id -u)" -eq 0 ] || die "Please start with sudo."
if [ "${1:-}" = --remove ]; then remove_units; exit 0; fi

TARGET="${1:-}"
[ -n "$TARGET" ] || die "Which disk? Example:  sudo ./deploy/install.sh --backup-disk /dev/sda1   (overview: lsblk -f)"
id "$SERVICE_USER" >/dev/null 2>&1 || die "Ægis is not installed yet. First:  sudo ./deploy/install.sh"

if [ -b "$TARGET" ]; then
  if [ "$(lsblk -nro NAME "$TARGET" | wc -l)" -gt 1 ]; then
    lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS "$TARGET" >&2
    die "$TARGET contains partitions. Please name one of them, e.g. ${TARGET}1."
  fi
  TYPE="$(blkid -p -o value -s TYPE "$TARGET" 2>/dev/null || true)"
  UUID="$(blkid -p -o value -s UUID "$TARGET" 2>/dev/null || true)"
  [ -n "$TYPE" ] && [ -n "$UUID" ] || die "$TARGET has no file system. Ægis never formats anything itself. To prepare an empty disk
  (deletes everything on it!):  sudo mkfs.ext4 -L aegisbackup $TARGET"
  OPTIONS="noatime,nosuid,nodev,noexec"
  OWNED="uid=$(id -u "$SERVICE_USER"),gid=$(id -g "$SERVICE_USER"),umask=0077"
  case "$TYPE" in
    ext2|ext3|ext4|xfs|btrfs|f2fs) ;;
    vfat|exfat) OPTIONS="$OPTIONS,$OWNED" ;;
    ntfs|ntfs3) TYPE=ntfs3; OPTIONS="$OPTIONS,$OWNED" ;;
    *) die "The file system “$TYPE” on $TARGET is not supported. Possible are ext4, xfs, btrfs, exFAT, FAT32 and NTFS." ;;
  esac
  [ "$TYPE" != vfat ] || warn "FAT32 can't store files over 4 GB. ext4 or exFAT is the better choice."
  WHERE="$(findmnt -nro TARGET -S "$TARGET" | head -n 1 || true)"
  case "$WHERE" in
    ""|"$MOUNT") ;;
    /media/*|/run/media/*) say "Unmounting $TARGET from $WHERE"; umount "$WHERE" ;;  # mounted by the desktop for one user only
    /|/boot|/boot/*|/usr|/var|/var/*|/home) die "$TARGET is the system disk ($WHERE). Please use an external disk." ;;
    *) die "$TARGET is already mounted at $WHERE. Then name the folder:  --backup-disk $WHERE" ;;
  esac
  if [ -z "$WHERE" ] && mountpoint -q "$MOUNT"; then
    die "Another disk is already mounted at $MOUNT. Please unmount it first:  sudo umount $MOUNT"
  fi
  mkdir -p "$MOUNT"
  UNIT="$(unit_name "$MOUNT" mount)"
  DEVICE="$(unit_name "/dev/disk/by-uuid/$UUID" device)"
  if [ -f "$SYSTEMD/$UNIT" ] && has_systemd; then systemctl disable "$UNIT" >/dev/null 2>&1 || true; fi  # another disk before
  cat > "$SYSTEMD/$UNIT" <<EOF
# $MARK (deploy/backup-disk.sh)
[Unit]
Description=Disk for the Ægis backups

[Mount]
What=/dev/disk/by-uuid/$UUID
Where=$MOUNT
Type=$TYPE
Options=$OPTIONS
TimeoutSec=60

# Started by the disk itself: at boot and whenever it is plugged in. A missing disk never holds up the boot.
[Install]
WantedBy=$DEVICE
EOF
  if has_systemd; then
    systemctl daemon-reload
    systemctl enable "$UNIT" >/dev/null 2>&1
    systemctl restart "$UNIT" || die "$TARGET could not be mounted. Details:  journalctl -u $UNIT -n 20"
  elif ! mountpoint -q "$MOUNT"; then
    mount -t "$TYPE" -o "$OPTIONS" "$TARGET" "$MOUNT"
  fi
  PLACE="$MOUNT"
elif [ -d "$TARGET" ]; then
  PLACE="$(cd "$TARGET" && pwd -P)"
  case "$PLACE" in
    /|/home|/home/*|/root|/root/*|/run/user/*|/tmp|/tmp/*|/var/tmp|/var/tmp/*|/etc|/etc/*|/usr|/usr/*|/boot|/boot/*|/dev|/dev/*|/proc|/proc/*|/sys|/sys/*)
      [ -n "${AEGIS_BACKUP_ANY_PLACE:-}" ] || die "$PLACE is off limits for Ægis. Please use a folder under /mnt, /media or /srv." ;;
  esac
  if [ "$(stat -c %d "$PLACE")" = "$(stat -c %d /)" ]; then
    warn "$PLACE is on the system disk. If that breaks, the backup is gone too."
  fi
else
  die "$TARGET does not exist. Connected disks:  lsblk -f"
fi

install -d "$PLACE/$FOLDER"
if ! chown -R "$SERVICE_USER:" "$PLACE/$FOLDER" 2>/dev/null; then
  # FAT, exFAT and NTFS have no owners, there the mount options decide
  runuser -u "$SERVICE_USER" -- test -w "$PLACE/$FOLDER" || die "Ægis may not write to $PLACE/$FOLDER."
else
  chmod 700 "$PLACE/$FOLDER" 2>/dev/null || true
fi

install -d "$(dirname "$DROPIN")"
cat > "$DROPIN" <<EOF
# $MARK (deploy/backup-disk.sh): the only place besides the data directory Ægis may write to
[Service]
ReadWritePaths=-"$PLACE"
EOF
if has_systemd; then
  systemctl daemon-reload
  systemctl restart aegis.service
fi
ok "Disk connected: $PLACE"
echo "  Continue in Ægis:  Settings → Backup → $PLACE → Use this disk"
