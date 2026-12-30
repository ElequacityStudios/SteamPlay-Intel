/* Local diagnostic switch. Fail closed: only explicit "backend" opts into
 * native code hooks and the signing handoff. */
#ifndef NP_INTEL_BACKEND_MODE_H
#define NP_INTEL_BACKEND_MODE_H
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
static inline int np_backend_enabled(void) {
    const char *state=getenv("STEAMPLAY_INTEL_STATE_DIR");
    /* Legacy isolated developer trial, not the native installation. */
    if (!state || !*state) {
        const char *v=getenv("STEAMPLAY_INTEL_LIVE_TRIAL");
        return v && !strcmp(v,"1");
    }
    char path[PATH_MAX];
    int n=snprintf(path,sizeof(path),"%s/backend-mode",state);
    if(n<0 || (size_t)n>=sizeof(path))return 0;
    FILE *f=fopen(path,"r");
    if(!f)return 0;
    char mode[32]={0};
    int ok=fgets(mode,sizeof(mode),f)!=NULL;
    fclose(f);
    return ok && !strcmp(mode,"backend\n");
}
#endif
