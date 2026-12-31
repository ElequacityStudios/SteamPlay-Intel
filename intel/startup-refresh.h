/* Bounded startup-only replay scheduler. No process-wide persistent state. */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
struct np_startup_refresh {
    uint64_t start_ms, last_ms;
    uint32_t seen[256];
    size_t count;
};
static inline bool np_startup_tick(struct np_startup_refresh *s,uint64_t now) {
    if (!now) return false;
    if (!s->start_ms) { s->start_ms=now; return false; }
    if (now<s->start_ms || now-s->start_ms<3000 || now-s->start_ms>90000) return false;
    if (s->last_ms && now-s->last_ms<2000) return false;
    s->last_ms=now;
    return true;
}
static inline bool np_startup_seen(const struct np_startup_refresh *s,uint32_t appid) {
    for (size_t i=0;i<s->count;++i) if(s->seen[i]==appid) return true;
    return false;
}
static inline bool np_startup_record(struct np_startup_refresh *s,uint32_t appid) {
    if (!appid || np_startup_seen(s,appid) || s->count>=sizeof(s->seen)/sizeof(s->seen[0])) return false;
    s->seen[s->count++]=appid;
    return true;
}
