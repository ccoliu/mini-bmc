// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * PMBus driver for the MB-PSU100 power supply (fictional part)
 *
 * Copyright (c) 2026 ccoliu
 */

#include <linux/debugfs.h>
#include <linux/err.h>
#include <linux/i2c.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/of.h>
#include "pmbus.h"

#define MB_PSU100_MFR_READ_HOTSPOT 0xD0
#define MB_PSU100_MFR_FAULT_LOG 0xD1

static u16 mb_psu100_hotspot_to_linear11(u16 raw)
{
	int n = -7;
	int y = raw;

	while (y > 1023) {
		n += 1;
		y >>= 1;
	}

	return (u16)((n & 0x1F) << 11 | y);
}

static int mb_psu100_read_word_data(struct i2c_client *client, int page, int phase, int reg)
{
	int ret;

	switch (reg) {
	case PMBUS_READ_TEMPERATURE_2:
		ret = pmbus_read_word_data(client, page, phase, MB_PSU100_MFR_READ_HOTSPOT);
		if (ret < 0)
			return ret;
		return mb_psu100_hotspot_to_linear11(ret);
	default:
		return -ENODATA;
	}
}

static int mb_psu100_fault_log_get(void *data, u64 *val)
{
	struct i2c_client *client = data;

	int ret;

	ret = i2c_smbus_read_byte_data(client, MB_PSU100_MFR_FAULT_LOG);

	if (ret < 0)
		return ret;

	*val = ret;
	return 0;
}

DEFINE_DEBUGFS_ATTRIBUTE(mb_psu100_fault_log_fops, mb_psu100_fault_log_get, NULL, "%llu\n");

static struct pmbus_driver_info mb_psu100_info = {
	.pages = 1,
	.format[PSC_VOLTAGE_IN] = linear,
	.format[PSC_VOLTAGE_OUT] = linear,
	.format[PSC_CURRENT_OUT] = linear,
	.format[PSC_POWER] = linear,
	.format[PSC_TEMPERATURE] = linear,
	.func[0] = PMBUS_HAVE_VIN | PMBUS_HAVE_STATUS_INPUT
	| PMBUS_HAVE_TEMP | PMBUS_HAVE_STATUS_TEMP
	| PMBUS_HAVE_VOUT | PMBUS_HAVE_IOUT
	| PMBUS_HAVE_STATUS_IOUT
	| PMBUS_HAVE_POUT | PMBUS_HAVE_TEMP2,
	.read_word_data = mb_psu100_read_word_data,
};

static int mb_psu100_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	u8 buf[I2C_SMBUS_BLOCK_MAX + 1];
	struct dentry *dir;
	int ret;

	if (!i2c_check_functionality(client->adapter,
				     I2C_FUNC_SMBUS_READ_BYTE_DATA |
				     I2C_FUNC_SMBUS_READ_WORD_DATA |
				     I2C_FUNC_SMBUS_READ_BLOCK_DATA))
		return -ENODEV;
	ret = i2c_smbus_read_block_data(client, PMBUS_MFR_ID, buf);

	if (ret < 0) {
		dev_err(dev, "Failed to read PMBUS_MFR_ID\n");
		return ret;
	}

	if (ret != 4 || strncmp(buf, "MBMC", 4)) {
		buf[ret] = '\0';
		dev_err(dev, "Manufacturer %s not supported\n", buf);
		return -ENODEV;
	}

	ret = i2c_smbus_read_block_data(client, PMBUS_MFR_MODEL, buf);

	if (ret < 0) {
		dev_err(dev, "Failed to read PMBUS_MFR_MODEL\n");
		return ret;
	}

	if (ret != 9 || strncmp(buf, "MB-PSU100", 9)) {
		buf[ret] = '\0';
		dev_err(dev, "Model %s not supported\n", buf);
		return -ENODEV;
	}

	ret = pmbus_do_probe(client, &mb_psu100_info);
	if (ret < 0)
		return ret;

	dir = pmbus_get_debugfs_dir(client);

	if (!dir)
		return 0;

	debugfs_create_file_unsafe("fault_log", 0444, dir, client, &mb_psu100_fault_log_fops);
	return 0;
}

static const struct i2c_device_id mb_psu100_id[] = {
	{ "mb_psu100" },
	{}
};
MODULE_DEVICE_TABLE(i2c, mb_psu100_id);

static const struct of_device_id mb_psu100_of_match[] = {
	{ .compatible = "mbmc,mb-psu100" },
	{}
};
MODULE_DEVICE_TABLE(of, mb_psu100_of_match);

static struct i2c_driver mb_psu100_driver = {
	.driver = {
		.name = "mb-psu100",
		.of_match_table = of_match_ptr(mb_psu100_of_match),
	},
	.probe = mb_psu100_probe,
	.id_table = mb_psu100_id,
};

module_i2c_driver(mb_psu100_driver);

MODULE_AUTHOR("ccoliu <frgnd5433@gmail.com>");
MODULE_DESCRIPTION("PMBus driver for the MB-PSU100 power supply");
MODULE_LICENSE("GPL");
MODULE_IMPORT_NS("PMBUS");
