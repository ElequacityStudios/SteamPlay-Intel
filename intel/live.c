/* Intel WebUI compatibility service: real native tool enumeration and
 * per-app mapping. No fabricated selections or external mapping database. */
#include "gate.h"
#include "backend-mode.h"
#include "webui.h"
#include "request-string.h"
#include "default-tool.h"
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
#include <dirent.h>
#include <sys/stat.h>
#include <time.h>
#include "startup-refresh.h"
#include "insert-filter.h"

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
typedef void *(*mapping_get_fn)(void *, uint32_t);
typedef void (*mapping_set_fn)(void *, uint32_t, const char *, const char *, uint32_t);
static mapping_get_fn find_mapping, find_app_tool, original_app_tool;
typedef uint32_t (*platforms_fn)(void *, uint32_t);
static platforms_fn valid_platforms;
static atomic_uint default_log_count;
static atomic_flag startup_refresh_busy = ATOMIC_FLAG_INIT;
static struct np_startup_refresh startup_refresh;
static _Thread_local uint32_t refreshing_appid;
static atomic_int routes_ready;
static mapping_set_fn set_mapping;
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

static int read_cstring(uintptr_t address, char *out, size_t cap) {
    if (!address || !cap) return 0;
    for (size_t i = 0; i < cap; ++i) {
        if (!safe_read(address + i, out + i, 1)) return 0;
        if (!out[i]) return 1;
    }
    out[cap - 1] = 0;
    return 0;
}

/* Report a specific failure stage rather than a generic invalid request. */
static int specify_name(uintptr_t req, char *out, size_t cap) {
    uintptr_t tagged = 0;
    int layout = 0;
    if (!safe_read(req + 24, &tagged, sizeof(tagged))) {
        NP_ERR("INTEL_LIVE_SPECIFY_NAME_FIELD_UNREADABLE");
        return 0;
    }
    int result = np_decode_request_name(safe_read, tagged, tool_name, &layout);
    if (!result) {
        NP_ERR("INTEL_LIVE_SPECIFY_NAME_LAYOUT_INVALID tag=%u", (unsigned)(tagged & 7));
        return 0;
    }
    const char *name = result == NP_NAME_TOOL ? tool_name : "";
    if (strlen(name) >= cap) return 0;
    strcpy(out, name);
    NP_LOG("INTEL_LIVE_SPECIFY_NAME_DECODED layout=%d selected=%d", layout, result == NP_NAME_TOOL);
    return 1;
}

static int request_appid(uintptr_t req, size_t offset, uint32_t mask, uint32_t *appid) {
    uint32_t bits = 0;
    *appid = 0;
    if (!safe_read(req + 16, &bits, sizeof(bits))) return 0;
    return !(bits & mask) || safe_read(req + offset, appid, sizeof(*appid));
}

static uintptr_t manager(void) {
    uintptr_t mgr = np_intel_gate_manager();
    unsigned char flag = 0;
    return mgr && safe_read(mgr + 0x810, &flag, 1) && flag == 1 ? mgr : 0;
}

static int named_tool(void *tool) {
    uintptr_t name_pointer = 0;
    char actual[sizeof(tool_name)];
    return tool && safe_read((uintptr_t)tool + 0x48, &name_pointer, sizeof(name_pointer)) &&
           read_cstring(name_pointer, actual, sizeof(actual)) && !strcmp(actual, tool_name);
}

static int selected_mapping(uintptr_t mgr, uint32_t appid, char *out, size_t cap) {
    out[0] = 0;
    if (!mgr || !find_mapping || !appid) return 0;
    void *entry = find_mapping((void *)mgr, appid);
    if (!entry) return 1;
    uintptr_t name = 0;
    if (!safe_read((uintptr_t)entry, &name, sizeof(name))) return 0;
    return !name || read_cstring(name, out, cap);
}

/* Follow NotProton's native fallback, not a cosmetic WebUI override.
 * Retain Steam's own resolver for native games, existing mappings and
 * known incompatible/unknown platform records. Never write mappings from
 * inside this lookup; the registered tool has Steam-managed lifetime. */
static void *default_windows_tool(void *self, uint32_t appid) {
    if (!original_app_tool || !self) return NULL;
    unsigned char initial = 0;
    if (safe_read((uintptr_t)self + 0x810, &initial, 1) && initial <= 1)
        np_intel_gate_prime(self);
    void *resolved = original_app_tool(self, appid);
    if (resolved || !appid || !valid_platforms || !lookup_tool || refreshing_appid == appid) return resolved;
    unsigned char enabled = 0;
    if (!safe_read((uintptr_t)self + 0x810, &enabled, 1) || enabled != 1) return NULL;
    char mapping[256] = "";
    int readable = selected_mapping((uintptr_t)self, appid, mapping, sizeof(mapping));
    int other = readable && *mapping && strcmp(mapping, tool_name);
    if (!readable || other) return NULL;
    uint32_t platforms = valid_platforms(self, appid);
    if (!np_intel_should_default(appid, platforms, false, true, readable, other)) return NULL;
    void *tool = lookup_tool(self, tool_name);
    if (!named_tool(tool)) return NULL;
    if (atomic_fetch_add(&default_log_count, 1) < 64)
        NP_LOG("INTEL_LIVE_DEFAULT_WINDOWS_TOOL appid=%u platforms=0x%x", appid, platforms);
    return tool;
}

static void bool_field(struct writer *w, unsigned field, int value) {
    varint(w, field * 8);
    varint(w, value ? 1 : 0);
}

static int get_tools(uintptr_t req, uintptr_t resp) {
    uint32_t appid = 0;
    if (!request_appid(req, 24, 1, &appid)) {
        NP_ERR("INTEL_LIVE_GET_REQUEST_INVALID");
        return 2;
    }
    uintptr_t mgr = manager();
    if (!mgr || !lookup_tool) {
        NP_WARN("INTEL_LIVE_MANAGER_NOT_READY");
        return 1;
    }
    if (!named_tool(lookup_tool((void *)mgr, tool_name))) {
        NP_WARN("INTEL_LIVE_TOOL_NOT_REGISTERED");
        return 1;
    }

    char chosen[256] = "";
    if (appid && !selected_mapping(mgr, appid, chosen, sizeof(chosen))) {
        NP_ERR("INTEL_LIVE_MAPPING_READ_FAILED appid=%u", appid);
        return 2;
    }
    int selected = !strcmp(chosen, tool_name);
    int active = appid && find_app_tool && named_tool(find_app_tool((void *)mgr, appid));

    struct writer item = {.ok = 1}, reply = {.ok = 1};
    string(&item, 1, tool_name);
    string(&item, 2, tool_display);
    bool_field(&item, 3, 0);
    bool_field(&item, 4, active);
    bool_field(&item, 5, 0);
    bool_field(&item, 6, 0);
    blob(&reply, 1, item.buf, item.len);
    /* Actual native selection, not just an optimistic UI state. */
    string(&reply, 3, chosen);
    if (!item.ok || !reply.ok || !np_webui_parse_into(resp, reply.buf, (uint32_t)reply.len)) {
        NP_ERR("INTEL_LIVE_RESPONSE_REJECTED");
        return 2;
    }
    NP_LOG("INTEL_LIVE_GET_TOOLS_OK appid=%u selected=%d active=%d", appid, selected, active);
    return 1;
}

static int specify_tool(uintptr_t req, uintptr_t resp) {
    (void)resp;
    uint32_t appid = 0;
    char name[256];
    if (!request_appid(req, 32, 2, &appid)) {
        NP_ERR("INTEL_LIVE_SPECIFY_APPID_UNREADABLE");
        return 2;
    }
    NP_LOG("INTEL_LIVE_SPECIFY_APPID_DECODED appid=%u", appid);
    if (!specify_name(req, name, sizeof(name))) {
        NP_ERR("INTEL_LIVE_SPECIFY_REQUEST_INVALID");
        return 2;
    }
    /* Global defaults can affect every native game. This first mapping
       implementation deliberately supports explicit per-game choices only. */
    if (!appid) {
        NP_WARN("INTEL_LIVE_SPECIFY_GLOBAL_UNSUPPORTED");
        return 2;
    }
    if (*name && strcmp(name, tool_name)) {
        NP_WARN("INTEL_LIVE_SPECIFY_UNKNOWN_TOOL appid=%u", appid);
        return 2;
    }
    uintptr_t mgr = manager();
    if (!mgr || !set_mapping || !find_mapping || !lookup_tool ||
        (*name && !named_tool(lookup_tool((void *)mgr, tool_name)))) {
        NP_WARN("INTEL_LIVE_SPECIFY_MANAGER_UNAVAILABLE appid=%u", appid);
        return 2;
    }
    /* The audited Intel implementation copies both C strings, stores the
       priority, and invokes the native mapping update path. */
    set_mapping((void *)mgr, appid, name, "", 250);
    char actual[256];
    if (!selected_mapping(mgr, appid, actual, sizeof(actual)) || strcmp(actual, name)) {
        NP_ERR("INTEL_LIVE_SPECIFY_READBACK_FAILED appid=%u", appid);
        return 2;
    }
    NP_LOG("INTEL_LIVE_SPECIFY_MAPPING_OK appid=%u selected=%d", appid, !!*name);
    int resolved = find_app_tool && named_tool(find_app_tool((void *)mgr, appid));
    NP_LOG("INTEL_LIVE_SPECIFY_RESOLUTION appid=%u active=%d", appid, resolved);
    return 1;
}

/* This resolver otherwise exits before it can call FindToolForTargetApp.
 * Do not change platform masks or pretend that a non-Windows game is valid. */
static void prime_oslist_entry(void *address, DobbyRegisterContext *ctx) {
    (void)address;
    if (!ctx) return;
    uintptr_t self = ctx->general.regs.rdi;
    unsigned char enabled = 0;
    if (safe_read(self + 0x810, &enabled, 1) && enabled <= 1) {
        np_intel_gate_prime((void *)self);
        if (!enabled) NP_LOG("INTEL_LIVE_OSLIST_GATE_PRIMED");
    }
}

/* Replay the exact manual Default -> selected transition, not just a
 * same-value setter call. Run on the audited WebUI dispatch thread, after
 * registration, and retry discovery while Steam is loading its mappings.
 * Only existing explicitly selected, owned game prefixes are candidates.
 */
static uint64_t monotonic_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) return 0;
    return (uint64_t)ts.tv_sec * 1000 + (uint64_t)ts.tv_nsec / 1000000;
}
static void refresh_startup_mappings(void) {
    if (!atomic_load(&routes_ready) || atomic_flag_test_and_set(&startup_refresh_busy)) return;
    uint64_t now=monotonic_ms();
    if (!np_startup_tick(&startup_refresh,now)) goto done;
    uintptr_t mgr=manager();
    if (!mgr || !lookup_tool || !find_mapping || !set_mapping || !find_app_tool ||
        !named_tool(lookup_tool((void *)mgr,tool_name))) goto done;
    const char *home=getenv("HOME");
    char root[PATH_MAX];
    if (!home || snprintf(root,sizeof(root),"%s/Library/Application Support/Steam/steamapps/compatdata",home) >= (int)sizeof(root)) goto done;
    DIR *dir=opendir(root);
    if (!dir) goto done;
    unsigned refreshed=0, candidates=0;
    struct dirent *ent;
    while ((ent=readdir(dir))) {
        const char *name=ent->d_name;
        if (!*name || strspn(name,"0123456789") != strlen(name)) continue;
        char *end=NULL;
        unsigned long value=strtoul(name,&end,10);
        if (!end || *end || !value || value>UINT32_MAX) continue;
        uint32_t appid=(uint32_t)value;
        if (np_startup_seen(&startup_refresh,appid)) continue;
        char marker[PATH_MAX];
        struct stat st;
        if (snprintf(marker,sizeof(marker),"%s/%s/.steamplay-intel",root,name) >= (int)sizeof(marker) ||
            lstat(marker,&st) || !S_ISREG(st.st_mode)) continue;
        FILE *f=fopen(marker,"r");
        if (!f) continue;
        char owned[64]="";
        int owned_ok=fgets(owned,sizeof(owned),f) && !strcmp(owned,"steamplay-intel-v1\n");
        fclose(f);
        if (!owned_ok) continue;
        ++candidates;
        struct { uintptr_t name, config; uint32_t priority; } entry;
        void *mapping=find_mapping((void *)mgr,appid);
        char selected[256], config[512]="";
        if (!mapping || !safe_read((uintptr_t)mapping,&entry,sizeof(entry)) ||
            !read_cstring(entry.name,selected,sizeof(selected)) || strcmp(selected,tool_name) ||
            (entry.config && !read_cstring(entry.config,config,sizeof(config))) ||
            entry.priority!=250) continue;
        if (!np_startup_record(&startup_refresh,appid)) break;
        // The resolver's automatic Windows default must not mask this
        // temporary clear within the setter's own synchronous call chain.
        refreshing_appid=appid;
        set_mapping((void *)mgr,appid,"","",entry.priority);
        char cleared[256];
        int clear_ok=selected_mapping(mgr,appid,cleared,sizeof(cleared)) && !*cleared;
        set_mapping((void *)mgr,appid,tool_name,config,entry.priority);
        refreshing_appid=0;
        char actual[256];
        int ok=selected_mapping(mgr,appid,actual,sizeof(actual)) && !strcmp(actual,tool_name);
        if (!ok) {
            // Best-effort restore if Steam did not retain the mapping.
            set_mapping((void *)mgr,appid,tool_name,config,entry.priority);
            ok=selected_mapping(mgr,appid,actual,sizeof(actual)) && !strcmp(actual,tool_name);
        }
        int active=named_tool(find_app_tool((void *)mgr,appid));
        NP_LOG("INTEL_LIVE_STARTUP_REPLAY appid=%u cleared=%d selected=%d active=%d",appid,clear_ok,ok,active);
        if (!ok) NP_ERR("INTEL_LIVE_STARTUP_RESTORE_FAILED appid=%u",appid);
        if (ok) ++refreshed;
    }
    closedir(dir);
    NP_LOG("INTEL_LIVE_STARTUP_REFRESH_DONE count=%u pending_candidates=%u",refreshed,candidates);
done:
    atomic_flag_clear(&startup_refresh_busy);
}

static void install_service(void *address, DobbyRegisterContext *ctx) {
    (void)address; (void)ctx;
    if (atomic_exchange(&registration_started, 1)) {
        refresh_startup_mappings();
        return;
    }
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

    uintptr_t set_req = np_rtti_vptr(client, slide, code, code_size,
                                     "40CCompatManager_SpecifyCompatTool_Request");
    uintptr_t set_resp = np_rtti_vptr(client, slide, code, code_size,
                                      "41CCompatManager_SpecifyCompatTool_Response");
    if (!set_req || !set_resp) {
        NP_ERR("INTEL_LIVE_SPECIFY_TYPES_UNRESOLVED");
        return;
    }
    if (!np_webui_register_route("CompatManager.SpecifyCompatTool#1", set_req, set_resp, specify_tool)) {
        NP_ERR("INTEL_LIVE_SPECIFY_ROUTE_FAILED");
        return;
    }
    NP_LOG("INTEL_LIVE_SPECIFY_ROUTE_OK");
    atomic_store(&routes_ready, 1);
    refresh_startup_mappings();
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
    void *get_site = NULL, *set_site = NULL, *app_site = NULL, *platform_site = NULL, *oslist_site = NULL;
    if (np_intel_gate_validate(client, slide, &np_profile_mapping_get, &get_site) ||
        np_intel_gate_validate(client, slide, &np_profile_mapping_set, &set_site) ||
        np_intel_gate_validate(client, slide, &np_profile_app_tool, &app_site) ||
        np_intel_gate_validate(client, slide, &np_profile_valid_platforms, &platform_site) ||
        np_intel_gate_validate(client, slide, &np_profile_oslist_entry, &oslist_site)) {
        NP_ERR("INTEL_LIVE_MAPPING_PROFILE_MISMATCH");
        return NULL;
    }
    find_mapping = (mapping_get_fn)get_site;
    set_mapping = (mapping_set_fn)set_site;
    find_app_tool = (mapping_get_fn)app_site;
    valid_platforms = (platforms_fn)platform_site;
    NP_LOG("INTEL_LIVE_MAPPING_PROFILE_OK");
    NP_LOG("INTEL_LIVE_PRE_GATE_HOOK");
    if (np_intel_gate_install(client, slide)) {
        NP_ERR("INTEL_LIVE_GATE_INSTALL_FAILED"); return NULL;
    }
    NP_LOG("INTEL_LIVE_GATE_INSTALLED");
    if (DobbyInstrument(oslist_site, prime_oslist_entry) == 0)
        NP_LOG("INTEL_LIVE_OSLIST_ENTRY_HOOK_OK");
    else NP_ERR("INTEL_LIVE_OSLIST_ENTRY_HOOK_FAILED");
    if (DobbyHook(app_site, (void *)default_windows_tool, (void **)&original_app_tool) == 0 && original_app_tool) {
        find_app_tool = default_windows_tool;
        NP_LOG("INTEL_LIVE_DEFAULT_WINDOWS_HOOK_OK");
    } else {
        NP_ERR("INTEL_LIVE_DEFAULT_WINDOWS_HOOK_FAILED");
        /* Do not retry or call a possibly partially patched site. */
        find_app_tool = original_app_tool;
    }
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
    } else if (np_remove_own_insert() != 0) {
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
