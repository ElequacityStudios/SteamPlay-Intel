/* Experimental Intel backend: enable the existing native compatibility gate
 * through one verified dynamic-linker comparison call. Never write executable
 * pages, alter Steam's executable signature, or change macOS security policy.
 */
#include <CommonCrypto/CommonDigest.h>
#include <CoreFoundation/CoreFoundation.h>
#include <Security/SecTask.h>
#include <mach-o/dyld.h>
#include <mach-o/loader.h>
#include <mach/machine.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <limits.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#include "preserve-profile.h"
#include "insert-filter.h"

static _Atomic(uintptr_t) target_return;
static atomic_int reported;
static atomic_int ui_active;
extern int np_session_ui_swap(int);
extern int csops(pid_t, unsigned int, void *, size_t);

static void log_line(const char *msg) {
    const char *path = getenv("STEAMPLAY_INTEL_PRESERVE_LOG");
    if (!path || path[0] != '/') return;
    int fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return;
    dprintf(fd, "%s pid=%d\n", msg, getpid());
    close(fd);
}

static int is_active_client(void) {
    const char *expected = getenv("STEAMPLAY_INTEL_PRESERVE_EXE");
    char executable[PATH_MAX], actual[PATH_MAX], canonical[PATH_MAX];
    uint32_t size = sizeof(executable);
    return expected && !strcmp(getprogname(), "steam_osx") &&
        !_NSGetExecutablePath(executable, &size) &&
        realpath(executable, actual) && realpath(expected, canonical) &&
        !strcmp(actual, canonical);
}

static void on_image(const struct mach_header *header, intptr_t slide) {
    Dl_info info;
    if (!header || !dladdr(header, &info) || !info.dli_fname) return;
    const char *base = strrchr(info.dli_fname, '/');
    if (!base || strcmp(base + 1, "steamclient.dylib")) return;
    const struct mach_header_64 *mh = (const void *)header;
    if (mh->magic != MH_MAGIC_64 || mh->cputype != CPU_TYPE_X86_64) return;
    const unsigned char *p = (const unsigned char *)(mh + 1);
    size_t left = mh->sizeofcmds;
    const struct uuid_command *uuid = NULL;
    const struct segment_command_64 *text = NULL;
    for (uint32_t i = 0; i < mh->ncmds; ++i) {
        if (left < sizeof(struct load_command)) return;
        const struct load_command *lc = (const void *)p;
        if (lc->cmdsize < sizeof(*lc) || lc->cmdsize > left) return;
        if (lc->cmd == LC_UUID && lc->cmdsize == sizeof(struct uuid_command)) {
            if (uuid) return;
            uuid = (const void *)lc;
        }
        if (lc->cmd == LC_SEGMENT_64 && lc->cmdsize >= sizeof(struct segment_command_64)) {
            const struct segment_command_64 *seg = (const void *)lc;
            if (!strncmp(seg->segname, "__TEXT", 16)) {
                if (text) return;
                text = seg;
            }
        }
        p += lc->cmdsize;
        left -= lc->cmdsize;
    }
    if (!uuid || !text || memcmp(uuid->uuid, np_expected_uuid, 16) ||
        NP_SITE_OFF > text->vmsize || NP_SITE_SIZE > text->vmsize - NP_SITE_OFF ||
        NP_RETURN_OFF >= text->vmsize) {
        log_line("INTEL_PRESERVE_PROFILE_REJECTED");
        return;
    }
    uintptr_t origin = (uintptr_t)text->vmaddr + (uintptr_t)slide;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256((const void *)(origin + NP_SITE_OFF), NP_SITE_SIZE, digest);
    if (memcmp(digest, np_expected_digest, sizeof(digest))) {
        log_line("INTEL_PRESERVE_PROFILE_REJECTED");
        return;
    }
    atomic_store(&target_return, origin + NP_RETURN_OFF);
    log_line("INTEL_PRESERVE_PROFILE_MATCHED");
}

static int mac_host(const char *s) {
    return s && (!strcasecmp(s, "macos") || !strcasecmp(s, "osx") ||
                 !strcasecmp(s, "darwin") || !strcasecmp(s, "macosx"));
}
static int host_linux_pair(const char *a, const char *b) {
    if (!a || !b) return 0;
    return (mac_host(a) && !strcasecmp(b, "linux")) ||
           (!strcasecmp(a, "linux") && mac_host(b));
}

static int adjust(int result, uintptr_t caller, const char *a, const char *b) {
    uintptr_t expected = atomic_load(&target_return);
    if (!expected || caller != expected) return result;
    if (!result || !host_linux_pair(a, b)) {
        log_line("INTEL_PRESERVE_GATE_COMPARE_ARGUMENTS_NOT_MATCHED");
        return result;
    }
    if (!atomic_exchange(&reported, 1)) {
        log_line("INTEL_PRESERVE_NATIVE_GATE_COMPARE_MATCHED");
        if (np_session_ui_swap(1) >= 0)
            atomic_store(&ui_active, 1);
    }
    return 0;
}

#define CALLER ((uintptr_t)__builtin_extract_return_addr(__builtin_return_address(0)))
#define INTERPOSE(newfn, oldfn) \
    __attribute__((used)) static const struct { const void *replacement; const void *replacee; } \
    pair_##oldfn __attribute__((section("__DATA,__interpose"))) = { \
        (const void *)(uintptr_t)&newfn, (const void *)(uintptr_t)&oldfn \
    }

#if NP_COMPARE_KIND == 1
__attribute__((noinline)) static int hooked_compare(const char *a, const char *b) {
    uintptr_t caller = CALLER;
    return adjust(strcmp(a,b), caller,a,b);
}
INTERPOSE(hooked_compare, strcmp);
#elif NP_COMPARE_KIND == 2
__attribute__((noinline)) static int hooked_compare(const char *a, const char *b) {
    uintptr_t caller = CALLER;
    return adjust(strcasecmp(a,b), caller,a,b);
}
INTERPOSE(hooked_compare, strcasecmp);
#elif NP_COMPARE_KIND == 3
__attribute__((noinline)) static int hooked_compare(const char *a, const char *b, size_t n) {
    uintptr_t caller = CALLER;
    int result = strncmp(a,b,n);
    return n >= 5 ? adjust(result, caller,a,b) : result;
}
INTERPOSE(hooked_compare, strncmp);
#elif NP_COMPARE_KIND == 4
__attribute__((noinline)) static int hooked_compare(const char *a, const char *b, size_t n) {
    uintptr_t caller = CALLER;
    int result = strncasecmp(a,b,n);
    return n >= 5 ? adjust(result, caller,a,b) : result;
}
INTERPOSE(hooked_compare, strncasecmp);
#elif NP_COMPARE_KIND == 5
/* Valve's exported C comparison uses an int length, not size_t.
 * Bind the original through its verified provider at link time. */
extern int V_strnicmp(const char *, const char *, int);
__attribute__((noinline)) static int hooked_compare(const char *a, const char *b, int n) {
    uintptr_t caller = CALLER;
    int result = V_strnicmp(a,b,n);
    return n == INT_MAX ? adjust(result, caller,a,b) : result;
}
INTERPOSE(hooked_compare, V_strnicmp);
#else
#error Unverified comparison ABI
#endif

/* dyld has already loaded our library. Stop it being inherited by games,
 * but keep every other existing insertion entry, including Valve's. */
static void remove_own_insert(void) {
    const char *own = getenv("STEAMPLAY_INTEL_PRESERVE_LIB");
    char *filtered = NULL;
    if (np_filter_insert(getenv("DYLD_INSERT_LIBRARIES"), own, &filtered) == 1) {
        if (*filtered) setenv("DYLD_INSERT_LIBRARIES", filtered, 1);
        else unsetenv("DYLD_INSERT_LIBRARIES");
    }
    free(filtered);
}

__attribute__((constructor))
static void start(void) {
    remove_own_insert();
    if (!is_active_client()) return;
    log_line("INTEL_PRESERVE_LIBRARY_LOADED");
    uint32_t flags = 0;
    if (!csops(getpid(), 0, &flags, sizeof(flags))) {
        char msg[96];
        snprintf(msg, sizeof(msg), "INTEL_PRESERVE_CODESIGN_FLAGS=0x%08x", flags);
        log_line(msg);
    }
    SecTaskRef task = SecTaskCreateFromSelf(kCFAllocatorDefault);
    CFTypeRef value = task ? SecTaskCopyValueForEntitlement(
        task, CFSTR("com.apple.developer.hid.virtual.device"), NULL) : NULL;
    int hid = value && CFGetTypeID(value) == CFBooleanGetTypeID() &&
              CFBooleanGetValue((CFBooleanRef)value);
    if (value) CFRelease(value);
    if (task) CFRelease(task);
    log_line(hid ? "INTEL_PRESERVE_HID_ENTITLEMENT_PRESENT" :
                   "INTEL_PRESERVE_HID_ENTITLEMENT_NOT_CONFIRMED");
    if (!hid) return;
    _dyld_register_func_for_add_image(on_image);
}

/* Restore only the UI asset we staged; never touch Valve's executable. */
__attribute__((destructor)) static void finish(void) {
    if (atomic_exchange(&ui_active, 0)) np_session_ui_swap(0);
}
