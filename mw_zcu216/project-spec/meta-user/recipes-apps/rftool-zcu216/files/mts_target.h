/*
 * CNX Semi change to rftool: a fixed target latency for multi-tile synchronization (MTS).
 *
 * MATLAB (soc.RFDataConverter, enableMTS) sends "MultiConverter_Sync <Type> -1 <Tiles>". With a target
 * latency of -1 the RFdc driver aligns the tiles to the largest latency it measures at this start-up, so
 * the latency from the DAC to the ADC (the radar's PL latency) changes with every power cycle.
 *
 * mts_fixed_target: if the request is -1 and the target file has a line "ADC <latency>" or
 *   "DAC <latency>" for this converter type, that fixed latency is used instead. A request >= 0 is used
 *   as it is, and without the file nothing changes.
 * mts_log: appends every synchronization (boot id, requested and used target, driver status, measured
 *   latency and offset of the 4 tiles) to the log file, so the targets can be chosen from several
 *   start-ups.
 *
 * Files (the FAT partition of the SD card, which is /mnt on the board, so they can be edited on a PC):
 *   target file  /mnt/mts_target.txt, or the path in the environment variable RFTOOL_MTS_TARGET_FILE
 *   log file     /mnt/mts_log.txt,    or the path in RFTOOL_MTS_LOG_FILE
 */
#ifndef MTS_TARGET_H
#define MTS_TARGET_H

#define MTS_TARGET_FILE "/mnt/mts_target.txt"
#define MTS_LOG_FILE "/mnt/mts_log.txt"

int mts_fixed_target(int is_adc, int requested);
void mts_log(int is_adc, unsigned int tiles, int requested, int target, unsigned int status,
	     const int latency[4], const int offset[4], int marker_delay);

#endif /* MTS_TARGET_H */
