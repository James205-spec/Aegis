# Backups

Ægis writes an encrypted backup of everything to an external disk every night, and once a week it proves that the newest
one can really be restored. The code is in `aegis/sicherung.py`, the page is **Settings → Backup**.

## Set it up

1. **Connect a disk.** On a Mac or PC just plug it in. On a Raspberry Pi connect it once from the Ægis folder:

   ```bash
   lsblk -f                                       # find the partition, e.g. /dev/sda1
   sudo ./deploy/install.sh --backup-disk /dev/sda1
   ```

   The disk is mounted at `/mnt/aegisbackup` whenever it is plugged in. A missing disk never holds up the boot. Nothing is
   formatted or erased. ext4, xfs, btrfs, exFAT, FAT32 and NTFS work. A folder that is already mounted works too:
   `--backup-disk /mnt/platte`.
2. **Choose the disk** in Settings → Backup.
3. **Write down the backup code.** It appears once. Without it nobody can open a backup, including you.

From then on it runs by itself. "Back up now" and "Test restore now" are there for the impatient, in the chat and on
Telegram you can ask "Is the backup okay?" or say "Back up now".

## What happens when

| | |
| --- | --- |
| Every night (3:00, can be changed) | One complete backup |
| Disk was missing or full | Retry every hour, so plugging it in is enough |
| Once a week, and after the very first backup | Restore test |
| 2 days without a backup, or a failed restore test | Administrators get a notification |
| Always kept | 7 daily, 4 weekly and 6 monthly backups; older ones are removed |

**The restore test** reads every file back from the disk, checks its checksum, restores the databases under a new key into
an empty folder, opens them the way a new device would, and compares the number of accounts, knowledge bases, documents and
chats with what was backed up. The folder is deleted afterwards. The running Ægis isn't touched.

## What is in it

All accounts, chats, settings, API keys and knowledge bases. **Not included:** downloaded and trained AI models (large, and
they can be downloaded or shared between devices again) and the pairing of Mac, PC and iPhone.

## Restore

- **New or empty device:** connect the disk, open Ægis, and choose "Restore a backup" on the first-setup page. Enter the
  code, then sign in with your existing account. The nightly backups carry on with the same code.
- **Existing Ægis:** Settings → Backup → Restore a backup. This needs the backup code and your admin password. The current
  state is kept in the data directory as `vor-uebernahme-<date>`.

Pair Mac, PC and iPhone again afterwards.

## Security

- The databases are encrypted with AES-256 (SQLCipher) under a key made for that one backup. That key sits in
  `umschlag.json`, sealed with AES-256-GCM under a key derived from the backup code (scrypt, 100 bits of randomness).
- Ægis stores only the derived key, encrypted with the master key, never the code itself. The master key is not on the disk.
- On the Pi the service may write to its data directory and to this disk, nothing else (`ReadWritePaths` in a systemd
  drop-in). The disk is mounted with `nosuid,nodev,noexec`.
- Before the first account exists, the first-setup page only looks at connected disks, never at other folders.
- The chat can start a backup and report its state. It can't set one up, show the code or restore.

## List the backups without a browser

```bash
cd /opt/aegis/app && sudo /opt/aegis/venv/bin/python -m aegis.sicherung /mnt/aegisbackup
```

Tests: `tests/test_sicherung.py`, `tests/test_backup_disk.py`, `node e2e/sicherung.mjs`. Not yet tried on a real Raspberry
Pi with a USB disk: mounting was tested with a loop device, without a running systemd.
