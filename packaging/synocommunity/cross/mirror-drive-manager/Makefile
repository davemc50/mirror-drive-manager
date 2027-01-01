PKG_NAME = mirror-drive-manager
PKG_VERS = 0.10.1
PKG_EXT = tar.gz
PKG_DIST_NAME = v$(PKG_VERS).$(PKG_EXT)
PKG_DIST_SITE = https://github.com/davemc50/mirror-drive-manager/archive/refs/tags
PKG_DIST_FILE = $(PKG_NAME)-$(PKG_VERS).$(PKG_EXT)
PKG_DIR = $(PKG_NAME)-$(PKG_VERS)

DEPENDS =

HOMEPAGE = https://github.com/davemc50/mirror-drive-manager
COMMENT  = See and manage the Linux md arrays, partitions and LVM layers under DSM storage pools.
LICENSE  = GPL-3.0

INSTALL_TARGET = mirror-drive-manager_install

include ../../mk/spksrc.cross-install.mk

# tools/stage.sh lays out the package files and writes the script that root runs, with the
# checksums of those files inside. That script is no package file: spk/mirror-drive-manager
# ships it as its boot-up task.
.PHONY: mirror-drive-manager_install
mirror-drive-manager_install:
	cd $(WORK_DIR)/$(PKG_DIR) && sh tools/stage.sh $(STAGING_INSTALL_PREFIX) $(WORK_DIR)/mirror-drive-manager-bootup.sh \
	    mirror-drive-manager sc-mirror-drive-manager /var/packages/mirror-drive-manager/scripts/scheduled_task_bootup
