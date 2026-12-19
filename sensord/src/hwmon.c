#include "hwmon.h"
#include <stdio.h>
#include <dirent.h>
#include <string.h>
#include <limits.h>
#include <math.h>

struct hwmon_source {
    const char *sensor;     /* name in the sensor table, e.g. "cpu_temp" */
    const char *chip;       /* contents of hwmonN/name, e.g. "lm75" */
    const char *input;      /* file with the reading, e.g. "temp1_input" */
    double scale;           /* hwmon unit -> sensord unit */
    const char *crit_alarm; /* NULL if the chip has none */
    const char *warn_alarm; /* NULL if the chip has none */
};

static const struct hwmon_source sources[] = {
    {"cpu_temp", "lm75", "temp1_input", 1e-3, NULL, NULL},
    {"psu_watts", "mb_psu100", "power1_input", 1e-6, NULL, NULL},
    {"psu_vin", "mb_psu100", "in1_input", 1e-3, "in1_lcrit_alarm", "in1_min_alarm",},
    {"psu_iout", "mb_psu100", "curr1_input", 1e-3, "curr1_crit_alarm", "curr1_max_alarm",},
    {"psu_temp", "mb_psu100", "temp1_input", 1e-3, "temp1_crit_alarm", "temp1_max_alarm",},
    {"psu_hotspot", "mb_psu100", "temp2_input", 1e-3, NULL, NULL,},
};

static int read_long(const char *path, long *out)
{
    FILE *fp = fopen(path, "r");
    if (fp == NULL) {
        return -1;
    }

    int ret = fscanf(fp, "%ld", out);
    fclose(fp);
    return ret == 1 ? 0 : -1;
}

static int find_chip(const char *root, const char *chip, char *dir, size_t len)
{
    DIR *d = opendir(root);
    if (!d) {
        return -1;
    }

    const struct dirent *entry;
    while((entry = readdir(d)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        char path[PATH_MAX];
        snprintf(path, sizeof path, "%s/%s/name", root, entry->d_name);

        FILE *fp = fopen(path, "r");
        if (!fp) continue;

        char buf[256];
        if (fgets(buf, sizeof(buf), fp) != NULL) {
            buf[strcspn(buf, "\n")] = '\0';
            if (strcmp(buf, chip) == 0) {
                snprintf(dir, len, "%s/%s", root, entry->d_name);
                fclose(fp);
                closedir(d);
                return 0;
            }
        }

        fclose(fp);
    }

    closedir(d);
    return -1;
}

static int alarm_set(const char *dir, const char *file)
{
    if (file == NULL)
        return 0;

    long status;
    char path[PATH_MAX];

    if (snprintf(path, sizeof(path), "%s/%s", dir, file) >= (int)sizeof(path))
        return 0;

    if (read_long(path, &status))
        return 0;

    return status != 0;
}

int hwmon_update(struct sensor_set *set, const char *root)
{
    DIR *d = opendir(root);
    if (!d) {
        return -1;
    }
    closedir(d);

    set->hwmon = 1;

    for (int i = 0; i < SENSOR_COUNT; i++) {
        set->s[i].from_hwmon = 1;
        set->s[i].value = NAN;
        set->s[i].hw_status = STATUS_OK;
    }

    for (size_t i = 0; i < (sizeof sources / sizeof sources[0]); i++) {
        const struct hwmon_source *src = &sources[i];

        struct sensor *s = sensors_find(set, src->sensor);
        if (s == NULL)
            continue;

        char dir[PATH_MAX];
        if (find_chip(root, src->chip, dir, sizeof(dir)) < 0)
            continue;

        char path[PATH_MAX];
        if (snprintf(path, sizeof(path), "%s/%s", dir, src->input) >= (int)sizeof(path))
            continue;

        long raw;
        if (read_long(path, &raw) < 0)
            continue;

        s->value = (double)raw * src->scale;

        if (alarm_set(dir, src->crit_alarm))
            s->hw_status = STATUS_CRITICAL;
        else if (alarm_set(dir, src->warn_alarm))
            s->hw_status = STATUS_WARNING;
    }

    return 0;
}
