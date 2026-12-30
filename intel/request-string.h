/* Decode the two documented libc++ 64-bit string layouts, without assuming
 * the ARM64 client's alternate string layout on Intel. The callback reads
 * bounded memory; only the exact registered name or explicit empty is allowed. */
#ifndef NP_INTEL_REQUEST_STRING_H
#define NP_INTEL_REQUEST_STRING_H
#include <stdint.h>
#include <stddef.h>
#include <string.h>
typedef int (*np_read_memory_fn)(uintptr_t, void *, size_t);
enum { NP_NAME_INVALID=0, NP_NAME_DEFAULT=1, NP_NAME_TOOL=2 };
enum { NP_LAYOUT_NONE=0, NP_LAYOUT_STANDARD=1, NP_LAYOUT_ALTERNATE=2, NP_LAYOUT_BOTH=3 };

static inline int np_match_name(const unsigned char *p, size_t n,
                                const char *tool) {
    if (!n) return p[0]==0 ? NP_NAME_DEFAULT : NP_NAME_INVALID;
    size_t expected=strlen(tool);
    return n==expected && p[n]==0 && !memcmp(p,tool,n)
        ? NP_NAME_TOOL : NP_NAME_INVALID;
}

static inline int np_match_long(np_read_memory_fn read_memory, uintptr_t ptr,
                                uint64_t n, const char *tool) {
    unsigned char bytes[128];
    if (n>=sizeof(bytes) || (n && n!=strlen(tool)) ||
        !ptr || !read_memory(ptr,bytes,(size_t)n+1)) return NP_NAME_INVALID;
    return np_match_name(bytes,(size_t)n,tool);
}

static inline int np_decode_request_name(np_read_memory_fn read_memory,
                                        uintptr_t tagged, const char *tool,
                                        int *layout) {
    unsigned char storage[24];
    uint64_t size=0, pointer=0;
    *layout=NP_LAYOUT_NONE;
    /* ArenaStringPtr uses low pointer bits for ownership; libc++ string
       objects are at least 8-byte aligned on this architecture. */
    uintptr_t ptr=tagged & ~(uintptr_t)7;
    if (!ptr || !read_memory(ptr,storage,sizeof(storage))) return NP_NAME_INVALID;

    int standard=NP_NAME_INVALID, alternate=NP_NAME_INVALID;
    if (storage[0]&1) {
        memcpy(&size,storage+8,8);
        memcpy(&pointer,storage+16,8);
        standard=np_match_long(read_memory,(uintptr_t)pointer,size,tool);
    } else {
        size_t n=storage[0]>>1;
        if (n<=22) standard=np_match_name(storage+1,n,tool);
    }
    if (storage[23]&0x80) {
        memcpy(&pointer,storage,8);
        memcpy(&size,storage+8,8);
        alternate=np_match_long(read_memory,(uintptr_t)pointer,size,tool);
    } else {
        size_t n=storage[23];
        if (n<=22) alternate=np_match_name(storage,n,tool);
    }
    if (standard && alternate) {
        if (standard!=alternate) return NP_NAME_INVALID;
        *layout=NP_LAYOUT_BOTH;
        return standard;
    }
    if (standard) { *layout=NP_LAYOUT_STANDARD; return standard; }
    if (alternate) { *layout=NP_LAYOUT_ALTERNATE; return alternate; }
    return NP_NAME_INVALID;
}
#endif
