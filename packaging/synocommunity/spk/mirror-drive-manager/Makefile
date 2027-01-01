SPK_NAME = mirror-drive-manager
SPK_VERS = 0.10.1
SPK_REV = 1
SPK_ICON = src/mirror-drive-manager.png

DEPENDS = cross/mirror-drive-manager

# Python, shell and JavaScript only (python3 from DSM 7)
override ARCH = noarch

REQUIRED_MIN_DSM = 7.0

MAINTAINER = davemc50
DISPLAY_NAME = Mirror Drive Manager
DESCRIPTION = See and manage the Linux md arrays, partitions and LVM layers under your storage pools. Replace, reshape, merge, wipe, copy and measure drives. Every action shows its commands, a time estimate and how to undo it before it starts. Preview: have a backup before you change arrays.
CHANGELOG = "Initial package release."

HOMEPAGE = https://github.com/davemc50/mirror-drive-manager
SUPPORTURL = https://github.com/davemc50/mirror-drive-manager/issues
LICENSE  = GPL-3.0

include ../../mk/spksrc.common.mk

LICENSE_FILE = $(WORK_DIR)/mirror-drive-manager-$(SPK_VERS)/LICENSE

# The package itself runs nothing: the window is a DSM desktop app, and the work is done by a
# service that must be root. The boot-up task copies the program to a folder only root can
# write to, after checking every file against the checksums inside the script, and starts it.
# The service removes itself a few minutes after the package is uninstalled.
SERVICE_USER = auto
STARTABLE = no
SCHEDULED_TASK_BOOTUP = $(patsubst $(CURDIR)/%,%,$(WORK_DIR))/mirror-drive-manager-bootup.sh
SCHEDULED_TASK_DESC = It installs and starts the service that reads and changes drives and arrays. Without it the package cannot see any drive

DSM_UI_DIR = ui
DSM_APP_NAME = MirrorDriveManager.Instance

# The package from the GitHub releases uses the same service; only one of them may be installed.
SPK_CONFLICT = MirrorDriveManager

include ../../mk/spksrc.spk.mk

# Written by cross/mirror-drive-manager
$(WORK_DIR)/mirror-drive-manager-bootup.sh: depend ;
