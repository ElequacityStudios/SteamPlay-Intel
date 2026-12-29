#include "gate.h"
#include <CommonCrypto/CommonDigest.h>
#include <mach-o/dyld.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

#define FLAG 0x810
static unsigned char manager[0x820];
__attribute__((noinline, used))
static bool target(void *self, uint32_t appid) {
    __asm__ volatile(".rept 24\n nop\n .endr" ::: "memory");
    return ((unsigned char *)self)[FLAG] == 1 && appid == 42;
}

int main(void) {
    const struct mach_header_64 *mh = (const void *)_dyld_get_image_header(0);
    intptr_t slide = _dyld_get_image_vmaddr_slide(0);
    struct np_intel_gate_profile profile = {.enabled_offset = FLAG};
    const unsigned char *p = (const unsigned char *)(mh + 1);
    int got_uuid = 0, got_text = 0;
    for (uint32_t i = 0; i < mh->ncmds; ++i) {
        const struct load_command *lc = (const void *)p;
        if (lc->cmd == LC_UUID) {
            memcpy(profile.uuid, ((const struct uuid_command *)lc)->uuid, 16);
            got_uuid = 1;
        } else if (lc->cmd == LC_SEGMENT_64) {
            const struct segment_command_64 *seg = (const void *)lc;
            if (!strncmp(seg->segname, "__TEXT", 16)) {
                profile.entry_offset = (uintptr_t)target - (uintptr_t)slide - seg->vmaddr;
                got_text = 1;
            }
        }
        p += lc->cmdsize;
    }
    if (!got_uuid || !got_text) return 1;
    CC_SHA256((const void *)target, 64, profile.prefix_sha256);
    void *site = NULL;
    struct np_intel_gate_profile bad = profile;
    bad.uuid[0] ^= 1;
    if (!np_intel_gate_validate(mh, slide, &bad, &site) || site) return 2;
    bad = profile;
    bad.prefix_sha256[0] ^= 1;
    if (!np_intel_gate_validate(mh, slide, &bad, &site) || site) return 3;
    if (np_intel_gate_validate(mh, slide, &profile, &site) || site != (void *)target)
        return 4;
    puts("INTEL_PROFILE_GUARDS_OK");
    bool (*volatile call)(void *, uint32_t) = target;
    if (call(manager, 42)) return 5;
    if (np_intel_gate_install_fixture(mh, slide, &profile)) return 6;
    if (!call(manager, 42) || manager[FLAG] != 1 || call(manager, 43)) return 7;
    if (np_intel_gate_remove_fixture()) return 8;
    manager[FLAG] = 0;
    if (call(manager, 42)) return 9;
    puts("INTEL_COMPAT_GATE_FIXTURE_OK");
    return 0;
}
