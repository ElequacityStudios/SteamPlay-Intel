// Exercise the exact upstream hook engine against our own process only.
// No Steam libraries are loaded and no installed executable is modified.
#include <dobby.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>

typedef int (*probe_fn)(int);
static probe_fn original;
static volatile unsigned observed;

__attribute__((noinline, used))
static int target(int x) {
    __asm__ volatile(".rept 24\n nop\n .endr" ::: "memory");
    return x + 7;
}

__attribute__((noinline, used))
static int instrument_target(int x) {
    __asm__ volatile(".rept 24\n nop\n .endr" ::: "memory");
    return x * 2;
}

static int replacement(int x) {
    if (!original) return -100;
    return original(x) + 100;
}

static void observe(void *address, DobbyRegisterContext *ctx) {
    (void)address;
    if (ctx->general.regs.rdi == 11) observed++;
}

int main(int argc, char **argv) {
#if !defined(__x86_64__)
#error Intel fixture requires x86_64
#endif
    if (argc != 2) return 2;
    if (!strcmp(argv[1], "inline")) {
        probe_fn volatile call = target;
        if (call(11) != 18) return 3;
        if (DobbyHook((void *)target, (void *)replacement, (void **)&original) != 0
            || !original) return 4;
        if (call(11) != 118 || original(11) != 18) return 5;
        if (DobbyDestroy((void *)target) != 0 || call(11) != 18) return 6;
        puts("INTEL_INLINE_HOOK_OK");
    } else if (!strcmp(argv[1], "instrument")) {
        probe_fn volatile call = instrument_target;
        if (call(11) != 22) return 7;
        if (DobbyInstrument((void *)instrument_target, observe) != 0) return 8;
        if (call(11) != 22 || observed != 1) return 9;
        if (DobbyDestroy((void *)instrument_target) != 0 || call(11) != 22
            || observed != 1) return 10;
        puts("INTEL_REGISTER_CONTEXT_OK");
    } else return 2;
    return 0;
}
