import { Config } from "@remotion/cli/config";

Config.setVideoImageFormat("jpeg");
Config.setOverwriteOutput(true);
Config.setConcurrency(4);
// Chromium render settings
Config.setChromiumOpenGlRenderer("angle");
Config.setPixelFormat("yuv420p");
// h.265 HEVC — matches the current pipeline (hevc_nvenc on the RTX 3070).
// hardware-acceleration=required forces NVENC (hevc_nvenc); set to
// "if-possible" to fall back to software HEVC when the GPU is busy.
// NOTE: CRF is NOT supported with hardware acceleration — NVENC uses a
// target bitrate instead (~10 Mbps for 1080p HEVC, similar to the old CQ28).
Config.setCodec("h265");
Config.setHardwareAcceleration("required");
Config.setVideoBitrate("10M");
