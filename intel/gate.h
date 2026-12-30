#ifndef STEAMPLAY_INTEL_GATE_H
#define STEAMPLAY_INTEL_GATE_H
#include <mach-o/loader.h>
#include <stdint.h>
#include <stddef.h>

struct np_intel_gate_profile {
    uint8_t uuid[16];
    uint64_t entry_offset;
    uint32_t enabled_offset;
    uint8_t prefix_sha256[32];
};

/* Explicit entry points only; no automatic injection or constructor.
   Install once, before concurrent calls. Never unload an installed hook. */
int np_intel_gate_validate(const struct mach_header_64 *, intptr_t,
                          const struct np_intel_gate_profile *, void **);
int np_intel_gate_install(const struct mach_header_64 *, intptr_t);
uintptr_t np_intel_gate_manager(void);
/* Only call for a manager from an audited native entry point. */
void np_intel_gate_prime(void *self);
#ifdef NP_INTEL_GATE_FIXTURE
int np_intel_gate_install_fixture(const struct mach_header_64 *, intptr_t,
                                 const struct np_intel_gate_profile *);
int np_intel_gate_remove_fixture(void);
#endif
#endif
