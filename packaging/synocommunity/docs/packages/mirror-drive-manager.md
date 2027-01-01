---
title: Mirror Drive Manager
description: See and manage the md arrays, partitions and LVM layers under DSM storage pools
tags:
  - packages
  - storage
  - raid
---

# Mirror Drive Manager

Mirror Drive Manager shows the Linux md arrays, partitions and LVM layers under your storage pools, and runs jobs that Storage Manager does not offer: replacing a drive while the old one is still in, merging two arrays of one pool, bringing back a drive that dropped out, wiping and bit-for-bit copies. Every action shows its commands, a time estimate and how to undo it before it starts.

!!! warning "Have a backup"
    This package changes drives and arrays. It refuses what it cannot do safely and asks for a typed word before it destroys data, but no tool replaces a backup.

## Package Information

| Property | Value |
|----------|-------|
| Package Name | mirror-drive-manager |
| Upstream | [github.com/davemc50/mirror-drive-manager](https://github.com/davemc50/mirror-drive-manager) |
| License | GPL-3.0 |
| Requires | DSM 7.0 or later |
| Tested on | DS920+ (x86_64), DSM 7.4.1. Not tested on ARM models |

## Installation

1. Install **Mirror Drive Manager** from Package Center
2. In the last step of the wizard, leave the box ticked and enter your DSM password. This creates the task `mirror-drive-manager-bootup`, which runs as root
3. Open **Mirror Drive Manager** from the main menu. Only members of the administrators group can use it

!!! note "Package from the GitHub releases"
    The upstream package (`MirrorDriveManager`) uses the same service. Uninstall it first; only one of the two can be installed. Notes and drive history are kept.

## What Runs as Root

DSM does not let a package read or change drives, so a service does that work as root:

- The boot-up task checks every program file against checksums inside the task's own script, copies them to `/usr/local/lib/mirror-drive-manager`, where only root can write, and starts the service. If a file was changed, it stops and changes nothing.
- The desktop window runs as the package user. It passes requests on only for a signed-in administrator.
- The service removes itself a few minutes after the package is uninstalled. Notes and drive history stay in `/usr/local/etc/mirror-drive-manager`, also if you choose to erase the data files. Delete that folder as root if you want them gone.

## Command Line

`sudo synoctl-md status` shows the same as the window. `sudo synoctl-md --help` lists the rest.

## Troubleshooting

### The Window Asks to Enable the Service

The task was not created or has not run yet. Open **Control Panel** > **Task Scheduler**, select `mirror-drive-manager-bootup` and choose **Run**. If it is not there, the window shows how to create it.
