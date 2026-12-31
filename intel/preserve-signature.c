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
#include <pthread.h>
#include <spawn.h>
#include <errno.h>
#include <sys/stat.h>
#include <crt_externs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#include "preserve-profile.h"
#include "insert-filter.h"
#ifdef NP_ENABLE_SELECTOR
#include "selector-profile.h"
#include <execinfo.h>
void np_selector_configure(const char *);
void np_selector_manager(uintptr_t);
void np_selector_dispatch(uintptr_t,uintptr_t);
#endif

static _Atomic(uintptr_t) target_return;
static atomic_int reported;
static atomic_int hid_verified;
static atomic_int compare_seen;
static atomic_int image_seen;
static atomic_int mismatch_reported;
static atomic_int ui_active;
extern int np_intel_swap_checked(const char *, const char *, const char *, const char *);
static int log_fd = -1;
static char active_path[PATH_MAX], own_path[PATH_MAX], state_path[PATH_MAX];
static char ui_target[PATH_MAX], ui_original[PATH_MAX], ui_patched[PATH_MAX];
static char ui_before[65], ui_after[65];
static int ui_ready;
static pthread_mutex_t ui_lock = PTHREAD_MUTEX_INITIALIZER;
extern int csops(pid_t, unsigned int, void *, size_t);

static void log_line(const char *msg) {
    if (log_fd >= 0) dprintf(log_fd, "%s pid=%d\n", msg, getpid());
}

static int capture_path(char *out, const char *key) {
    const char *value = getenv(key);
    if (!value || value[0] != '/' || strlen(value) >= PATH_MAX) return 0;
    strcpy(out, value);
    return 1;
}
static int join_path(char *out, const char *dir, const char *leaf) {
    int n = snprintf(out, PATH_MAX, "%s/%s", dir, leaf);
    return n > 0 && n < PATH_MAX;
}
static void capture_ui(void) {
    char record[PATH_MAX], directory[PATH_MAX], data[131];
    if (!capture_path(state_path, "STEAMPLAY_INTEL_STATE_DIR")) return;
    struct stat st;
    if (lstat(state_path, &st) || !S_ISDIR(st.st_mode) ||
        st.st_uid != geteuid() || (st.st_mode & 077)) return;
    strcpy(directory, active_path);
    char *slash = strrchr(directory, '/');
    if (!slash) return;
    *slash = 0;
    if (!join_path(ui_target, directory, "steamui/chunk~5ad53110ba.js") ||
        !join_path(ui_original, state_path, "steamui.original") ||
        !join_path(ui_patched, state_path, "steamui.patched") ||
        !join_path(record, state_path, "ui-session.txt")) return;
    int fd = open(record, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return;
    ssize_t n = read(fd, data, sizeof(data));
    close(fd);
    if (n != 130 || data[64] != '\n' || data[129] != '\n') return;
    memcpy(ui_before, data, 64);
    memcpy(ui_after, data+65, 64);
    ui_ready = strspn(ui_before, "0123456789abcdef") == 64 &&
               strspn(ui_after, "0123456789abcdef") == 64;
}
static int session_ui(int enable) {
    pthread_mutex_lock(&ui_lock);
    int rc = !ui_ready ? -1 : enable ?
        np_intel_swap_checked(ui_target, ui_patched, ui_before, ui_after) :
        np_intel_swap_checked(ui_target, ui_original, ui_after, ui_before);
    if (enable) log_line(rc < 0 ? "INTEL_LIVE_SESSION_UI_FAILED" : "INTEL_LIVE_SESSION_UI_APPLIED");
    else if (!rc) log_line("INTEL_LIVE_SESSION_UI_RESTORED");
    pthread_mutex_unlock(&ui_lock);
    return rc;
}

#ifdef NP_ENABLE_SELECTOR
void np_preserve_selector_log(const char *msg) { log_line(msg); }
static _Thread_local int selector_busy;
static void selector_dispatch(uintptr_t caller, unsigned kind) {
    uintptr_t expected=atomic_load(&target_return);
    if(!expected || selector_busy) return;
    uintptr_t base=expected-NP_RETURN_OFF;
    if(caller<base) return;
    uintptr_t relative=caller-base;
    for(size_t i=0;i<sizeof(np_selector_triggers)/sizeof(np_selector_triggers[0]);++i) {
        const struct np_selector_trigger *t=&np_selector_triggers[i];
        if(t->kind!=kind || t->returns[0]!=relative) continue;
        selector_busy=1;
        int verified=t->depth==1;
        if(!verified) {
            void *frames[32];
            int count=backtrace(frames,32);
            for(int j=0;j+(int)t->depth<=count;++j) {
                unsigned k=0;
                for(;k<t->depth;++k)
                    if((uintptr_t)frames[j+k]!=base+t->returns[k]) break;
                if(k==t->depth) {verified=1;break;}
            }
        }
        if(verified) {
            np_selector_dispatch(base,caller);
            selector_busy=0;
            return;
        }
        selector_busy=0;
    }
}
#endif

static int is_active_client(void) {
    const char *expected = getenv("STEAMPLAY_INTEL_PRESERVE_EXE");
    char executable[PATH_MAX], actual[PATH_MAX], canonical[PATH_MAX];
    uint32_t size = sizeof(executable);
    return expected && !strcmp(getprogname(), "steam_osx") &&
        !_NSGetExecutablePath(executable, &size) &&
        realpath(executable, actual) && realpath(expected, canonical) &&
        !strcmp(actual, canonical);
}

/* A dyld add-image callback can run before dladdr can resolve that image.
 * Identify the client by the audited LC_UUID, not by a path lookup in the callback.
 * For a file-backed Mach-O dylib the header is at the start of __TEXT. */
static void validate_image(const struct mach_header *header, int named_client) {
    if (!header || !atomic_load(&hid_verified) || atomic_load(&target_return)) return;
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
    if (!uuid || memcmp(uuid->uuid, np_expected_uuid, 16)) {
        if (named_client && !atomic_exchange(&mismatch_reported, 1))
            log_line("INTEL_PRESERVE_CLIENT_UUID_MISMATCH");
        return;
    }
    if (!atomic_exchange(&image_seen, 1))
        log_line("INTEL_PRESERVE_CLIENT_IMAGE_FOUND");
    if (!text || text->fileoff != 0 ||
        NP_SITE_OFF > text->filesize || NP_SITE_SIZE > text->filesize - NP_SITE_OFF ||
        NP_RETURN_OFF >= text->filesize) {
        if (!atomic_exchange(&mismatch_reported, 1))
            log_line("INTEL_PRESERVE_PROFILE_REJECTED");
        return;
    }
    uintptr_t origin = (uintptr_t)header;
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256((const void *)(origin + NP_SITE_OFF), NP_SITE_SIZE, digest);
    if (memcmp(digest, np_expected_digest, sizeof(digest))) {
        if (!atomic_exchange(&mismatch_reported, 1))
            log_line("INTEL_PRESERVE_PROFILE_REJECTED");
        return;
    }
    uintptr_t unset = 0;
    if (atomic_compare_exchange_strong(&target_return, &unset, origin + NP_RETURN_OFF))
        log_line("INTEL_PRESERVE_PROFILE_MATCHED");
}

static void on_image(const struct mach_header *header, intptr_t slide) {
    (void)slide;
    validate_image(header, 0);
}

/* Also use the image enumeration API that succeeded in the old UI backend.
 * This is a read-only fallback for dyld versions with different callback timing. */
static void *watch_images(void *unused) {
    (void)unused;
    log_line("INTEL_PRESERVE_IMAGE_WATCHER_RUNNING");
    for (int i = 0; i < 300 && !atomic_load(&target_return); ++i) {
        uint32_t count = _dyld_image_count();
        for (uint32_t j = 0; j < count; ++j) {
            const char *path = _dyld_get_image_name(j);
            if (path && strstr(path, "steamclient.dylib"))
                validate_image(_dyld_get_image_header(j), 1);
            if (atomic_load(&target_return)) break;
        }
        usleep(100000);
    }
    if (!atomic_load(&target_return))
        log_line("INTEL_PRESERVE_CLIENT_IMAGE_NOT_RESOLVED");
    return NULL;
}

/* The comparison can execute before an asynchronous image watcher sees it.
 * Resolve the caller synchronously, but only accept the audited return offset
 * plus exact UUID and instruction hash. No memory writes to Valve's code. */
static uintptr_t resolve_caller(uintptr_t caller) {
    uintptr_t expected = atomic_load(&target_return);
    if (expected || !atomic_load(&hid_verified)) return expected;
    Dl_info info;
    if (dladdr((const void *)caller, &info) && info.dli_fbase &&
        caller >= (uintptr_t)info.dli_fbase &&
        caller - (uintptr_t)info.dli_fbase == NP_RETURN_OFF)
        validate_image((const struct mach_header *)info.dli_fbase, 1);
    return atomic_load(&target_return);
}

static int adjust(int result, uintptr_t caller, const char *a, const char *b) {
    if (!atomic_load(&hid_verified)) return result;
    if (!atomic_exchange(&compare_seen, 1))
        log_line("INTEL_PRESERVE_INTERPOSER_CALLED");
    uintptr_t expected = resolve_caller(caller);
    if (!expected || caller != expected) return result;
    /* The scanner proved a literal linux anchor and the exact field store.
     * Do not assume a particular spelling of the host string. At this one
     * verified return address, require the linux comparison operand. */
    if (!a || !b || (strcasecmp(a, "linux") && strcasecmp(b, "linux"))) {
        log_line("INTEL_PRESERVE_GATE_COMPARE_ARGUMENTS_NOT_MATCHED");
        return result;
    }
    if (!atomic_exchange(&reported, 1)) {
        log_line("INTEL_PRESERVE_NATIVE_GATE_COMPARE_MATCHED");
        if (session_ui(1) >= 0)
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
#ifdef NP_ENABLE_SELECTOR
/* At the audited constructor call the manager is in callee-saved RBX.
 * Capture it before any compiler prologue, preserving the original ABI. */
__attribute__((used,noinline)) int np_selector_compare_body(const char *a,const char *b,int n,uintptr_t caller,uintptr_t self) {
    int result=V_strnicmp(a,b,n);
    if(atomic_load(&hid_verified) && !atomic_exchange(&compare_seen,1))
        log_line("INTEL_PRESERVE_INTERPOSER_CALLED");
    if(n==INT_MAX) {
        int adjusted=adjust(result,caller,a,b);
        if(caller==atomic_load(&target_return) && adjusted==0 &&
           a && b && (!strcasecmp(a,"linux")||!strcasecmp(b,"linux")))
            np_selector_manager(self);
        result=adjusted;
    }
    selector_dispatch(caller,6);
    return result;
}
__attribute__((naked,noinline)) static int hooked_compare(const char *a,const char *b,int n) {
    __asm__ volatile("movq (%rsp), %rcx\n\tmovq %rbx, %r8\n\tjmp _np_selector_compare_body");
}
#else
__attribute__((noinline)) static int hooked_compare(const char *a, const char *b, int n) {
    uintptr_t caller = CALLER;
    int result = V_strnicmp(a,b,n);
    if (atomic_load(&hid_verified) && !atomic_exchange(&compare_seen, 1))
        log_line("INTEL_PRESERVE_INTERPOSER_CALLED");
    return n == INT_MAX ? adjust(result, caller,a,b) : result;
}
#endif
INTERPOSE(hooked_compare, V_strnicmp);
#else
#error Unverified comparison ABI
#endif

#ifdef NP_ENABLE_SELECTOR
/* Preserve every imported function's semantics. Only the exact call chain
 * validated by the scanner can trigger registration. */
#ifdef NP_SELECTOR_KIND_1
__attribute__((noinline)) static size_t selector_strlen(const char *s) {
    uintptr_t caller=CALLER; size_t result=strlen(s); selector_dispatch(caller,1); return result;
}
INTERPOSE(selector_strlen,strlen);
#endif
#ifdef NP_SELECTOR_KIND_2
__attribute__((noinline)) static int selector_strcmp(const char *a,const char *b) {
    uintptr_t caller=CALLER; int result=strcmp(a,b);
    /* Only the equal branch reaches the registry lookup. */
    if (!result) selector_dispatch(caller,2);
    return result;
}
INTERPOSE(selector_strcmp,strcmp);
#endif
#ifdef NP_SELECTOR_KIND_3
__attribute__((noinline)) static int selector_strcasecmp(const char *a,const char *b) {
    uintptr_t caller=CALLER; int result=strcasecmp(a,b); selector_dispatch(caller,3); return result;
}
INTERPOSE(selector_strcasecmp,strcasecmp);
#endif
#ifdef NP_SELECTOR_KIND_4
__attribute__((noinline)) static int selector_strncmp(const char *a,const char *b,size_t n) {
    uintptr_t caller=CALLER; int result=strncmp(a,b,n); selector_dispatch(caller,4); return result;
}
INTERPOSE(selector_strncmp,strncmp);
#endif
#ifdef NP_SELECTOR_KIND_5
__attribute__((noinline)) static int selector_memcmp(const void *a,const void *b,size_t n) {
    uintptr_t caller=CALLER; int result=memcmp(a,b,n); selector_dispatch(caller,5); return result;
}
INTERPOSE(selector_memcmp,memcmp);
#endif
#ifdef NP_SELECTOR_KIND_9
/* Mach-O's __Znwm is the Itanium ABI operator new(size_t). Call the original
 * allocator first and retain its exact result/exception behavior. Only
 * the verified dispatcher return address can invoke our registration. */
extern void *_Znwm(size_t);
__attribute__((noinline)) static void *selector_new(size_t size) {
    uintptr_t caller=CALLER;
    void *result=_Znwm(size);
    if (result && size==0x60) selector_dispatch(caller,9);
    return result;
}
INTERPOSE(selector_new,_Znwm);
#endif
#ifdef NP_SELECTOR_KIND_8
__attribute__((noinline)) static int selector_strncasecmp(const char *a,const char *b,size_t n) {
    uintptr_t caller=CALLER; int result=strncasecmp(a,b,n); selector_dispatch(caller,8); return result;
}
INTERPOSE(selector_strncasecmp,strncasecmp);
#endif
#endif

/* Keep injection for a verified Steam self-relaunch; strip our exact library
 * from all other explicit exec/spawn environments. Never remove Valve's dylibs. */
static int is_steam_relaunch(const char *path) {
    if (!path || !*active_path) return 0;
    if (!strcmp(path, active_path)) return 1;
    char actual[PATH_MAX], expected[PATH_MAX];
    if (!realpath(path, actual) || !realpath(active_path, expected)) return 0;
    return !strcmp(actual, expected);
}
static int child_env(const char *path, char *const envp[], char ***out) {
    *out = NULL;
    if (!*own_path || !envp) return 0;
    if (is_steam_relaunch(path)) {
        log_line("INTEL_PRESERVE_STEAM_RELAUNCH");
        return 0;
    }
    return np_filter_child_env(envp, own_path, out);
}
static int preserve_execve(const char *path, char *const argv[], char *const envp[]) {
    char **clean = NULL;
    int rc = child_env(path, envp, &clean);
    if (rc) { errno = rc; return -1; }
    rc = execve(path, argv, clean ? clean : envp);
    int saved = errno;
    free(clean);
    errno = saved;
    return rc;
}
static int preserve_execv(const char *path, char *const argv[]) {
    return preserve_execve(path, argv, *_NSGetEnviron());
}
static int preserve_spawn(pid_t *pid, const char *path,
                          const posix_spawn_file_actions_t *fa,
                          const posix_spawnattr_t *attr,
                          char *const argv[], char *const envp[]) {
    char **clean = NULL;
    int rc = child_env(path, envp, &clean);
    if (rc) return rc;
    rc = posix_spawn(pid, path, fa, attr, argv, clean ? clean : envp);
    free(clean);
    return rc;
}
static int preserve_spawnp(pid_t *pid, const char *path,
                           const posix_spawn_file_actions_t *fa,
                           const posix_spawnattr_t *attr,
                           char *const argv[], char *const envp[]) {
    char **clean = NULL;
    int rc = child_env(path, envp, &clean);
    if (rc) return rc;
    rc = posix_spawnp(pid, path, fa, attr, argv, clean ? clean : envp);
    free(clean);
    return rc;
}
INTERPOSE(preserve_execve, execve);
INTERPOSE(preserve_execv, execv);
INTERPOSE(preserve_spawn, posix_spawn);
INTERPOSE(preserve_spawnp, posix_spawnp);

__attribute__((constructor))
static void start(void) {
    if (!is_active_client()) return;
    if (!capture_path(active_path, "STEAMPLAY_INTEL_PRESERVE_EXE") ||
        !capture_path(own_path, "STEAMPLAY_INTEL_PRESERVE_LIB")) return;
    char path[PATH_MAX];
    if (capture_path(path, "STEAMPLAY_INTEL_PRESERVE_LOG"))
        log_fd = open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    capture_ui();
#ifdef NP_ENABLE_SELECTOR
    np_selector_configure(getenv("STEAMPLAY_INTEL_SELECTOR_PROVIDER"));
#endif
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
    atomic_store(&hid_verified, 1);
    log_line("INTEL_PRESERVE_REGISTERING_IMAGE_CALLBACK");
    _dyld_register_func_for_add_image(on_image);
    log_line("INTEL_PRESERVE_IMAGE_CALLBACK_REGISTERED");
    pthread_t watcher;
    if (pthread_create(&watcher, NULL, watch_images, NULL) == 0)
        { pthread_detach(watcher); log_line("INTEL_PRESERVE_IMAGE_WATCHER_STARTED"); }
    else log_line("INTEL_PRESERVE_IMAGE_WATCHER_FAILED");
}

/* Restore only the UI asset we staged; never touch Valve's executable. */
__attribute__((destructor)) static void finish(void) {
    if (atomic_exchange(&ui_active, 0)) session_ui(0);
    log_line("INTEL_PRESERVE_PROCESS_EXIT");
}
