/* Remove only SteamPlay-Intel's own dylib, never Valve's or a game's.
 * Colon-separated DYLD_INSERT_LIBRARIES values may contain spaces.
 */
#pragma once
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <limits.h>
#include <errno.h>
#define NP_INSERT_KEY "DYLD_INSERT_LIBRARIES="
static inline int np_own_insert_path(char *out,size_t cap) {
    const char *state=getenv("STEAMPLAY_INTEL_STATE_DIR");
    if (!state || state[0]!='/') return 0;
    int n=snprintf(out,cap,"%s/libsteamplay-intel-live.dylib",state);
    return n>0 && (size_t)n<cap;
}
/* 0: unchanged (out NULL); 1: removed (possibly empty string);
 * -1: out of memory. Exact token match, never a basename/substring. */
static inline int np_filter_insert(const char *value,const char *own,char **out) {
    *out=NULL;
    if (!value || !own || !*own) return 0;
    size_t len=strlen(value), own_len=strlen(own);
    const char *p=value;
    int found=0;
    for (;;) {
        const char *end=strchr(p,':');
        size_t n=end?(size_t)(end-p):strlen(p);
        if(n==own_len && !memcmp(p,own,n)) {found=1;break;}
        if(!end)break;
        p=end+1;
    }
    if(!found)return 0;
    char *result=malloc(len+1);
    if(!result)return -1;
    size_t used=0;int kept=0;
    p=value;
    for (;;) {
        const char *end=strchr(p,':');
        size_t n=end?(size_t)(end-p):strlen(p);
        if(n!=own_len || memcmp(p,own,n)) {
            if(kept++)result[used++]=':';
            memcpy(result+used,p,n);used+=n;
        }
        if(!end)break;
        p=end+1;
    }
    result[used]=0;
    *out=result;
    return 1;
}
/* Free the returned pointer once. Other environment entries are borrowed. */
static inline int np_filter_child_env(char *const envp[],const char *own,char ***out) {
    *out=NULL;
    if(!envp || !own || !*own)return 0;
    const size_t keylen=sizeof(NP_INSERT_KEY)-1;
    size_t count=0,bytes=0;
    while(envp[count]) {
        if(!strncmp(envp[count],NP_INSERT_KEY,keylen))bytes+=strlen(envp[count])+1;
        ++count;
    }
    if(!bytes)return 0;
    char **clean=calloc(1,(count+1)*sizeof(char *)+bytes);
    if(!clean)return ENOMEM;
    char *storage=(char *)(clean+count+1);
    size_t j=0;int changed=0;
    for(size_t i=0;i<count;++i) {
        char *filtered=NULL;
        int rc=0;
        if(!strncmp(envp[i],NP_INSERT_KEY,keylen))
            rc=np_filter_insert(envp[i]+keylen,own,&filtered);
        if(rc<0){free(clean);return ENOMEM;}
        if(!rc){clean[j++]=envp[i];continue;}
        changed=1;
        if(*filtered) {
            size_t n=strlen(filtered)+1;
            memcpy(storage,NP_INSERT_KEY,keylen);
            memcpy(storage+keylen,filtered,n);
            clean[j++]=storage;storage+=keylen+n;
        }
        free(filtered);
    }
    if(!changed){free(clean);return 0;}
    *out=clean;
    return 0;
}
static inline int np_remove_own_insert(void) {
    char own[PATH_MAX];
    if(!np_own_insert_path(own,sizeof(own)))return 0;
    char *filtered=NULL;
    int rc=np_filter_insert(getenv("DYLD_INSERT_LIBRARIES"),own,&filtered);
    if(rc<0)return -1;
    if(!rc)return 0;
    int status=*filtered?setenv("DYLD_INSERT_LIBRARIES",filtered,1):unsetenv("DYLD_INSERT_LIBRARIES");
    free(filtered);
    return status;
}
