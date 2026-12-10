/*
 * Unit test of rftool's mts_target.c (CNX Semi change). Built natively and for aarch64 by
 * ../build_rftool.sh (the aarch64 build runs under qemu-user with the C library of the board image).
 *
 *   test_mts_target <scratch dir> <mts_target.txt template>
 *
 * Exit code = number of failed checks.
 */
#include "mts_target.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int fails, checks;

static void check(const char *what, int got, int want)
{
	checks++;
	if (got != want) {
		fails++;
		printf("FAIL %s: got %d, want %d\n", what, got, want);
	} else {
		printf("ok   %s (%d)\n", what, got);
	}
}

static void put(const char *path, const char *text)
{
	FILE *fp = fopen(path, "wb");

	if (fp == NULL) {
		perror(path);
		exit(100);
	}
	fputs(text, fp);
	fclose(fp);
}

static void both(const char *what, int adc, int dac)
{
	char s[160];

	snprintf(s, sizeof(s), "%s: ADC", what);
	check(s, mts_fixed_target(1, -1), adc);
	snprintf(s, sizeof(s), "%s: DAC", what);
	check(s, mts_fixed_target(0, -1), dac);
}

int main(int argc, char **argv)
{
	char tf[256], lf[256], line[512];
	const int lat[4] = { 1, 2, 3, 4 }, off[4] = { 5, 6, 7, 8 };
	FILE *fp;
	int n = 0, first_ok = 0;

	if (argc < 3) {
		printf("usage: %s <scratch dir> <mts_target.txt template>\n", argv[0]);
		return 100;
	}
	snprintf(tf, sizeof(tf), "%s/t_target.txt", argv[1]);
	snprintf(lf, sizeof(lf), "%s/t_log.txt", argv[1]);
	setenv("RFTOOL_MTS_TARGET_FILE", tf, 1);
	setenv("RFTOOL_MTS_LOG_FILE", lf, 1);
	remove(tf);
	remove(lf);

	both("no target file", -1, -1);
	setenv("RFTOOL_MTS_TARGET_FILE", argv[2], 1);
	both("template shipped on the SD card (no active line)", -1, -1);
	setenv("RFTOOL_MTS_TARGET_FILE", tf, 1);

	put(tf, "ADC 1234\nDAC 567\n");
	both("ADC 1234 / DAC 567", 1234, 567);
	check("request >= 0 kept", mts_fixed_target(1, 99), 99);
	check("request 0 kept", mts_fixed_target(0, 0), 0);

	put(tf, "\xEF\xBB\xBF" "ADC 1234\r\nDAC 567\r\n");
	both("UTF-8 BOM and CRLF (Windows editor)", 1234, 567);

	put(tf, "adc 10\n   DAC    20   \n");
	both("lower case and spaces", 10, 20);

	put(tf, "ADC -5\nDAC x\n");
	both("negative and non-numeric ignored", -1, -1);

	put(tf, "ADC 10\nADC 11\n");
	check("last line wins", mts_fixed_target(1, -1), 11);

	put(tf, "ADCX 10\n#ADC 12\n# DAC 13\nADC=14\n");
	both("other words, comments, ADC=14 ignored", -1, -1);

	put(tf, "");
	both("empty file", -1, -1);

	mts_log(1, 0xf, -1, 1234, 0, lat, off, 9);
	mts_log(0, 0x3, -1, 567, 0x10, lat, off, 9);
	fp = fopen(lf, "r");
	if (fp != NULL) {
		while (fgets(line, sizeof(line), fp) != NULL) {
			if (n == 0)
				first_ok = strstr(line, " ADC tiles 0xf request -1 target 1234 status 0x0 "
							"latency 1 2 3 4 offset 5 6 7 8 marker 9\n") != NULL &&
					   strstr(line, " boot ") != NULL;
			n++;
		}
		fclose(fp);
	}
	check("log: 2 lines", n, 2);
	check("log: first line fields", first_ok, 1);

	printf("%d of %d checks passed\n", checks - fails, checks);
	return fails;
}
