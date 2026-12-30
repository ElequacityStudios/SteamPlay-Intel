/* Native startup handoff: temporarily select the locally signed copy of the
 * exact installed Steam executable, then restore Valve's bytes after exec.
 * No global policy changes; refuse to touch unexpected or updated files. */
#include <CommonCrypto/CommonDigest.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <limits.h>

static int read_hash(int fd,char out[65]) {
    struct stat st;
    if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid!=geteuid() ||
       st.st_size<=0 || st.st_size>128*1024*1024 || lseek(fd,0,SEEK_SET)<0) return 0;
    CC_SHA256_CTX c; CC_SHA256_Init(&c);
    unsigned char buf[65536],digest[32];
    ssize_t n;
    for(;;) {
        n=read(fd,buf,sizeof(buf));
        if(n<0 && errno==EINTR) continue;
        if(n<0) return 0;
        if(!n) break;
        CC_SHA256_Update(&c,buf,(CC_LONG)n);
    }
    CC_SHA256_Final(digest,&c);
    for(unsigned i=0;i<32;++i) snprintf(out+i*2,3,"%02x",digest[i]);
    return lseek(fd,0,SEEK_SET)>=0;
}
static int valid_hash(const char *s) {
    return s && strlen(s)==64 && strspn(s,"0123456789abcdef")==64;
}
static int copy_bytes(int in,int out) {
    unsigned char buf[65536];
    for(;;) {
        ssize_t n=read(in,buf,sizeof(buf));
        if(n<0 && errno==EINTR) continue;
        if(n<0)return 0;
        if(!n)return 1;
        size_t at=0;
        while(at<(size_t)n) {
            ssize_t k=write(out,buf+at,(size_t)n-at);
            if(k<0 && errno==EINTR)continue;
            if(k<=0)return 0;
            at+=(size_t)k;
        }
    }
}
/* 0: swapped, 1: already desired, -1: failed or unknown bytes. */
int np_intel_swap_checked(const char *target,const char *source,
                          const char *before,const char *after) {
    if(!target || !source || !valid_hash(before) || !valid_hash(after))return -1;
    int a=-1,b=-1,c=-1,verify=-1,rc=-1;
    char actual[65],temp[PATH_MAX]={0};
    struct stat old;
    a=open(target,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(a<0 || !read_hash(a,actual) || fstat(a,&old))goto done;
    if(!strcmp(actual,after)){rc=1;goto done;}
    if(strcmp(actual,before))goto done;
    b=open(source,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(b<0 || !read_hash(b,actual) || strcmp(actual,after))goto done;
    int len=snprintf(temp,sizeof(temp),"%s.steamplay-intel.XXXXXX",target);
    if(len<0 || (size_t)len>=sizeof(temp)){temp[0]=0;goto done;}
    c=mkstemp(temp);
    if(c<0){temp[0]=0;goto done;}
    if(!copy_bytes(b,c) || fchmod(c,old.st_mode&0777) || fsync(c) ||
       !read_hash(c,actual) || strcmp(actual,after))goto done;
    /* Recheck the target before replacing it; don't overwrite a new update. */
    verify=open(target,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    struct stat now;
    if(verify<0 || fstat(verify,&now) || now.st_dev!=old.st_dev ||
       now.st_ino!=old.st_ino || !read_hash(verify,actual) || strcmp(actual,before))goto done;
    if(rename(temp,target))goto done;
    temp[0]=0;rc=0;
done:
    if(a>=0)close(a);
    if(b>=0)close(b);
    if(c>=0)close(c);
    if(verify>=0)close(verify);
    if(temp[0])unlink(temp);
    return rc;
}

#ifndef NP_STARTUP_SWAP_ONLY
#include <mach-o/dyld.h>
#include "backend-mode.h"
#include <pthread.h>
static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
static int prepared;
static int allowed(const char *target) {
    const char *enabled=getenv("STEAMPLAY_INTEL_STARTUP_HANDOFF");
    const char *active=getenv("STEAMPLAY_INTEL_ACTIVE_EXE");
    const char *name=getprogname();
    if(!enabled || strcmp(enabled,"1") || !active || !target ||
       strcmp(target,active) || !name || strcmp(name,"steam_osx"))return 0;
    char path[PATH_MAX],actual[PATH_MAX],expected[PATH_MAX];
    uint32_t cap=sizeof(path);
    if(_NSGetExecutablePath(path,&cap) || !realpath(path,actual) || !realpath(active,expected))return 0;
    /* Only the known outer bootstrapper or the already-running client. */
    return !strcmp(actual,"/Applications/Steam.app/Contents/MacOS/steam_osx") ||
           !strcmp(actual,expected);
}
static void marker(const char *s) {
    const char *log=getenv("STEAMPLAY_INTEL_TRIAL_LOG");
    if(log){FILE *f=fopen(log,"a");if(f){fprintf(f,"%s pid=%d\n",s,getpid());fclose(f);}}
}
static int load_record(char original[65],char patched[65],char old[PATH_MAX],char replacement[PATH_MAX]) {
    const char *state=getenv("STEAMPLAY_INTEL_STATE_DIR");
    if(!state || state[0]!='/')return 0;
    struct stat st;
    if(lstat(state,&st) || !S_ISDIR(st.st_mode) || st.st_uid!=geteuid() || (st.st_mode&077))return 0;
    char record[PATH_MAX];
    int a=snprintf(record,sizeof(record),"%s/client-handoff.txt",state);
    int b=snprintf(old,PATH_MAX,"%s/steam_osx.original",state);
    int c=snprintf(replacement,PATH_MAX,"%s/steam_osx.signed",state);
    if(a<0 || b<0 || c<0 || a>=PATH_MAX || b>=PATH_MAX || c>=PATH_MAX)return 0;
    int fd=open(record,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(fd<0)return 0;
    char data[131];
    ssize_t n=read(fd,data,sizeof(data));
    close(fd);
    if(n!=130 || data[64]!='\n' || data[129]!='\n')return 0;
    memcpy(original,data,64);original[64]=0;
    memcpy(patched,data+65,64);patched[64]=0;
    return valid_hash(original) && valid_hash(patched);
}
int np_startup_before_exec(const char *path) {
    if(!allowed(path) || !np_backend_enabled())return 0;
    pthread_mutex_lock(&lock);
    if(prepared){pthread_mutex_unlock(&lock);return 0;}
    prepared=1;
    char original[65],patched[65],old[PATH_MAX],replacement[PATH_MAX];
    int rc=-1;
    if(load_record(original,patched,old,replacement))
        rc=np_intel_swap_checked(path,replacement,original,patched);
    marker(rc<0?"INTEL_LIVE_HANDOFF_UNCHANGED":rc==1?"INTEL_LIVE_HANDOFF_ALREADY_SIGNED":"INTEL_LIVE_HANDOFF_SIGNED");
    pthread_mutex_unlock(&lock);
    return rc==0;
}
void np_startup_restore(const char *path) {
    if(!allowed(path))return;
    char original[65],patched[65],old[PATH_MAX],replacement[PATH_MAX];
    if(!load_record(original,patched,old,replacement))return;
    pthread_mutex_lock(&lock);
    int rc=np_intel_swap_checked(path,old,patched,original);
    marker(rc<0?"INTEL_LIVE_HANDOFF_RESTORE_SKIPPED":rc==1?"INTEL_LIVE_HANDOFF_ORIGINAL_PRESENT":"INTEL_LIVE_HANDOFF_ORIGINAL_RESTORED");
    pthread_mutex_unlock(&lock);
}

/* Session-scoped fallback for the UI asset already verified by the installer.
 * Apply only after the audited client image has appeared. Undo before the
 * next bootstrapper verification, on orderly process exit, or uninstall.
 * A forced termination may leave the patch until the next startup. */
static int ui_record(char target[PATH_MAX],char original[65],char patched[65],
                     char old[PATH_MAX],char replacement[PATH_MAX]) {
    const char *enabled=getenv("STEAMPLAY_INTEL_SESSION_UI");
    const char *active=getenv("STEAMPLAY_INTEL_ACTIVE_EXE");
    const char *state=getenv("STEAMPLAY_INTEL_STATE_DIR");
    if(!enabled || strcmp(enabled,"1") || !active || !state ||
       state[0]!='/' || active[0]!='/')return 0;
    struct stat st;
    if(lstat(state,&st) || !S_ISDIR(st.st_mode) || st.st_uid!=geteuid() || (st.st_mode&077))return 0;
    const char *end=strrchr(active,'/');
    if(!end || strcmp(end+1,"steam_osx"))return 0;
    int a=snprintf(target,PATH_MAX,"%.*s/steamui/chunk~5ad53110ba.js",(int)(end-active),active);
    int b=snprintf(old,PATH_MAX,"%s/steamui.original",state);
    int c=snprintf(replacement,PATH_MAX,"%s/steamui.patched",state);
    char path[PATH_MAX];
    int d=snprintf(path,sizeof(path),"%s/ui-session.txt",state);
    if(a<0 || b<0 || c<0 || d<0 || a>=PATH_MAX || b>=PATH_MAX || c>=PATH_MAX || d>=PATH_MAX)return 0;
    int fd=open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if(fd<0)return 0;
    char data[131];
    ssize_t n=read(fd,data,sizeof(data));
    close(fd);
    if(n!=130 || data[64]!='\n' || data[129]!='\n')return 0;
    memcpy(original,data,64);original[64]=0;
    memcpy(patched,data+65,64);patched[64]=0;
    return valid_hash(original) && valid_hash(patched);
}
int np_session_ui_swap(int enable) {
    char target[PATH_MAX],original[65],patched[65],old[PATH_MAX],replacement[PATH_MAX];
    if(!ui_record(target,original,patched,old,replacement))return -1;
    int rc=enable ? np_intel_swap_checked(target,replacement,original,patched)
                  : np_intel_swap_checked(target,old,patched,original);
    if(enable)
        marker(rc<0?"INTEL_LIVE_SESSION_UI_FAILED":"INTEL_LIVE_SESSION_UI_APPLIED");
    else if(rc==0)
        marker("INTEL_LIVE_SESSION_UI_RESTORED");
    else if(rc<0)
        marker("INTEL_LIVE_SESSION_UI_RESTORE_SKIPPED");
    return rc;
}

#endif
