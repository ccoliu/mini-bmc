// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * MB-PSU100 hotspot conversion, shared by the driver and its KUnit test
 *
 * Copyright (c) 2026 ccoliu
 */
#include <kunit/test.h>
#include <linux/module.h>
#include "mb_psu100.h"

static void test_known_values(struct kunit *test)
{
	KUNIT_EXPECT_EQ(test, mb_psu100_hotspot_to_linear11(0x0000), 0xc800);
	KUNIT_EXPECT_EQ(test, mb_psu100_hotspot_to_linear11(0x03ff), 0xcbff);
	KUNIT_EXPECT_EQ(test, mb_psu100_hotspot_to_linear11(0x0400), 0xd200);
	KUNIT_EXPECT_EQ(test, mb_psu100_hotspot_to_linear11(0x1b80), 0xe370);
	KUNIT_EXPECT_EQ(test, mb_psu100_hotspot_to_linear11(0x8000), 0xfa00);
	KUNIT_EXPECT_EQ(test, mb_psu100_hotspot_to_linear11(0xffff), 0xfbff);
}

static void test_never_negative(struct kunit *test)
{
	for (int i = 0; i < 65536; i++)
		KUNIT_ASSERT_EQ_MSG(test, mb_psu100_hotspot_to_linear11(i) & 0x400, 0,
				    "raw 0x%04x decodes as negative", i);
}

static struct kunit_case mb_psu100_test_cases[] = {
	KUNIT_CASE(test_known_values),
	KUNIT_CASE(test_never_negative),
	{}
};

static struct kunit_suite mb_psu100_kunit_suite = {
	.name = "mb_psu100",
	.test_cases = mb_psu100_test_cases,
};

kunit_test_suites(&mb_psu100_kunit_suite);

MODULE_DESCRIPTION("KUnit tests for the MB-PSU100 hotspot conversion");
MODULE_LICENSE("GPL");
