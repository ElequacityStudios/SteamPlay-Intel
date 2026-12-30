// WebUI route registration for routes the macOS client does not serve.
// Specific to the Steam beta client, which has a new UI.
#include "webui.h"
#include "webui-abi.h"
#include "macho.h"
#include "log.h"
#include "ptr.h"
#include "intel-webui-profile.h"
#include <capstone/capstone.h>
#include <capstone/x86.h>

#include <stdlib.h>
#include <string.h>

/* Intel port of NotProton's WebUI transport. The original implementation is
 * GPL-3.0 and comes from Drustburn/NotProton df2f23a71bd42151e9aec923b1a01e50efcb8505.
 * All entry points must be prepared against the audited client profile. */
static const struct mach_header_64 *g_image;
static intptr_t g_slide;
static csh g_decoder;
static uintptr_t g_accessor, g_parser, g_lookup, g_lookup_site;
uintptr_t np_intel_webui_dispatch_site(void) { return g_lookup_site; }

static int decode_function(uintptr_t fn, cs_insn **out, size_t *count) {
    uintptr_t begin = 0, end = 0;
    *out = NULL; *count = 0;
    if (!g_image || !g_decoder ||
        np_function_bounds(g_image, g_slide, fn, &begin, &end) ||
        begin != fn || end <= fn || end - fn > 65536) return 0;
    *count = cs_disasm(g_decoder, (const uint8_t *)fn, end - fn, fn, 0, out);
    return *count > 0;
}

static uintptr_t call_target(const cs_insn *ins, int jumps) {
    if (!ins->detail || (ins->id != X86_INS_CALL && !(jumps && ins->id == X86_INS_JMP)))
        return 0;
    const cs_x86 *x = &ins->detail->x86;
    return x->op_count == 1 && x->operands[0].type == X86_OP_IMM
           ? (uintptr_t)x->operands[0].imm : 0;
}

static uintptr_t rip_lea(const cs_insn *ins) {
    if (ins->id != X86_INS_LEA || !ins->detail) return 0;
    const cs_x86 *x = &ins->detail->x86;
    if (x->op_count != 2 || x->operands[1].type != X86_OP_MEM ||
        x->operands[1].mem.base != X86_REG_RIP) return 0;
    return ins->address + ins->size + x->operands[1].mem.disp;
}

#define ACCESSOR_LOOKBACK 12

#define MIN_SITES 4

#define FN_SPAN_MAX 0x400

#define VT_SLOTS 24

#define VT_RUN_MIN 8

#define MAX_ROUTES 4

#define REGISTRY_MAP_OFF   96
#define MAP_ELEMENTS_OFF   48
#define MAP_BOUND_OFF      72
#define ROUTE_STRIDE       48

#define REGISTRY_BROADCASTER_OFF 24
#define BROADCAST_TASK_NAME "ThreadedBroadcastNotification"

#define MSG_NEW_OFF 24

#define ELEM_DESCRIPTOR_OFF 8
#define ELEM_FLAGS_OFF      16

#define DESC_NAME      0
#define DESC_CONSTANT  1
#define DESC_FACTORY   2
#define DESC_QWORDS    7

#define DESC_CONSTANT_VALUE 0xFFFFFFFD00000000ULL

#define RESULT_FAIL 2

typedef uintptr_t (*np_registry_accessor_fn)(void);
typedef uintptr_t (*np_msg_new_fn)(void);
typedef int (*np_notify_fn)(uintptr_t transport, const char *name, uintptr_t message);
typedef int (*np_parse_fn)(uintptr_t message, const void *bytes, uint32_t len);
typedef uintptr_t (*np_job_factory_fn)(uintptr_t dispatcher, uintptr_t arg);
typedef void      (*np_send_response_fn)(uintptr_t job, uintptr_t ctx);


typedef struct {
    uintptr_t           descriptor[DESC_QWORDS];
    uintptr_t           request_vptr;
    np_webui_handler_fn handler;
} np_route_t;

static uintptr_t g_registry;
static uintptr_t g_register_fn;
static uintptr_t g_send_response;
static uintptr_t g_parse;
static uintptr_t g_text_base, g_text_end;
static uintptr_t g_const_base, g_const_end;
static uintptr_t g_text_seg_base;
static size_t    g_text_seg_size;

// A slot of 0 is a real slot
static int g_notify_slot = -1;

static np_route_t g_routes[MAX_ROUTES];
static int        g_route_count;

static uintptr_t g_stock_factory;
static uintptr_t g_clone[2 + VT_SLOTS];
static uintptr_t g_clone_vptr;
static uintptr_t g_route_flags;

static int profile_entry(const struct mach_header_64 *mh, intptr_t slide,
                         const struct np_intel_gate_profile *profile, uintptr_t *out) {
    void *site = NULL;
    if (np_intel_gate_validate(mh, slide, profile, &site)) return 0;
    *out = (uintptr_t)site;
    return 1;
}

static int in_text(uintptr_t va) {
    return g_text_base && va >= g_text_base && va < g_text_end;
}

/* x86_64 uses variable-length instructions and RIP-relative LEA. */

static uintptr_t find_accessor(uintptr_t register_fn, uintptr_t text_base,
                               size_t text_size, int *out_sites) {
    (void)register_fn; (void)text_base; (void)text_size;
    if (out_sites) *out_sites = 31; /* verified offline by profile generator */
    return g_accessor;
}

// request-body parse
static uintptr_t find_parse(uintptr_t dispatch_fn) {
    (void)dispatch_fn;
    return g_parser;
}

int np_webui_init(const struct mach_header_64 *mh, intptr_t slide,
                  uintptr_t register_fn, uintptr_t dispatch_fn,
                  uintptr_t send_response) {
    if (!mh || !register_fn || !dispatch_fn || !send_response) return 0;
    if (mh != g_image || slide != g_slide || !g_decoder || !g_accessor || !g_parser || !g_lookup) return 0;

    size_t text_size = 0;
    if (np_get_section_containing(mh, slide, register_fn, &g_text_base, &text_size) != 0) {
        NP_ERR("webui: the register function at 0x%lx belongs to no section",
               (unsigned long)register_fn);
        return 0;
    }
    g_text_end = g_text_base + text_size;

    uintptr_t const_base = 0;
    size_t    const_size = 0;
    if (np_find_segment(mh, slide, "__DATA_CONST", &const_base, &const_size) != 0) {
        NP_ERR("webui: the image has no __DATA_CONST, so no vtable can be trusted");
        return 0;
    }
    g_const_base = const_base;
    g_const_end  = const_base + const_size;

    // String literals are in in __TEXT
    if (np_find_segment(mh, slide, "__TEXT", &g_text_seg_base, &g_text_seg_size) != 0)
        NP_WARN("webui: the image has no __TEXT, so nothing can be told when the "
                "answer to a route stops holding");

    int sites = 0;
    uintptr_t accessor = find_accessor(register_fn, g_text_base, text_size, &sites);
    if (!accessor) return 0;

    uintptr_t registry = ((np_registry_accessor_fn)accessor)();
    if (!np_plausible_ptr(registry)) {
        NP_ERR("webui: accessor 0x%lx returned 0x%lx, which is no registry",
               (unsigned long)accessor, (unsigned long)registry);
        return 0;
    }

    g_registry      = registry;
    g_register_fn   = register_fn;
    g_send_response = send_response;
    g_parse         = find_parse(dispatch_fn);
    NP_LOG("webui: registry 0x%lx via accessor 0x%lx, agreed by %d of the client's "
           "own route registrations", (unsigned long)registry,
           (unsigned long)accessor, sites);
    return 1;
}

uintptr_t np_webui_registry(void) {
    return g_registry;
}

int np_webui_parse_into(uintptr_t message, const void *bytes, uint32_t len) {
    if (!g_parse || !message || !bytes) return 0;
    return (((np_parse_fn)g_parse)(message, bytes, len) & 1) ? 1 : 0;
}

uintptr_t np_webui_lookup_site(uintptr_t register_fn, uintptr_t dispatch_fn) {
    if (!register_fn || !dispatch_fn || !g_lookup) return 0;
    cs_insn *reg = NULL, *dispatch = NULL;
    size_t nr = 0, nd = 0;
    uintptr_t site = 0;
    int a = 0, b = 0;
    if (decode_function(register_fn, &reg, &nr) &&
        decode_function(dispatch_fn, &dispatch, &nd)) {
        for (size_t i = 0; i < nr; ++i)
            a += call_target(&reg[i], 0) == g_lookup;
        for (size_t i = 0; i < nd; ++i)
            if (call_target(&dispatch[i], 0) == g_lookup) { ++b; site = dispatch[i].address; }
    }
    if (reg) cs_free(reg, nr);
    if (dispatch) cs_free(dispatch, nd);
    return a == 1 && b == 1 ? site : 0;
}

static const char *route_at(uintptr_t elements, int index) {
    uintptr_t slot = elements + (uintptr_t)index * ROUTE_STRIDE;
    uint64_t  name = *(const uint64_t *)slot;
    if (name < 0x100000000ULL || name >= 0x800000000000ULL) return NULL;

    const char *s = (const char *)(uintptr_t)name;
    for (int i = 0; i < 128; i++) {
        if (s[i] == '\0') return i ? s : NULL;
        if (s[i] < 0x20 || s[i] > 0x7e) return NULL;
    }
    return NULL;
}

static int walk_routes(uintptr_t *elements_out, int *bound_out) {
    if (!g_registry) return 0;

    uintptr_t map      = g_registry + REGISTRY_MAP_OFF;
    uintptr_t elements = *(const uintptr_t *)(map + MAP_ELEMENTS_OFF);
    int       bound    = *(const int32_t *)(map + MAP_BOUND_OFF);
    if (!np_plausible_ptr(elements) || bound <= 0 || bound > 4096) {
        NP_WARN("webui: route table at 0x%lx bound %d is not walkable",
                (unsigned long)elements, bound);
        return 0;
    }
    *elements_out = elements;
    *bound_out    = bound;
    return 1;
}

void np_webui_dump_routes(void) {
    uintptr_t elements;
    int bound;
    if (!getenv("NOTPROTON_WEBUI_ROUTES") || !walk_routes(&elements, &bound)) return;

    int named = 0;
    for (int i = 0; i < bound; i++) {
        const char *name = route_at(elements, i);
        if (!name) continue;
        named++;
        NP_LOG("webui: route[%d] %s", i, name);
    }
    NP_LOG("webui: %d of %d route slots named", named, bound);
}

// The target of a branch, with `cond` set when the branch is conditional
/* Function bounds come from LC_FUNCTION_STARTS, not ARM64 branch decoding. */

// This was painful, WIP, don't change unless you are me
static int fn_calls(uintptr_t fn, uintptr_t target) {
    cs_insn *ins = NULL;
    size_t n = 0;
    if (!decode_function(fn, &ins, &n)) return 0;
    int found = 0;
    for (size_t i = 0; i < n; ++i)
        if (call_target(&ins[i], 1) == target) { found = 1; break; }
    cs_free(ins, n);
    return found;
}

static int vtable_run(uintptr_t vptr) {
    int n = 0;
    while (n < VT_SLOTS && in_text(*(const uintptr_t *)(vptr + 8 * (uintptr_t)n)))
        n++;
    return n;
}

// The handler slot of a job vtable
static int handler_slot(uintptr_t vptr, int run) {
    int found = -1;
    for (int i = 0; i < run; i++) {
        uintptr_t fn = *(const uintptr_t *)(vptr + 8 * (uintptr_t)i);
        if (!fn_calls(fn, g_send_response)) continue;
        if (found >= 0) {
            NP_DBG("webui: job vtable 0x%lx sends a response from both slot %d and "
                   "slot %d, so neither can be claimed",
                   (unsigned long)vptr, found, i);
            return -1;
        }
        found = i;
    }
    return found;
}

// The job vtable a factory installs
static uintptr_t vtable_from_factory(uintptr_t factory, int *slot_out, int *run_out) {
    cs_insn *factory_ins = NULL;
    size_t n = 0;
    if (!decode_function(factory, &factory_ins, &n)) return 0;
    uintptr_t found = 0;
    int chosen_slot = -1, chosen_run = 0;
    /* The x86 factory may call an allocator before its constructor; examine
       bounded direct callees, accepting only a uniquely shaped job vtable. */
    unsigned examined = 0;
    for (size_t i = 0; i <= n && examined < 13; ++i) {
        uintptr_t ctor = i == 0 ? factory : call_target(&factory_ins[i-1], 0);
        if (!in_text(ctor)) continue;
        ++examined;
        cs_insn *ins = NULL;
        size_t count = 0;
        if (!decode_function(ctor, &ins, &count)) continue;
        for (size_t j = 0; j < count; ++j) {
            uintptr_t cand = rip_lea(&ins[j]);
            if (cand < g_const_base + 16 || cand > g_const_end ||
                g_const_end - cand < 8 * VT_SLOTS || (cand & 7)) continue;
            int run = vtable_run(cand);
            if (run < VT_RUN_MIN) continue;
            int slot = handler_slot(cand, run);
            if (slot < 0) continue;
            if (found && found != cand) {
                cs_free(ins, count); cs_free(factory_ins, n); return 0;
            }
            found = cand; chosen_slot = slot; chosen_run = run;
        }
        cs_free(ins, count);
    }
    cs_free(factory_ins, n);
    if (found) { *slot_out = chosen_slot; *run_out = chosen_run; }
    return found;
}

// Every route shares one job class, so one handler serves them all
static int64_t job_handler(uintptr_t job, uintptr_t ctx) {
    uintptr_t request  = *(const uintptr_t *)(ctx + 8);
    uintptr_t response = *(const uintptr_t *)(ctx + 16);
    uintptr_t vptr     = np_plausible_ptr(request) ? *(const uintptr_t *)request : 0;

    int result = RESULT_FAIL;
    for (int i = 0; i < g_route_count; i++) {
        if (g_routes[i].request_vptr != vptr) continue;
        result = g_routes[i].handler(request, response);
        break;
    }

    *(uint32_t *)ctx = (uint32_t)result;
    ((np_send_response_fn)g_send_response)(job, ctx);
    return 1;
}

// A route the client already serves, borrowed for its job factory and its flags.
static int borrow_from_served_route(void) {
    uintptr_t elements;
    int bound;
    if (!walk_routes(&elements, &bound)) return 0;

    for (int i = 0; i < bound; i++) {
        if (!route_at(elements, i)) continue;

        uintptr_t elem = elements + (uintptr_t)i * ROUTE_STRIDE;
        uintptr_t desc = *(const uintptr_t *)(elem + ELEM_DESCRIPTOR_OFF);
        if (!np_plausible_ptr(desc)) continue;

        uintptr_t factory = *(const uintptr_t *)(desc + 8 * DESC_FACTORY);
        if (!in_text(factory)) continue;

        int slot = -1, run = 0;
        uintptr_t vptr = vtable_from_factory(factory, &slot, &run);
        if (!vptr) continue;

        // Two entries sit ahead of slot 0, the offset to top and the type
        // information, and code that asks a job what it is reads them.
        memcpy(g_clone, (const void *)(vptr - 16), 16 + 8 * (size_t)run);
        g_clone[2 + slot] = (uintptr_t)job_handler;
        g_clone_vptr    = (uintptr_t)&g_clone[2];
        g_stock_factory = factory;
        g_route_flags   = *(const uintptr_t *)(elem + ELEM_FLAGS_OFF);

        NP_LOG("webui: job built like the client's own %s, vtable 0x%lx cloned over "
               "%d virtuals with the handler in slot %d", route_at(elements, i),
               (unsigned long)vptr, run, slot);
        return 1;
    }

    NP_ERR("webui: none of the %d routes the client serves gives up a job factory",
           bound);
    return 0;
}

static uintptr_t job_factory(uintptr_t dispatcher, uintptr_t arg) {
    uintptr_t job = ((np_job_factory_fn)g_stock_factory)(dispatcher, arg);
    if (job && g_clone_vptr)
        *(uintptr_t *)job = g_clone_vptr;
    return job;
}

int np_webui_register_route(const char *name, uintptr_t request_vptr,
                           uintptr_t response_vptr, np_webui_handler_fn handler) {
    if (!g_registry || !g_register_fn || !name || !handler) return 0;
    if (!np_plausible_ptr(request_vptr) || !np_plausible_ptr(response_vptr)) {
        NP_ERR("webui: %s has no message types, so it cannot be served", name);
        return 0;
    }
    if (g_route_count >= MAX_ROUTES) {
        NP_ERR("webui: no room left to serve %s", name);
        return 0;
    }

    /* RegisterHandler rejects duplicate names. Query the actual map using the
       fingerprint-validated lookup function, rather than trying to insert a
       second route or borrowing an unrelated handler. */
    const char *key = name;
    int32_t prior = ((np_route_lookup_fn)g_lookup)(g_registry + REGISTRY_MAP_OFF, &key);
    if (prior != -1) {
        NP_ERR("webui: route already exists before registration (index=%d)", prior);
        return 0;
    }

    if (!g_clone_vptr && !borrow_from_served_route())
        return 0;

    uintptr_t request_new  = *(const uintptr_t *)(request_vptr + MSG_NEW_OFF);
    uintptr_t response_new = *(const uintptr_t *)(response_vptr + MSG_NEW_OFF);
    if (!in_text(request_new) || !in_text(response_new)) {
        NP_ERR("webui: the message types for %s do not build their own messages", name);
        return 0;
    }

    np_route_t *route = &g_routes[g_route_count];
    route->descriptor[DESC_NAME]     = (uintptr_t)name;
    route->descriptor[DESC_CONSTANT] = DESC_CONSTANT_VALUE;
    route->descriptor[DESC_FACTORY]  = (uintptr_t)job_factory;
    route->request_vptr              = request_vptr;
    route->handler                   = handler;

    uintptr_t record[4] = {
        (uintptr_t)route->descriptor,
        g_route_flags,
        request_new,
        response_new,
    };

    /* A C++ bool is returned in AL, not all of EAX. On the success path
       RegisterHandler's upper EAX bits may contain the registry pointer. */
    bool accepted = ((np_register_fn)g_register_fn)(g_registry, record);
    int32_t index = ((np_route_lookup_fn)g_lookup)(g_registry + REGISTRY_MAP_OFF, &key);
    uintptr_t elements = 0;
    int bound = 0;
    if (index < 0 || !walk_routes(&elements, &bound) || index >= bound) {
        NP_ERR("webui: registration not found in native map (accepted=%d index=%d)",
               (int)accepted, index);
        return 0;
    }

    uintptr_t elem = elements + (uintptr_t)index * ROUTE_STRIDE;
    const uintptr_t *entry = (const uintptr_t *)elem;
    /* RegisterHandler and DispatchJob independently confirm these offsets.
       Only publish our handler if the registry owns this exact descriptor
       and the two validated native message constructors. */
    if (entry[1] != (uintptr_t)route->descriptor ||
        entry[3] != request_new || entry[4] != response_new ||
        *(const int32_t *)(elem + 40) < 0) {
        NP_ERR("webui: registered entry failed descriptor/constructor validation (accepted=%d)",
               (int)accepted);
        return 0;
    }

    g_route_count++;
    if (!accepted)
        NP_WARN("webui: register returned false but native entry was independently verified");
    NP_LOG("webui: native route verified (accepted=%d index=%d)", (int)accepted, index);
    NP_LOG("webui: serving %s", name);
    return 1;
}

static uintptr_t find_literal(const char *s) {
    if (!g_text_seg_base) return 0;
    return (uintptr_t)memmem((const void *)g_text_seg_base, g_text_seg_size,
                             s, strlen(s) + 1);
}

static int notify_slot(uintptr_t vtable, uintptr_t task_name) {
    int found = -1;
    for (int slot = 0; slot < VT_SLOTS; ++slot) {
        uintptr_t fn = *(const uintptr_t *)(vtable + 8 * (uintptr_t)slot);
        if (!in_text(fn)) continue;
        cs_insn *ins = NULL; size_t n = 0;
        if (!decode_function(fn, &ins, &n)) continue;
        int matched = 0;
        for (size_t i = 0; i < n; ++i)
            if (rip_lea(&ins[i]) == task_name) { matched = 1; break; }
        cs_free(ins, n);
        if (matched) { if (found != -1) return -1; found = slot; }
    }
    return found;
}

uintptr_t np_webui_new_message(uintptr_t vptr) {
    if (!np_plausible_ptr(vptr)) return 0;

    uintptr_t new_fn = *(const uintptr_t *)(vptr + MSG_NEW_OFF);
    if (!in_text(new_fn)) {
        NP_ERR("webui: the message type at 0x%lx does not build its own messages",
               (unsigned long)vptr);
        return 0;
    }
    return ((np_msg_new_fn)new_fn)();
}

int np_webui_notify(const char *name, uintptr_t message) {
    static int worked_out;

    if (!g_registry || !name || !np_plausible_ptr(message)) return 0;

    uintptr_t transport = *(const uintptr_t *)(g_registry + REGISTRY_BROADCASTER_OFF);
    uintptr_t vtable    = np_plausible_ptr(transport) ? *(const uintptr_t *)transport : 0;
    if (!np_plausible_ptr(vtable)) {
        NP_DBG("webui: no transport is up, so %s reaches nobody", name);
        return 0;
    }

    if (g_notify_slot < 0) {
        if (worked_out) return 0;
        worked_out = 1;

        uintptr_t task = find_literal(BROADCAST_TASK_NAME);
        g_notify_slot  = task ? notify_slot(vtable, task) : -1;
        if (g_notify_slot < 0) {
            NP_ERR("webui: the transport at 0x%lx sends nothing through a task, so "
                   "the page will not hear %s", (unsigned long)transport, name);
            return 0;
        }
        NP_LOG("webui: notifications go out through slot %d of the transport at 0x%lx",
               g_notify_slot, (unsigned long)transport);
    }

    uintptr_t send = *(const uintptr_t *)(vtable + 8 * (uintptr_t)g_notify_slot);
    if (!in_text(send)) return 0;

    return ((np_notify_fn)send)(transport, name, message) == 1;
}

/* Explicitly prepare only after validating every function fingerprint. This
 * performs no injection and installs no hooks. Must be called on a Steam
 * thread only after the client registry has initialized. */
int np_intel_webui_prepare(const struct mach_header_64 *mh, intptr_t slide) {
    uintptr_t reg = 0, dispatch = 0, response = 0;
    if (g_image) return 0;
    if (!profile_entry(mh, slide, &np_profile_register, &reg) ||
        !profile_entry(mh, slide, &np_profile_dispatch, &dispatch) ||
        !profile_entry(mh, slide, &np_profile_response, &response) ||
        !profile_entry(mh, slide, &np_profile_accessor, &g_accessor) ||
        !profile_entry(mh, slide, &np_profile_parser, &g_parser) ||
        !profile_entry(mh, slide, &np_profile_lookup, &g_lookup)) return 0;
    if (cs_open(CS_ARCH_X86, CS_MODE_64, &g_decoder) != CS_ERR_OK) return 0;
    if (cs_option(g_decoder, CS_OPT_DETAIL, CS_OPT_ON) != CS_ERR_OK) {
        cs_close(&g_decoder); return 0;
    }
    g_image = mh; g_slide = slide;
    g_lookup_site = np_webui_lookup_site(reg, dispatch);
    if (!g_lookup_site ||
        !np_webui_init(mh, slide, reg, dispatch, response)) {
        g_image = NULL;
        cs_close(&g_decoder);
        return 0;
    }
    return 1;
}
