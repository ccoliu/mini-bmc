################################################################################
#
# sensord
#
################################################################################

# The source is in this repository: sensord/, two levels above br2-external/.
SENSORD_VERSION = 1.0
SENSORD_SITE = $(BR2_EXTERNAL_MINI_BMC_PATH)/../../sensord
SENSORD_SITE_METHOD = local
SENSORD_LICENSE = MIT

# The rsync of the local source also copies the host's build/ directory: build into
# another one, so make never takes host objects for up-to-date target objects.
define SENSORD_BUILD_CMDS
	$(TARGET_MAKE_ENV) $(MAKE) -C $(@D) CC="$(TARGET_CC)" BUILD=br-build
endef

define SENSORD_INSTALL_TARGET_CMDS
	$(INSTALL) -D -m 0755 $(@D)/br-build/sensord $(TARGET_DIR)/usr/sbin/sensord
endef

define SENSORD_INSTALL_INIT_SYSV
	$(INSTALL) -D -m 0755 $(SENSORD_PKGDIR)/S90sensord $(TARGET_DIR)/etc/init.d/S90sensord
endef

$(eval $(generic-package))
