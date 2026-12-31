#include "insert-filter.h"
#include <assert.h>
#include <stdio.h>
#define OWN "/Users/test/Library/Application Support/SteamPlay-Intel/native-install/libsteamplay-intel-live.dylib"
#define VALVE "/Steam/ValveInput.dylib"
#define OTHER "/Other/overlay.dylib"
static void check(const char *in,const char *expected) {
    char *out=NULL;
    int rc=np_filter_insert(in,OWN,&out);
    if(!expected){assert(!rc && !out);return;}
    assert(rc==1 && out && !strcmp(out,expected));
    free(out);
}
int main(void) {
    check(OWN,"");
    check(OWN ":" VALVE,VALVE);
    check(VALVE ":" OWN ":" OTHER,VALVE ":" OTHER);
    check(VALVE ":" OWN,VALVE);
    check(OWN ":" OWN ":" OTHER,OTHER);
    check(VALVE ":" OTHER,NULL);
    check(OWN ".old",NULL);
    check("/different/libsteamplay-intel-live.dylib",NULL);
    check("",NULL);
    char *env[]={"SteamAppId=504230",NP_INSERT_KEY VALVE ":" OWN ":" OTHER,"PATH=/bin",NULL};
    char **clean=NULL;
    assert(!np_filter_child_env(env,OWN,&clean) && clean);
    assert(!strcmp(clean[0],env[0]));
    assert(!strcmp(clean[1],NP_INSERT_KEY VALVE ":" OTHER));
    assert(!strcmp(clean[2],env[2]) && !clean[3]);
    free(clean);
    char *valve[]={"SteamAppId=504230",NP_INSERT_KEY VALVE,NULL};
    assert(!np_filter_child_env(valve,OWN,&clean) && !clean);
    char *alone[]={NP_INSERT_KEY OWN,"PATH=/bin",NULL};
    assert(!np_filter_child_env(alone,OWN,&clean) && clean);
    assert(!strcmp(clean[0],"PATH=/bin") && !clean[1]);
    free(clean);
    puts("INTEL_CHILD_INSERT_FILTER_OK");
}
