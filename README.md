# Mirror Drive Manager

**See what is really going on under your Synology storage pool, and use all of it.**

Your Synology keeps its data on Linux *mirror drives* (md), the same open-source RAID that runs a large part of the internet. It can do much more than Storage Manager shows. Mirror Drive Manager puts those abilities in a window that looks and works like the DSM you know, explains them in plain words, and shows every command it runs.

![Drives, arrays, pool and volume in one picture](docs/img/overview.png)

> **Status: 0.10, a preview.** Tested on a DS920+ (Intel) with DSM 7.4.1, not yet on ARM models. The SSD features have only been tested on virtual drives, and network drives only within one NAS so far. Have a backup before you change arrays. No tool replaces one.

## What you get

| You want to… | How it helps |
| --- | --- |
| **Understand your NAS** | One picture shows which drive carries which array, and which array carries which volume. Partitions, pools and volumes are laid out in readable tables. |
| **Move to smaller or equal drives** | *Reclaim a long tail*: SHR on mixed drives adds a second array on the end of the larger ones. If nothing has landed there yet, it can go, without moving any data. |
| **Tidy up after an upgrade** | *Turn two arrays into one*: five equal drives need one array, not two stacked ones. |
| **Survive two failures** | *SHR-1 to SHR-2, the fast way*: keeps your data where it is and only writes the second parity to the new drive. Hours, not days. |
| **Replace a drive without risk** | Copies old to new while both are in the NAS. Your protection never drops. |
| **Bring back a drive that dropped out** | Switches its bay off and on by software, then copies only what changed. Minutes instead of a day. |
| **Survive the wait for a new drive** | A drive died on Friday and the shop opens on Monday? Borrow disk space from another NAS over the network. It stands in for the missing drive until the real one arrives. |
| **Get out of a full volume** | The same borrowed space can appear as a folder inside a shared folder, so you can move old files there. |
| **Sell or return a drive** | Wipe it, check it, and leave a marker with the date and the number of bytes. Or turn a spare NAS into a wiping station. |
| **Save a failing drive** | Bit-for-bit copy that retries bad spots, skips what is lost, and lists exactly where. |
| **Get more speed** | Measure, change one setting, measure again. A and B run in turns, and it only names a winner when the difference is real. |
| **Use half of your SSDs as cache** | And the other half as a fast folder. *(experimental)* |
| **Know your drives** | Health values explained one by one, your own notes ("new, arrived Friday"), and a history of every drive that has ever been in the NAS. |

### Safe by design

![Every action shows its plan first](docs/img/plan.png)

- **You see the plan first**: what will happen, how long it takes, how to undo it.
- **If something can't be done, it tells you why**, instead of hiding the button.
- **Anything that destroys data asks you to type a word.**
- **If the drives change between the plan and your click, it stops.**
- **Green is good, red is not.** Every result comes back to the screen.
- Hover over any **?** for a short explanation.

## Install

You need DSM 7.0 or newer and an administrator account.

1. Download the `.spk` file from the [releases](https://github.com/davemc50/mirror-drive-manager/releases).
2. Open **Package Center**, choose **Manual Install**, and pick the file. DSM warns that it doesn't come from Synology. That is correct.
3. Open **Mirror Drive Manager**. It asks for one more step: DSM doesn't let outside packages touch drives, so you switch that on yourself. The window shows how, in Task Scheduler, with one line to paste.

After an update, run that same task again. To remove everything, uninstall the package; the service takes itself away a few minutes later. Your arrays aren't affected by installing or removing it.

## First steps

1. **Overview.** Do all drives have the same colours? Then your pool is simple. A second colour at the bottom of some drives is a long tail.
2. **HDD/SSD, Health.** Look for orange and red.
3. **Storage, ••• next to an array, Check.** Do this a few times a year.
4. **Wizards.** Pick what you want to do. You can stop at any point, even restart the NAS: the wizard looks at the drives, not at its memory, and shows the step you are at.

![A wizard](docs/img/wizard.png)

## Borrowing a drive from another NAS

Any Synology can lend disk space to another one (in its SAN Manager: create a LUN and a target, with a CHAP password). This app connects to it and treats it as a drive in a bay. Two wizards use that:

- ***A drive died and there is no spare***: the network drive takes the missing place in your array, so a second failure no longer means losing everything.
- ***Volume full***: the network drive becomes a folder in a shared folder.

![A network drive stands in for the missing one](docs/img/network.png)

What to expect:

- **It is slower.** Writing goes at network speed. It is meant for days, not years.
- **If the network drops, nothing is lost.** Writing pauses for about 25 seconds, then the array carries on without the borrowed drive. When the network is back, it rejoins by itself and copies only what changed.
- **It survives a restart.** The NAS starts without it, then connects it again.
- **Some things are refused, on purpose:** DSM's own system on a network drive, a pool that can't live without it, or more network drives than the array could lose at once.
- **Both machines need to stay on**, and the folder has only one copy unless the other machine is backed up.

## Questions

**Does this void my warranty or upset Synology support?** They may ask you to undo changes made outside DSM. Storage Manager keeps working with the arrays, and still shows and repairs them.

**Will DSM updates break it?** It uses the standard Linux tools inside DSM. After a large update, open it once and look. If a format has changed, the app refuses to write to it.

**What can't it do?** Some things need a newer Linux than DSM has, or parts that DSM leaves out: checksums on every drive, a write journal, flexible caches, ZFS. The app lists them with the reason. If you need them, look at TrueNAS or plain Linux: your knowledge of arrays comes with you.

**Why does this exist?** Because the RAID in your NAS is open source and belongs to everyone. People should be able to see it, understand it, and use what it can do.

---

## For advanced users

Everything is also there on the command line, through the same checks:

```
$ sudo synoctl-md status
$ sudo synoctl-md actions array md2                 # what is possible now, and why the rest isn't
$ sudo synoctl-md plan array.to_raid6 array=md2 part=sata5p5
$ sudo synoctl-md run  array.to_raid6 array=md2 part=sata5p5 --confirm CONVERT --wait
$ sudo synoctl-md wizard tail vg1
$ sudo synoctl-md log mdadm                         # every command run so far
```

`plan` never changes anything. `run` makes a fresh plan, so there is no gap between check and action. Add `--json` to any command. Exit codes: 0 fine, 1 refused or failed, 2 wrong usage, 3 service not running.

![The log](docs/img/log.png)

What it does under the hood:

| Action | The idea |
| --- | --- |
| Fast RAID 6 | `mdadm --grow --level=6 --layout=preserve`. All Q parity sits on the new drive. Such an array can't be widened without a full rewrite, and the app says so. |
| Protected replace | `mdadm --replace X --with Y` |
| Quick return | Internal bitmap, then `--re-add`. The power cycle uses `syno_power_ctrl` of the SATA host. |
| Merge | Drop the empty array from LVM, join partition *n+1* to *n* in the GPT, tell the kernel with `BLKPG`, then `mdadm --grow --size=max` and `pvresize`. The start sector never moves. The old tables are saved. |
| Free the tail | Finds the last Btrfs extent (`btrfs-debug-tree -t 4`), shrinks, and looks again. If data has appeared beyond the new end, it goes back. |
| Clean DSM's register | DSM keeps a list of arrays in `space_table`. Arrays removed by hand stay there and block later repairs. |
| Network drive | DSM has an iSCSI initiator but no window for it. The session time-out goes from 120 to 15 seconds, the array always gets a bitmap, mirrors get `--write-mostly`, and only `--re-add` ever happens by itself. There is no NBD in DSM's kernel. |
| Zero-fill marker | A GPT with one partition named `zerofilled`, plus a line of text in the boot area: `head -c 440 /dev/sataX \| strings`. The name shows in `parted`, `gdisk` and `fdisk -x`; plain `fdisk -l` shows only a Linux partition. |

Good to know:

- DSM turns off change lists (bitmaps) when it repairs or expands. Check afterwards.
- After an array has been removed, restart before anything else touches the pool. The app keeps reminding you.
- Settings such as the stripe cache go back to DSM's values at a restart.
- Wiping with zeros doesn't reach the spare cells of an SSD. Use TRIM or secure erase.
- State is in `/usr/local/etc/mirror-drive-manager`: notes, history, log, saved partition tables and LVM layouts.

### Your own package source

`tools/package-source.py 8099` serves the newest build in `dist/`. Add `http://that-machine:8099/` under Package Center, Settings, Package Sources.

## For AI assistants

If you are an AI working on someone's NAS, please read [docs/AI.md](docs/AI.md) first. In short: use `synoctl-md` rather than raw `mdadm`, read the plan to your user before you run it, never type a confirmation word that your user hasn't agreed to, and don't work around a refusal. It is there because someone could lose their photos.

## For developers

```
src/lib/mdm/inventory.py  reads drives, arrays, LVM, volumes, cache
src/lib/mdm/ops.py        every action, as a plan: checks, warnings, steps, estimate, confirmation
src/lib/mdm/wizards.py    guided jobs, worked out from the live state each time
src/lib/mdm/netdrive.py   iSCSI drives: connect, reconnect, rejoin
src/lib/mdm/media.py      wipe, copy, erase, speed tests
src/lib/mdm/gpt.py        partition tables
src/lib/mdm/dsmreg.py     DSM's own array register
src/lib/mdm/service.py    root service: jobs, drive history, wipe station, socket
src/bin/synoctl-md        command line
src/ui/                   the window: plain JavaScript, no build step, no libraries
```

**How the pieces talk.** The browser talks to `api.cgi`, which runs as the package's own user without rights. It asks DSM whether the session, the CSRF token and the administrator group are in order, and passes the request to a Unix socket. The root service behind it only knows named actions with checked values; there is no way to send it a command line. Its code is in a folder that only root can write to.

**Add an action** by writing one function in `ops.py`:

```python
@op('array.example', 'Care', 'array', 'What it does and why, for someone who has never seen a terminal.', 'Button text')
def _(e, q, p):
    a = array(e, q)                       # e: the inventory, q: the values, p: the plan
    if a['degraded']:
        p.block('Say why not, in one sentence')
    p.cmd('mdadm', '--example', '/dev/' + a['name'], desc='What this step does')
    p.ask('type', 'WORD')                 # 'none', 'yes' or 'type'
```

The menu, the form, the time estimate, the log and the command line follow by themselves.

**Try it without a Synology.** `python3 tools/sandbox.py` runs the real interface and the real engine on a NAS that exists only in memory. Open http://localhost:8098/, kill a drive, and see what the wizards suggest. There are eight machines to choose from, one of them full of oddities.

**Test.** There are three layers, because each finds what the others can't:

| Layer | What is real | What it is for |
| --- | --- | --- |
| Simulated NAS | The engine | Every action, broken at every step: the command fails, each drive in turn dies, the power goes. Hundreds of runs in seconds. One failure from a healthy start must never lose data. |
| Virtual drives | Engine, kernel, md, LVM, file systems | Drives that die during a conversion, crashes, foreign labels, damaged partition tables, a full system disk, a network that freezes and comes back |
| Real drives | Everything | Power cycles, SMART, full wipes, rebuilds |

The last two only on a NAS you don't need.

```
python3 tests/test_unit.py && python3 tests/test_sim.py     # anywhere, no root
tools/push-test.sh root@nas && tools/run-lab.sh root@nas    # real md, LVM and Btrfs on virtual drives
tools/deploy-test.sh root@nas                               # build, install, enable
DSM_URL=… DSM_USER=… DSM_PASSWORD=… NAS_SSH=root@nas python3 tests/test_ui.py
tests/hardware.sh "Drive 4" "Drive 1"                       # on the NAS: wipes and rebuilds the first one for real
```

`tests/lab.sh up shr` puts the app in lab mode: it then only shows and touches virtual drives. That is also a good way to try the wizards.

**Build:** `tools/build.sh` writes the package to `dist/`. The same commit gives the same file.

## Licence

[GPL-3.0](LICENSE). Synology, DSM and Synology Hybrid RAID are trademarks of Synology Inc. This project is independent, and not made, endorsed or supported by Synology.
