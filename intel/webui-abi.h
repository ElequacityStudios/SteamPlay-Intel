/* RegisterHandler's x86_64 ABI: only AL is the Boolean result.
 * Audited build 1797911173, entry 0x934a6: setge bl; mov eax,ebx; ret.
 * The upper bytes of EBX are not cleared on the successful path. */
#ifndef NP_INTEL_WEBUI_ABI_H
#define NP_INTEL_WEBUI_ABI_H
#include <stdbool.h>
#include <stdint.h>
typedef bool (*np_register_fn)(uintptr_t registry, void *record);
typedef int32_t (*np_route_lookup_fn)(uintptr_t map, const char **name);
#endif
