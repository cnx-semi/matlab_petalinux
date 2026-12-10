/*
 * CNX Semi change to rftool: a fixed target latency for multi-tile synchronization. See mts_target.h.
 */
#include "mts_target.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>
#include <unistd.h>

static const char *mts_path(const char *env, const char *def)
{
	const char *p = getenv(env);

	return (p != NULL && p[0] != '\0') ? p : def;
}

int mts_fixed_target(int is_adc, int requested)
{
	FILE *fp;
	char line[128], name[16], *p;
	int value, target = requested;

	if (requested >= 0)
		return requested;
	fp = fopen(mts_path("RFTOOL_MTS_TARGET_FILE", MTS_TARGET_FILE), "r");
	if (fp == NULL)
		return requested;
	while (fgets(line, sizeof(line), fp) != NULL) {
		/* skip the UTF-8 byte order mark that some Windows editors write at the start of the file */
		p = line;
		if (strncmp(p, "\xEF\xBB\xBF", 3) == 0)
			p += 3;
		/* "ADC 1234" or "DAC 1234"; lines starting with # and other text are ignored */
		if (sscanf(p, "%15s %d", name, &value) == 2 && value >= 0 &&
		    strcasecmp(name, is_adc ? "ADC" : "DAC") == 0)
			target = value;
	}
	fclose(fp);
	return target;
}

void mts_log(int is_adc, unsigned int tiles, int requested, int target, unsigned int status,
	     const int latency[4], const int offset[4], int marker_delay)
{
	FILE *fp;
	char boot[48] = "-", stamp[32] = "-";
	time_t now = time(NULL);
	struct tm *tm = localtime(&now);

	fp = fopen("/proc/sys/kernel/random/boot_id", "r");
	if (fp != NULL) {
		if (fgets(boot, sizeof(boot), fp) != NULL)
			boot[strcspn(boot, "\r\n")] = '\0';
		fclose(fp);
	}
	if (tm != NULL)
		strftime(stamp, sizeof(stamp), "%Y-%m-%d_%H:%M:%S", tm);
	fp = fopen(mts_path("RFTOOL_MTS_LOG_FILE", MTS_LOG_FILE), "a");
	if (fp == NULL)
		return;
	fprintf(fp,
		"%s boot %s %s tiles 0x%x request %d target %d status 0x%x latency %d %d %d %d "
		"offset %d %d %d %d marker %d\n",
		stamp, boot, is_adc ? "ADC" : "DAC", tiles, requested, target, status, latency[0],
		latency[1], latency[2], latency[3], offset[0], offset[1], offset[2], offset[3],
		marker_delay);
	/* the log is on the SD card's FAT partition and the board is power-cycled: write it out now */
	fflush(fp);
	fsync(fileno(fp));
	fclose(fp);
}
