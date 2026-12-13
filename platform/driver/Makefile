# SPDX-License-Identifier: GPL-2.0-or-later
# Buildroot builds this module through package/mb-psu100 (Kbuild above). This Makefile is for
# quick builds and checks against the kernel Buildroot already built, without a full image:
#   make -C platform/driver            build mb_psu100.ko
#   make -C platform/driver sparse     the same with sparse (C=2: check every file)
#   make -C platform/driver checkpatch checkpatch.pl --strict
CACHE ?= $(HOME)/.cache/mini-bmc-platform
KDIR ?= $(CACHE)/buildroot-output/build/linux-6.16.7
KMAKE = $(MAKE) -C $(KDIR) M=$(CURDIR) ARCH=arm \
	CROSS_COMPILE=$(CACHE)/buildroot-output/host/bin/arm-linux-

all:
	$(KMAKE) modules

sparse:
	$(KMAKE) C=2 modules

checkpatch:
	$(KDIR)/scripts/checkpatch.pl --strict --no-tree -f $(filter-out %.mod.c,$(wildcard *.c *.h))

clean:
	$(KMAKE) clean

.PHONY: all sparse checkpatch clean
