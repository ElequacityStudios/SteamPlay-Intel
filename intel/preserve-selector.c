/* Native selector transport only. Reuses the already built and audited WebUI
 * support library; never calls its inline-hook installer or signing handoff. */
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <dlfcn.h>
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include "gate.h"
#include "request-string.h"
#include "selector-profile.h"

extern void np_preserve_selector_log(const char *);
static void report(const char *fmt, ...) {
    char text[512];
    va_list ap; va_start(ap,fmt); vsnprintf(text,sizeof(text),fmt,ap); va_end(ap);
    np_preserve_selector_log(text);
}
#define NP_ERR(...) report(__VA_ARGS__)
#define NP_WARN(...) report(__VA_ARGS__)
#define NP_LOG(...) report(__VA_ARGS__)
static atomic_uintptr_t manager_ptr;
static atomic_int registration_attempted;
static char provider[4096];
static void *module;
typedef void *(*lookup_fn)(void *, const char *);
typedef void *(*mapping_get_fn)(void *, uint32_t);
typedef void (*mapping_set_fn)(void *, uint32_t, const char *, const char *, uint32_t);
static lookup_fn lookup_tool;
static mapping_get_fn find_mapping, find_app_tool;
static mapping_set_fn set_mapping;
static int (*np_webui_parse_into)(uintptr_t,const void *,uint32_t);
static const char tool_name[] = "steamplay-intel-proton";
static const char tool_display[] = "SteamPlay-Intel (Wine 11.0)";

void np_selector_configure(const char *path) {
    if (path && path[0]=='/' && strlen(path)<sizeof(provider)) strcpy(provider,path);
}
void np_selector_manager(uintptr_t self) {
    if (self) atomic_store(&manager_ptr,self);
}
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

static uintptr_t manager(void);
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


static uintptr_t manager(void) {
    uintptr_t mgr=atomic_load(&manager_ptr);
    unsigned char flag=0;
    return mgr && safe_read(mgr+0x810,&flag,1) && flag==1 ? mgr : 0;
}

void np_selector_dispatch(uintptr_t image_base, uintptr_t caller) {
    (void)caller; /* Exact call chain validated by the interposer. */
    if (!image_base || !*provider || !manager() ||
        atomic_exchange(&registration_attempted,1)) return;
    report("INTEL_SELECTOR_DISPATCH_REACHED");
    const struct mach_header_64 *mh=(const void *)image_base;
    const unsigned char *p=(const unsigned char *)(mh+1);
    size_t left=mh->sizeofcmds;
    intptr_t slide=0;
    int found=0;
    for(uint32_t i=0;i<mh->ncmds;++i) {
        if(left<sizeof(struct load_command)) return;
        const struct load_command *lc=(const void *)p;
        if(lc->cmdsize<sizeof(*lc)||lc->cmdsize>left) return;
        if(lc->cmd==LC_SEGMENT_64 && lc->cmdsize>=sizeof(struct segment_command_64)) {
            const struct segment_command_64 *seg=(const void *)lc;
            if(!strncmp(seg->segname,"__TEXT",16)) {
                slide=(intptr_t)(image_base-seg->vmaddr); found=1; break;
            }
        }
        p+=lc->cmdsize; left-=lc->cmdsize;
    }
    if(!found) return;
    if (!module) module=dlopen(provider,RTLD_NOW|RTLD_LOCAL);
    if(!module) { report("INTEL_SELECTOR_PROVIDER_FAILED %s",dlerror()); return; }
    int (*validate)(const struct mach_header_64 *,intptr_t,const struct np_intel_gate_profile *,void **)=dlsym(module,"np_intel_gate_validate");
    int (*prepare)(const struct mach_header_64 *,intptr_t)=dlsym(module,"np_intel_webui_prepare");
    int (*find_section)(const struct mach_header_64 *,intptr_t,const char *,const char *,uintptr_t *,size_t *)=dlsym(module,"np_find_section");
    uintptr_t (*rtti)(const struct mach_header_64 *,intptr_t,uintptr_t,size_t,const char *)=dlsym(module,"np_rtti_vptr");
    int (*register_route)(const char *,uintptr_t,uintptr_t,int (*)(uintptr_t,uintptr_t))=dlsym(module,"np_webui_register_route");
    np_webui_parse_into=dlsym(module,"np_webui_parse_into");
    if(!validate||!prepare||!find_section||!rtti||!register_route||!np_webui_parse_into) {
        report("INTEL_SELECTOR_PROVIDER_EXPORTS_MISSING"); return;
    }
    void *site=NULL;
    if(validate(mh,slide,&np_selector_tool_lookup,&site)) goto rejected;
    lookup_tool=(lookup_fn)site;
    if(validate(mh,slide,&np_selector_mapping_get,&site)) goto rejected;
    find_mapping=(mapping_get_fn)site;
    if(validate(mh,slide,&np_selector_mapping_set,&site)) goto rejected;
    set_mapping=(mapping_set_fn)site;
    if(validate(mh,slide,&np_selector_app_tool,&site)) goto rejected;
    find_app_tool=(mapping_get_fn)site;
    if(!named_tool(lookup_tool((void *)manager(),tool_name))) {
        report("INTEL_SELECTOR_TOOL_NOT_REGISTERED; retry on later dispatch");
        atomic_store(&registration_attempted,0);
        return;
    }
    uintptr_t code=0; size_t length=0;
    if(find_section(mh,slide,"__TEXT","__text",&code,&length)) goto rejected;
    uintptr_t req=rtti(mh,slide,code,length,"37CCompatManager_GetCompatTools_Request");
    uintptr_t resp=rtti(mh,slide,code,length,"38CCompatManager_GetCompatTools_Response");
    uintptr_t set_req=rtti(mh,slide,code,length,"40CCompatManager_SpecifyCompatTool_Request");
    uintptr_t set_resp=rtti(mh,slide,code,length,"41CCompatManager_SpecifyCompatTool_Response");
    if(!req||!resp||!set_req||!set_resp) {report("INTEL_SELECTOR_RTTI_REJECTED");return;}
    if(!prepare(mh,slide)) {report("INTEL_SELECTOR_WEBUI_PREPARE_FAILED");return;}
    if(!register_route("CompatManager.GetCompatTools#1",req,resp,get_tools)) {
        report("INTEL_SELECTOR_GET_ROUTE_FAILED");return;
    }
    report("INTEL_SELECTOR_GET_ROUTE_OK");
    if(!register_route("CompatManager.SpecifyCompatTool#1",set_req,set_resp,specify_tool)) {
        report("INTEL_SELECTOR_SET_ROUTE_FAILED");return;
    }
    report("INTEL_SELECTOR_ROUTES_READY");
    return;
rejected:
    report("INTEL_SELECTOR_NATIVE_PROFILE_REJECTED");
}
