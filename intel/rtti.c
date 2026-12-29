/* Intel RTTI port of NotProton resolver/anchor.c (df2f23a71bd42151e9aec923b1a01e50efcb8505). */
#include <stdint.h>
#include <string.h>
#include "macho.h"
#include "log.h"
static const char *const data_segs[] = {"__DATA_CONST", "__DATA"};
#define N_DATA_SEGS ((int)(sizeof(data_segs) / sizeof(data_segs[0])))
// RTTI pass: mangled type name to typeinfo to vtable
static uintptr_t type_name_va(const struct mach_header_64 *mh, intptr_t slide,
                              const char *name) {
    uintptr_t base;
    size_t size;
    if (np_find_segment(mh, slide, "__TEXT", &base, &size) != 0) return 0;

    size_t len = strlen(name);
    if (size <= len + 1) return 0;

    const char *region = (const char *)base;
    uintptr_t found = 0;
    for (size_t off = 1; off + len < size; off++) {
        if (region[off] != name[0]) continue;
        if (region[off - 1] != '\0') continue;
        if (memcmp(region + off, name, len) != 0) continue;
        if (region[off + len] != '\0') continue;
        if (found) return 0;            // more than one hit, give up
        found = base + off;
        off += len;
    }
    return found;
}

// Subclass typeinfos point at their base, so referrers are not unique: a vtable
// is told apart by shape. The slot below the typeinfo holds offset-to-top,
// which is zero only for a primary vtable, and the slot above holds the first
// virtual, which lands in code (slot 0 is often a thunk or one-instruction
// getter). The zero check also rejects the base-class field of a derived
// typeinfo, which sits above the name pointer.
static uintptr_t vptr_from_typeinfo(const struct mach_header_64 *mh, intptr_t slide,
                                    uintptr_t text, size_t text_sz, uintptr_t ti) {
    uintptr_t found = 0;

    for (int s = 0; s < N_DATA_SEGS; s++) {
        uintptr_t base;
        size_t size;
        if (np_find_segment(mh, slide, data_segs[s], &base, &size) != 0) continue;
        if (size < 3 * sizeof(uintptr_t)) continue;

        const uintptr_t *p = (const uintptr_t *)base;
        size_t n = size / sizeof(uintptr_t);
        for (size_t i = 1; i + 1 < n; i++) {
            if (p[i] != ti) continue;
            if (p[i - 1] != 0) continue;
            uintptr_t fn = p[i + 1];
            if (fn < text || fn >= text + text_sz) continue;
            if (found) return 0;        // more than one primary vtable, give up
            found = base + (i + 1) * sizeof(uintptr_t);
        }
    }
    return found;
}

uintptr_t np_rtti_vptr(const struct mach_header_64 *mh, intptr_t slide,
                       uintptr_t text_base, size_t text_size,
                       const char *type_name) {
    if (!mh || !type_name || !*type_name || !text_base || !text_size) return 0;

    uintptr_t name = type_name_va(mh, slide, type_name);
    if (!name) {
        NP_WARN("rtti: no unique type name '%s'", type_name);
        return 0;
    }

    uintptr_t found = 0;

    for (int s = 0; s < N_DATA_SEGS; s++) {
        uintptr_t base;
        size_t size;
        if (np_find_segment(mh, slide, data_segs[s], &base, &size) != 0) continue;
        if (size < 2 * sizeof(uintptr_t)) continue;

        const uintptr_t *p = (const uintptr_t *)base;
        size_t n = size / sizeof(uintptr_t);
        for (size_t i = 1; i < n; i++) {
            if (p[i] != name) continue;
            // The name sits at typeinfo+8, so the object starts a slot earlier.
            uintptr_t vptr = vptr_from_typeinfo(mh, slide, text_base, text_size,
                                                base + (i - 1) * sizeof(uintptr_t));
            if (!vptr) continue;
            if (found && found != vptr) {
                NP_WARN("rtti: '%s' reaches more than one vtable", type_name);
                return 0;
            }
            found = vptr;
        }
    }

    if (!found) NP_WARN("rtti: no vtable for type name '%s'", type_name);
    return found;
}
