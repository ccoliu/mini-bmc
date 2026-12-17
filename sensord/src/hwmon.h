/* Reads sensor values and alarm files from sysfs hwmon into the sensor table. */
#ifndef SENSORD_HWMON_H
#define SENSORD_HWMON_H

#include "sensors.h"

/*
 * Updates every sensor in set from the hwmon devices under root:
 * /sys/class/hwmon on the target, a temporary directory in tests.
 * A sensor whose files are missing or unreadable gets the value NaN
 * (status unavailable); that is not an error.
 * Returns 0, or -1 if root cannot be opened.
 */
int hwmon_update(struct sensor_set *set, const char *root);

#endif
