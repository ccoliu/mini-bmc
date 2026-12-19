/* hwmon backend against a fake sysfs tree in a temporary directory. */
#include <dirent.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "hwmon.h"
#include "sensors.h"
#include "unity.h"

static struct sensor_set set;
static char root[] = "/tmp/sensord-hwmon-XXXXXX";

/* Writes content to root/rel, creating the hwmonN directory if needed. */
static void put(const char *rel, const char *content)
{
    char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/%s", root, rel);

    char *slash = strrchr(path, '/');
    *slash = '\0';
    mkdir(path, 0755); /* EEXIST is fine */
    *slash = '/';

    FILE *f = fopen(path, "w");
    TEST_ASSERT_NOT_NULL_MESSAGE(f, path);
    fputs(content, f);
    fclose(f);
}

/* Deletes dir and everything below it. */
static void remove_tree(const char *dir)
{
    DIR *d = opendir(dir);
    if (d == NULL)
        return;

    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0)
            continue;

        char path[PATH_MAX];
        struct stat st;
        snprintf(path, sizeof path, "%s/%s", dir, e->d_name);
        if (lstat(path, &st) == 0 && S_ISDIR(st.st_mode))
            remove_tree(path);
        else
            unlink(path);
    }
    closedir(d);
    rmdir(dir);
}

void setUp(void)
{
    strcpy(root, "/tmp/sensord-hwmon-XXXXXX");
    TEST_ASSERT_NOT_NULL(mkdtemp(root));
    sensors_init(&set, 42);
}

void tearDown(void)
{
    remove_tree(root);
}

static void test_reads_and_scales_values(void)
{
    put("hwmon0/name", "lm75\n");
    put("hwmon0/temp1_input", "46000\n");
    put("hwmon1/name", "mb_psu100\n");
    put("hwmon1/power1_input", "20000000\n");
    put("hwmon1/in1_input", "12000\n");
    put("hwmon1/curr1_input", "21000\n");
    put("hwmon1/temp1_input", "45000\n");
    put("hwmon1/temp2_input", "50000\n");

    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));
    TEST_ASSERT_TRUE(set.hwmon);

    struct sensor *cpu = sensors_find(&set, "cpu_temp");
    TEST_ASSERT_EQUAL_DOUBLE(46.0, cpu->value);
    TEST_ASSERT_EQUAL(STATUS_OK, sensor_status(cpu));

    struct sensor *psu = sensors_find(&set, "psu_watts");
    TEST_ASSERT_EQUAL_DOUBLE(20.0, psu->value);
    TEST_ASSERT_EQUAL(STATUS_OK, sensor_status(psu));

    struct sensor *vin = sensors_find(&set, "psu_vin");
    TEST_ASSERT_EQUAL_DOUBLE(12.0, vin->value);
    TEST_ASSERT_EQUAL(STATUS_OK, sensor_status(vin));

    struct sensor *iout = sensors_find(&set, "psu_iout");
    TEST_ASSERT_EQUAL_DOUBLE(21.0, iout->value);
    TEST_ASSERT_EQUAL(STATUS_OK, sensor_status(iout));

    struct sensor *temp1 = sensors_find(&set, "psu_temp");
    TEST_ASSERT_EQUAL_DOUBLE(45.0, temp1->value);
    TEST_ASSERT_EQUAL(STATUS_OK, sensor_status(temp1));

    struct sensor *temp2 = sensors_find(&set, "psu_hotspot");
    TEST_ASSERT_EQUAL_DOUBLE(50.0, temp2->value);
    TEST_ASSERT_EQUAL(STATUS_OK, sensor_status(temp2));
}

static void test_chips_are_found_by_name_not_index(void)
{
    put("hwmon0/name", "mb_psu100\n");
    put("hwmon0/power1_input", "20000000\n");
    put("hwmon3/name", "lm75\n");
    put("hwmon3/temp1_input", "45000\n");

    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));

    TEST_ASSERT_EQUAL_DOUBLE(45.0, sensors_find(&set, "cpu_temp")->value);
    TEST_ASSERT_EQUAL_DOUBLE(20.0, sensors_find(&set, "psu_watts")->value);
}

static void test_sensors_without_hardware_are_unavailable(void)
{
    put("hwmon0/name", "lm75\n");
    put("hwmon0/temp1_input", "45000\n");
    put("hwmon1/name", "mb_psu100\n");
    put("hwmon1/power1_input", "20000000\n");

    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));

    TEST_ASSERT_EQUAL(STATUS_UNAVAILABLE, sensor_status(sensors_find(&set, "gpu_temp")));
    TEST_ASSERT_DOUBLE_IS_NAN(sensors_find(&set, "gpu_temp")->value);

    TEST_ASSERT_EQUAL(STATUS_UNAVAILABLE, sensor_status(sensors_find(&set, "inlet_temp")));
    TEST_ASSERT_DOUBLE_IS_NAN(sensors_find(&set, "inlet_temp")->value);

    TEST_ASSERT_EQUAL(STATUS_UNAVAILABLE, sensor_status(sensors_find(&set, "fan1_rpm")));
    TEST_ASSERT_DOUBLE_IS_NAN(sensors_find(&set, "fan1_rpm")->value);

    TEST_ASSERT_EQUAL(STATUS_UNAVAILABLE, sensor_status(sensors_find(&set, "fan2_rpm")));
    TEST_ASSERT_DOUBLE_IS_NAN(sensors_find(&set, "fan2_rpm")->value);
}

static void test_missing_chip_or_bad_value_is_unavailable(void)
{
    put("hwmon0/name", "lm75\n");
    put("hwmon0/temp1_input", "abc\n");

    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));

    TEST_ASSERT_EQUAL(STATUS_UNAVAILABLE, sensor_status(sensors_find(&set, "cpu_temp")));
    TEST_ASSERT_DOUBLE_IS_NAN(sensors_find(&set, "cpu_temp")->value);

    TEST_ASSERT_EQUAL(STATUS_UNAVAILABLE, sensor_status(sensors_find(&set, "psu_watts")));
    TEST_ASSERT_DOUBLE_IS_NAN(sensors_find(&set, "psu_watts")->value);
}

static void test_missing_root_is_an_error(void)
{
    TEST_ASSERT_EQUAL(-1, hwmon_update(&set, "/nonexistent"));
}

static void test_constant_values_are_never_stuck(void)
{
    put("hwmon0/name", "lm75\n");
    put("hwmon0/temp1_input", "45000\n");

    for (int i = 0; i < STUCK_TICKS + 5; i++) {
        TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));
    }

    TEST_ASSERT_FALSE(sensor_stuck(sensors_find(&set, "cpu_temp")));
}

static void test_alarms_set_the_status(void)
{
    put("hwmon0/name", "mb_psu100\n");
    put("hwmon0/in1_input", "12000\n");
    put("hwmon0/curr1_input", "20000\n");
    put("hwmon0/temp1_input", "45000\n");

    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));

    put("hwmon0/in1_lcrit_alarm", "0\n");
    put("hwmon0/in1_min_alarm", "1\n");
    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));
    TEST_ASSERT_EQUAL(STATUS_WARNING, sensor_status(sensors_find(&set, "psu_vin")));

    put("hwmon0/curr1_crit_alarm", "1\n");
    put("hwmon0/curr1_max_alarm", "0\n");
    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));
    TEST_ASSERT_EQUAL(STATUS_CRITICAL, sensor_status(sensors_find(&set, "psu_iout")));

    put("hwmon0/temp1_crit_alarm", "1\n");
    put("hwmon0/temp1_max_alarm", "1\n");
    TEST_ASSERT_EQUAL(0, hwmon_update(&set, root));
    TEST_ASSERT_EQUAL(STATUS_CRITICAL, sensor_status(sensors_find(&set, "psu_temp")));
}

int main(void)
{
    UNITY_BEGIN();
    RUN_TEST(test_reads_and_scales_values);
    RUN_TEST(test_chips_are_found_by_name_not_index);
    RUN_TEST(test_sensors_without_hardware_are_unavailable);
    RUN_TEST(test_missing_chip_or_bad_value_is_unavailable);
    RUN_TEST(test_missing_root_is_an_error);
    RUN_TEST(test_constant_values_are_never_stuck);
    RUN_TEST(test_alarms_set_the_status);
    return UNITY_END();
}
