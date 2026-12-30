/* GPL-3.0. Default only Windows-only apps that lack a native resolution.
 * Platform constants follow the upstream NotProton CCompatManager ABI. */
#pragma once
#include <stdint.h>
#include <stdbool.h>
#define NP_PLATFORM_WINDOWS 0x1u
#define NP_PLATFORM_MACOS 0x2u
static inline bool np_intel_should_default(uint32_t appid, uint32_t platforms,
                                          bool original_resolved, bool enabled,
                                          bool mapping_readable, bool other_mapping) {
    return appid && enabled && !original_resolved && mapping_readable && !other_mapping &&
           platforms != UINT32_MAX &&
           (platforms & NP_PLATFORM_WINDOWS) && !(platforms & NP_PLATFORM_MACOS);
}
