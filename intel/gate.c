#include "gate.h"
#include "generated-profile.h"
#include <CommonCrypto/CommonDigest.h>
#include <dobby.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <string.h>

#if !defined(__x86_64__)
#error Intel-only compatibility gate
#endif

typedef bool (*gate_fn)(void *, uint32_t);
static gate_fn original;
static void *hook_site;
static uint32_t enabled_offset;
static _Atomic(uintptr_t) last_manager;
uintptr_t np_intel_gate_manager(void) { return atomic_load(&last_manager); }
void np_intel_gate_prime(void *self) {
    if (!self || !enabled_offset) return;
    *((unsigned char *)self + enabled_offset) = 1;
    atomic_store(&last_manager, (uintptr_t)self);
}

int np_intel_gate_validate(const struct mach_header_64 *mh, intptr_t slide,
                          const struct np_intel_gate_profile *profile, void **out) {
    if (!out) return -1;
    *out = NULL;
    if (!mh || !profile || mh->magic != MH_MAGIC_64 ||
        mh->cputype != CPU_TYPE_X86_64 ||
        profile->enabled_offset < 0x100 || profile->enabled_offset > 0x2000)
        return -1;
    const unsigned char *p = (const unsigned char *)(mh + 1);
    size_t left = mh->sizeofcmds;
    const struct uuid_command *uuid = NULL;
    const struct segment_command_64 *text = NULL;
    const struct section_64 *code = NULL;
    for (uint32_t i = 0; i < mh->ncmds; ++i) {
        if (left < sizeof(struct load_command)) return -1;
        const struct load_command *lc = (const void *)p;
        if (lc->cmdsize < sizeof(*lc) || lc->cmdsize > left) return -1;
        if (lc->cmd == LC_UUID) {
            if (lc->cmdsize != sizeof(struct uuid_command) || uuid) return -1;
            uuid = (const void *)lc;
        } else if (lc->cmd == LC_SEGMENT_64) {
            if (lc->cmdsize < sizeof(struct segment_command_64)) return -1;
            const struct segment_command_64 *seg = (const void *)lc;
            if (seg->nsects > (lc->cmdsize - sizeof(*seg)) / sizeof(struct section_64))
                return -1;
            if (!strncmp(seg->segname, "__TEXT", 16)) {
                if (text) return -1;
                text = seg;
                const struct section_64 *sec = (const void *)(seg + 1);
                for (uint32_t j = 0; j < seg->nsects; ++j)
                    if (!strncmp(sec[j].sectname, "__text", 16)) code = &sec[j];
            }
        }
        p += lc->cmdsize;
        left -= lc->cmdsize;
    }
    if (!uuid || !text || !code || memcmp(uuid->uuid, profile->uuid, 16))
        return -1;
    if (profile->entry_offset > UINT64_MAX - text->vmaddr) return -1;
    uint64_t va = text->vmaddr + profile->entry_offset;
    if (va < code->addr || code->size < 64 || va - code->addr > code->size - 64)
        return -1;
    uintptr_t site = (uintptr_t)va + (uintptr_t)slide;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256((const void *)site, 64, digest);
    if (memcmp(digest, profile->prefix_sha256, sizeof(digest))) return -1;
    *out = (void *)site;
    return 0;
}

/* Preserve the native per-app decision; only enable its global gate.
   The original still determines which app can use a compatibility tool. */
static bool enable_gate(void *self, uint32_t appid) {
    if (!original || !self) return false;
    *((unsigned char *)self + enabled_offset) = 1;
    bool result = original(self, appid);
    atomic_store(&last_manager, (uintptr_t)self);
    return result;
}

static int install_checked(const struct mach_header_64 *mh, intptr_t slide,
                           const struct np_intel_gate_profile *profile) {
    void *site;
    if (hook_site || np_intel_gate_validate(mh, slide, profile, &site)) return -1;
    enabled_offset = profile->enabled_offset;
    int rc = DobbyHook(site, (void *)enable_gate, (void **)&original);
    if (rc != 0 || !original) {
        /* Do not retry a partially modified target. */
        hook_site = site;
        return -2;
    }
    hook_site = site;
    return 0;
}

int np_intel_gate_install(const struct mach_header_64 *mh, intptr_t slide) {
    return install_checked(mh, slide, &generated_profile);
}

#ifdef NP_INTEL_GATE_FIXTURE
int np_intel_gate_install_fixture(const struct mach_header_64 *mh, intptr_t slide,
                                 const struct np_intel_gate_profile *profile) {
    return install_checked(mh, slide, profile);
}

int np_intel_gate_remove_fixture(void) {
    if (!hook_site || DobbyDestroy(hook_site) != 0) return -1;
    hook_site = NULL;
    original = NULL;
    return 0;
}
#endif
