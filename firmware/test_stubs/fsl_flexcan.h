#pragma once
#include "fsl_common.h"
typedef struct { uint16_t preDivider, propSeg, phaseSeg1, phaseSeg2, rJumpwidth, fpreDivider, fpropSeg, fphaseSeg1, fphaseSeg2, frJumpwidth; } flexcan_timing_config_t;
typedef struct { uint32_t bitRate, bitRateFD; bool disableSelfReception, enableLoopBack; flexcan_timing_config_t timingConfig; } flexcan_config_t;
typedef enum { kFLEXCAN_FrameFormatStandard = 0, kFLEXCAN_FrameFormatExtend = 1 } flexcan_frame_format_t;
typedef enum { kFLEXCAN_FrameTypeData = 0, kFLEXCAN_FrameTypeRemote = 1 } flexcan_frame_type_t;
typedef enum { kFLEXCAN_8BperMB, kFLEXCAN_16BperMB, kFLEXCAN_32BperMB, kFLEXCAN_64BperMB } flexcan_mb_size_t;
typedef struct { uint32_t timestamp : 16, length : 4, type : 1, format : 1, srr : 1, : 1, code : 4, : 1, esi : 1, brs : 1, edl : 1;
                 uint32_t id : 29, : 3; uint32_t dataWord[16]; } flexcan_fd_frame_t;
typedef struct { uint32_t id; flexcan_frame_format_t format; flexcan_frame_type_t type; } flexcan_rx_mb_config_t;
#define FLEXCAN_ID_STD(id) (((uint32_t)(id)) << CAN_ID_STD_SHIFT)
#define FLEXCAN_RX_MB_STD_MASK(id, rtr, ide) ((uint32_t)(id) << 18)
void FLEXCAN_GetDefaultConfig(flexcan_config_t *);
bool FLEXCAN_FDCalculateImprovedTimingValues(CAN_Type *, uint32_t, uint32_t, uint32_t, flexcan_timing_config_t *);
void FLEXCAN_FDInit(CAN_Type *, const flexcan_config_t *, uint32_t, flexcan_mb_size_t, bool);
void FLEXCAN_SetRxMbGlobalMask(CAN_Type *, uint32_t);
void FLEXCAN_SetFDRxMbConfig(CAN_Type *, uint8_t, const flexcan_rx_mb_config_t *, bool);
void FLEXCAN_SetFDTxMbConfig(CAN_Type *, uint8_t, bool);
status_t FLEXCAN_WriteFDTxMb(CAN_Type *, uint8_t, const flexcan_fd_frame_t *);
status_t FLEXCAN_ReadFDRxMb(CAN_Type *, uint8_t, flexcan_fd_frame_t *);
uint64_t FLEXCAN_GetMbStatusFlags(CAN_Type *, uint64_t); void FLEXCAN_ClearMbStatusFlags(CAN_Type *, uint64_t);
void FLEXCAN_GetBusErrCount(CAN_Type *, uint8_t *, uint8_t *);
