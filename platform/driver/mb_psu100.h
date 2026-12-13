/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * MB-PSU100 hotspot conversion, shared by the driver and its KUnit test
 *
 * Copyright (c) 2026 ccoliu
 */
#ifndef MB_PSU100_H
#define MB_PSU100_H

#include <linux/types.h>

static inline u16 mb_psu100_hotspot_to_linear11(u16 raw)
{
	int n = -7;
	int y = raw;

	while (y > 1023) {
		n += 1;
		y >>= 1;
	}

	return (u16)((n & 0x1F) << 11 | y);
}

#endif
