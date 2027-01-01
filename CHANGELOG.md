# Changes

## 0.10.1 (preview)

- The same source can now be packaged under another name (`tools/stage.sh`), for SynoCommunity.
- The enable step can safely run at every start of the NAS.

## 0.10.0 (preview)

- **Network drives (iSCSI).** Borrow a drive from another NAS: as a stand-in for a dead drive, or as a folder when a volume is full. Two new wizards. Connects again after outages and restarts.
- **Sandbox.** The whole app on a simulated NAS, without a Synology. New tests break every step of every action.
- Safer: the enable step now lives in a folder only root can write to, and checks every program file before it installs it. **The line in Task Scheduler has changed**: copy the new one from the app.
- Fixed: two drives that report the same serial number could be mixed up. They are now told apart, and never wiped.
- Fixed: one unreadable volume kept all menus from opening.
- Fixed: a job could start when the system disk was full and nothing could be logged.

## 0.9.0 (preview)

First version: overview map, storage, drives with SMART, partitions and LVM, SSD cache, nine wizards, speed tests with A/B comparison, wiping, bit-for-bit copies, wipe station, activity, command log, drive history with notes, `synoctl-md`.

Tested on a DS920+ with DSM 7.4.1. SSD features are experimental.
