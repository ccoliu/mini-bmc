################################################################################
#
# mb-psu100
#
################################################################################

# The source is in this repository: platform/driver/, next to br2-external/.
MB_PSU100_VERSION = 1.0
MB_PSU100_SITE = $(BR2_EXTERNAL_MINI_BMC_PATH)/../driver
MB_PSU100_SITE_METHOD = local
MB_PSU100_LICENSE = GPL-2.0-or-later

$(eval $(kernel-module))
$(eval $(generic-package))
