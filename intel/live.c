/* First live integration: register the real GetCompatTools service and
 * report the tool only if Steam itself has registered the manifest.
 * SpecifyCompatTool remains deliberately unimplemented until request layout
 * and native mapping are validated in the real client. */
#include "gate.h"
#include "backend-mode.h"
#include "webui.h"
#include "intel-webui-profile.h"
#include "macho.h"
#include "log.h"
#include <dobby.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <stdatomic.h>
#include <pthread.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <mach-o/dyld.h>
#include <limits.h>
#include <errno.h>
#include <sys/types.h>

#ifndef NP_BUILD_REVISION
#define NP_BUILD_REVISION "unversioned"
#endif
static const char np_build_identity[] = "STEAMPLAY_INTEL_BUILD=" NP_BUILD_REVISION;

/* Inspect Darwin code signing status; never change kernel policy. */
extern void np_ui_enable(void);
extern void np_startup_restore(const char *);
extern int np_session_ui_swap(int);
static atomic_int session_ui_active;
extern int csops(pid_t pid, unsigned int ops, void *useraddr, size_t usersize);
#define NP_CS_HARD 0x00000100u
#define NP_CS_KILL 0x00000200u
#define NP_CS_RUNTIME 0x00010000u

extern uintptr_t np_rtti_vptr(const struct mach_header_64 *, intptr_t,
                              uintptr_t, size_t, const char *);
typedef void *(*lookup_fn)(void *, const char *);
static lookup_fn lookup_tool;
static const struct mach_header_64 *client;
static intptr_t slide;
static uintptr_t code;
static size_t code_size;
static atomic_int registration_started;
static const char tool_name[] = "steamplay-intel-proton";
static const char tool_display[] = "SteamPlay-Intel (Wine 11.0)";

static int safe_read(uintptr_t address, void *out, size_t size) {
    mach_vm_size_t got = 0;
    if (!address || !size) return 0;
    return mach_vm_read_overwrite(mach_task_self(), address, size,
                (mach_vm_address_t)out, &got) == KERN_SUCCESS && got == size;
}

/* Small protobuf response, no invented tool state or fake selection. */
struct writer { unsigned char buf[512]; size_t len; int ok; };
static void byte(struct writer *w, unsigned char b) {
    if (w->len >= sizeof(w->buf)) { w->ok = 0; return; }
    w->buf[w->len++] = b;
}
static void varint(struct writer *w, size_t x) {
    while (x >= 128 && w->ok) { byte(w, (x & 127) | 128); x >>= 7; }
    byte(w, (unsigned char)x);
}
static void blob(struct writer *w, unsigned field, const void *p, size_t n) {
    varint(w, field * 8 + 2); varint(w, n);
    for (size_t i = 0; i < n && w->ok; ++i) byte(w, ((const unsigned char *)p)[i]);
}
static void string(struct writer *w, unsigned field, const char *s) {
    blob(w, field, s, strlen(s));
}

static int get_tools(uintptr_t req, uintptr_t resp) {
    (void)req;
    uintptr_t mgr = np_intel_gate_manager();
    unsigned char flag = 0;
    if (!mgr || !lookup_tool || !safe_read(mgr + 0x810, &flag, 1) || flag != 1) {
        NP_WARN("INTEL_LIVE_MANAGER_NOT_READY");
        return 1; /* empty, not a fabricated tool */
    }
    void *tool = lookup_tool((void *)mgr, tool_name);
    uintptr_t name_pointer = 0;
    char actual[sizeof(tool_name)];
    if (!tool || !safe_read((uintptr_t)tool + 0x48, &name_pointer, sizeof(name_pointer)) ||
        !safe_read(name_pointer, actual, sizeof(actual)) ||
        memcmp(actual, tool_name, sizeof(tool_name))) {
        NP_WARN("INTEL_LIVE_TOOL_NOT_REGISTERED");
        return 1;
    }
    struct writer item = {.ok = 1}, reply = {.ok = 1};
    string(&item, 1, tool_name);
    string(&item, 2, tool_display);
    blob(&reply, 1, item.buf, item.len);
    if (!item.ok || !reply.ok || !np_webui_parse_into(resp, reply.buf, (uint32_t)reply.len)) {
        NP_ERR("INTEL_LIVE_RESPONSE_REJECTED");
        return 2;
    }
    NP_LOG("INTEL_LIVE_GET_TOOLS_OK (native registered tool)");
    return 1;
}

static void install_service(void *address, DobbyRegisterContext *ctx) {
    (void)address; (void)ctx;
    if (atomic_exchange(&registration_started, 1)) return;
    uintptr_t req = np_rtti_vptr(client, slide, code, code_size,
                                "37CCompatManager_GetCompatTools_Request");
    uintptr_t resp = np_rtti_vptr(client, slide, code, code_size,
                                 "38CCompatManager_GetCompatTools_Response");
    if (!req || !resp) {
        NP_ERR("INTEL_LIVE_MESSAGE_TYPES_UNRESOLVED");
        return;
    }
    NP_LOG("INTEL_LIVE_MESSAGE_TYPES_OK");
    if (!np_webui_register_route("CompatManager.GetCompatTools#1", req, resp, get_tools)) {
        NP_ERR("INTEL_LIVE_ROUTE_REGISTRATION_FAILED");
        return;
    }
    NP_LOG("INTEL_LIVE_GET_TOOLS_ROUTE_OK");
}

static void *worker(void *unused) {
    (void)unused;
    if (np_await_image("steamclient.dylib", 60000, &client, &slide, NULL, 0)) {
        NP_WARN("INTEL_LIVE_CLIENT_NOT_LOADED"); return NULL;
    }
    NP_LOG("INTEL_LIVE_CLIENT_IMAGE_FOUND");
    void *site = NULL;
    if (np_intel_gate_validate(client, slide, &np_profile_tool_lookup, &site) ||
        np_find_section(client, slide, "__TEXT", "__text", &code, &code_size)) {
        NP_ERR("INTEL_LIVE_PROFILE_MISMATCH"); return NULL;
    }
    lookup_tool = (lookup_fn)site;
    NP_LOG("INTEL_LIVE_PROFILE_VALIDATED");
    const char *session_ui = getenv("STEAMPLAY_INTEL_SESSION_UI");
    if (session_ui && !strcmp(session_ui,"1")) {
        if (np_session_ui_swap(1) >= 0)
            atomic_store(&session_ui_active,1);
        else
            np_ui_enable(); /* read-time fallback if the staged swap fails */
    } else {
        np_ui_enable();
    }
    if (!np_backend_enabled()) {
        NP_LOG("INTEL_LIVE_UI_ONLY_MODE");
        return NULL;
    }
    uint32_t flags = 0;
    if (csops(getpid(), 0, &flags, sizeof(flags)) != 0) {
        NP_ERR("INTEL_LIVE_CODESIGN_STATUS_UNAVAILABLE errno=%d", errno);
        return NULL;
    }
    NP_LOG("INTEL_LIVE_CODESIGN_FLAGS=0x%08x", flags);
    const char *probe = getenv("STEAMPLAY_INTEL_PROBE_ONLY");
    if (probe && strcmp(probe, "1") == 0) {
        NP_LOG("INTEL_LIVE_READONLY_PROBE_OK");
        return NULL;
    }
    if (flags & (NP_CS_HARD | NP_CS_KILL | NP_CS_RUNTIME)) {
        NP_WARN("INTEL_LIVE_HOOKS_BLOCKED_BY_SIGNING_POLICY");
        return NULL;
    }
    NP_LOG("INTEL_LIVE_PRE_GATE_HOOK");
    if (np_intel_gate_install(client, slide)) {
        NP_ERR("INTEL_LIVE_GATE_INSTALL_FAILED"); return NULL;
    }
    NP_LOG("INTEL_LIVE_GATE_INSTALLED");
    for (int i = 0; i < 300 && !np_intel_gate_manager(); ++i) usleep(100000);
    if (!np_intel_gate_manager()) { NP_WARN("INTEL_LIVE_MANAGER_NOT_SEEN"); return NULL; }
    NP_LOG("INTEL_LIVE_MANAGER_SEEN");
    if (!np_intel_webui_prepare(client, slide)) {
        NP_ERR("INTEL_LIVE_WEBUI_PREPARE_FAILED"); return NULL;
    }
    uintptr_t dispatch = np_intel_webui_dispatch_site();
    if (!dispatch || DobbyInstrument((void *)dispatch, install_service) != 0) {
        NP_ERR("INTEL_LIVE_DISPATCH_HOOK_FAILED"); return NULL;
    }
    NP_LOG("INTEL_LIVE_DISPATCH_HOOK_OK");
    return NULL;
}

__attribute__((constructor))
static void start_trial(void) {
    const char *enable = getenv("STEAMPLAY_INTEL_LIVE_TRIAL");
    const char *path = getenv("STEAMPLAY_INTEL_TRIAL_LOG");
    if (!enable || strcmp(enable, "1") || !path ||
        strcmp(getprogname(), "steam_osx")) return;
    np_log_file = fopen(path, "a");
    if (np_log_file) setlinebuf(np_log_file);
    NP_LOG("INTEL_LIVE_LIBRARY_LOADED pid=%d %s", getpid(), np_build_identity);
    /* Allow the bootstrapper to relaunch the canonical client, but start
       hooks only in that client and stop propagating our library to helpers. */
    const char *expected = getenv("STEAMPLAY_INTEL_ACTIVE_EXE");
    char executable[PATH_MAX], actual[PATH_MAX], canonical[PATH_MAX];
    uint32_t cap = sizeof(executable);
    if (!expected || _NSGetExecutablePath(executable, &cap) != 0 ||
        !realpath(executable, actual) || !realpath(expected, canonical)) {
        NP_ERR("INTEL_LIVE_EXECUTABLE_PATH_UNKNOWN");
        return;
    }
    if (strcmp(actual, canonical) != 0) {
        NP_LOG("INTEL_LIVE_BOOTSTRAP_ONLY");
        /* Restore a UI asset left by an interrupted prior session before
           allowing Steam to verify its installation. */
        const char *session_ui=getenv("STEAMPLAY_INTEL_SESSION_UI");
        if (session_ui && !strcmp(session_ui,"1"))
            np_session_ui_swap(0);
        return;
    }
    /* The signed image has been mapped by exec; restore original file bytes
       before Steam verifies its installation. Runtime signing guard remains. */
    np_startup_restore(expected);
    const char *runtime_ui = getenv("STEAMPLAY_INTEL_RUNTIME_UI");
    const char *session_ui=getenv("STEAMPLAY_INTEL_SESSION_UI");
    if (runtime_ui && !strcmp(runtime_ui,"1") && np_backend_enabled() && !(session_ui && !strcmp(session_ui,"1"))) {
        NP_LOG("INTEL_LIVE_SELECTIVE_CHILD_INSERT");
    } else if (unsetenv("DYLD_INSERT_LIBRARIES") != 0) {
        NP_ERR("INTEL_LIVE_CHILD_ENV_CLEANUP_FAILED");
        return;
    }
    else { NP_LOG("INTEL_LIVE_CHILD_INSERT_REMOVED"); }
    pthread_t thread;
    if (!pthread_create(&thread, NULL, worker, NULL)) pthread_detach(thread);
    else NP_ERR("INTEL_LIVE_THREAD_FAILED");
}

/* No thread joins or code-hook removal on exit; just restore the known UI asset. */
__attribute__((destructor))
static void finish_trial(void) {
    if (atomic_exchange(&session_ui_active,0))
        np_session_ui_swap(0);
}
