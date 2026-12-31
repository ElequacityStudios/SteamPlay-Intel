#include "startup-refresh.h"
#include <assert.h>
#include <stdio.h>
int main(void) {
    struct np_startup_refresh s={0};
    assert(!np_startup_tick(&s,1000));
    assert(!np_startup_tick(&s,3999));
    assert(np_startup_tick(&s,4000));
    assert(!np_startup_tick(&s,5999));
    assert(np_startup_tick(&s,6000));
    assert(np_startup_record(&s,220));
    assert(!np_startup_record(&s,220));
    assert(np_startup_seen(&s,220));
    assert(!np_startup_seen(&s,70));
    assert(np_startup_record(&s,70));
    assert(!np_startup_record(&s,0));
    assert(!np_startup_tick(&s,91001));
    puts("INTEL_STARTUP_REPLAY_SCHEDULER_OK");
}
