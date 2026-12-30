/* Read-time SteamUI patch, following NotProton's anonymous-fd interposition
 * approach (GPL-3.0). Only the audited Intel client asset is accepted.
 * The original file is never written, and updater reads are not patched. */
#include <CommonCrypto/CommonDigest.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <stddef.h>

#define UI_SIZE 9581453u
static const unsigned char expected_sha[32] = {
    0x50,0x7d,0xb0,0x7f,0xde,0xd9,0x66,0x2e,0x99,0x2e,0x73,0x29,0xaa,0x06,0xe4,0xa1,
    0xae,0x1a,0x8d,0x2f,0x7c,0x2b,0x4a,0xc9,0x8c,0x5e,0xe0,0x18,0x31,0x46,0x0e,0x43
};
static const struct { const char *anchor; unsigned count; size_t gate_offset; } gates[] = {
    {"gt()&&o.push({title:A(" "\x60" "#AppProperties_CompatibilityPage" "\x60" "),route:Z.AppProperties.Compatibility()", 2, 0},
    {"Compatibility:{visible:t&&gt(),title:A(" "\x60" "#Settings_Page_Compatibility" "\x60" ")", 1, sizeof("Compatibility:{visible:t&&")-1},
    {"function wAr(e){return gt()?(0,Y.jsxs)(Ja,{label:A(" "\x60" "#Settings_SteamPlay_SteamPlay" "\x60" ")", 1, sizeof("function wAr(e){return ")-1}
};
int np_ui_transform(unsigned char *raw, size_t size) {
    unsigned char digest[32];
    if (!raw || size != UI_SIZE) return 0;
    CC_SHA256(raw, (CC_LONG)size, digest);
    if (memcmp(digest, expected_sha, 32)) return 0;
    unsigned char *sites[4];
    unsigned total = 0;
    for (size_t j=0; j<sizeof(gates)/sizeof(gates[0]); ++j) {
        size_t length = strlen(gates[j].anchor);
        unsigned count = 0;
        unsigned char *p = raw;
        while ((size_t)(p-raw) < size) {
            unsigned char *at = memmem(p, size-(size_t)(p-raw), gates[j].anchor, length);
            if (!at) break;
            if (++count > gates[j].count || total >= 4) return 0;
            sites[total++] = at + gates[j].gate_offset;
            p = at + length;
        }
        if (count != gates[j].count) return 0;
    }
    if (total != 4) return 0;
    for (unsigned j=0; j<total; ++j) {
        if (memcmp(sites[j], "gt()", 4)) return 0;
    }
    for (unsigned j=0; j<total; ++j) memcpy(sites[j], "true", 4);
    return 1;
}

#ifndef NP_UI_TRANSFORM_ONLY
#include <stdatomic.h>
#include "backend-mode.h"
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <spawn.h>
#include <errno.h>
#include <mach-o/dyld.h>
#include <limits.h>

#define INTERPOSE(replacement, original) \
    __attribute__((used)) static const struct { const void *r; const void *o; } \
    interpose_##original __attribute__((section("__DATA,__interpose"))) = { \
        (const void *)(uintptr_t)&replacement, (const void *)(uintptr_t)&original }

static atomic_int main_ready;
void np_ui_enable(void) { atomic_store(&main_ready, 1); }

static int runtime_enabled(void) {
    const char *v = getenv("STEAMPLAY_INTEL_RUNTIME_UI");
    return v && !strcmp(v,"1");
}
static int helper_path(const char *path) {
    const char *active = getenv("STEAMPLAY_INTEL_ACTIVE_EXE");
    if (!path || !active) return 0;
    const char *end = strrchr(active, '/');
    if (!end) return 0;
    size_t n = (size_t)(end-active);
    const char *suffix = "/Frameworks/Steam Helper.app/Contents/MacOS/Steam Helper";
    return !strncmp(path, active, n) && !strcmp(path+n, suffix);
}
static int reader_ready(void) {
    if (!runtime_enabled()) return 0;
    const char *name = getprogname();
    if (!name) return 0;
    if (!strcmp(name,"steam_osx")) return atomic_load(&main_ready);
    if (strcmp(name,"Steam Helper")) return 0;
    char path[PATH_MAX];
    uint32_t cap=sizeof(path);
    return !_NSGetExecutablePath(path,&cap) && helper_path(path);
}
static int target_path(const char *path) {
    static const char leaf[] = "chunk~5ad53110ba.js";
    if (!path || !reader_ready()) return 0;
    const char *p = strrchr(path,'/');
    size_t n = strlen(path), len = sizeof(leaf)-1;
    (void)p;
    return n >= len && !strcmp(path+n-len,leaf) && (n==len || path[n-len-1]=='/');
}
static void ui_log(void) {
    static atomic_int logged;
    if (atomic_exchange(&logged,1)) return;
    const char *path = getenv("STEAMPLAY_INTEL_TRIAL_LOG");
    if (path) {
        FILE *f = fopen(path,"a");
        if (f) { fprintf(f,"INTEL_LIVE_RUNTIME_UI_SERVED pid=%d\n",getpid()); fclose(f); }
    }
}
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
static int raw_open(const char *path,int flags,mode_t mode) { return (int)syscall(SYS_open,path,flags,mode); }
static int raw_openat(int dir,const char *path,int flags,mode_t mode) { return (int)syscall(SYS_openat,dir,path,flags,mode); }
#pragma clang diagnostic pop

/* Returns a new anonymous fd on success. Never closes or changes the offset
 * of the original fd; callers can fall back to Valve's unchanged data. */
static int patched_fd(int in,int flags) {
    struct stat st;
    if (in<0 || fstat(in,&st) || !S_ISREG(st.st_mode) || st.st_size!=UI_SIZE) return -1;
    unsigned char *raw=malloc(UI_SIZE);
    if (!raw) return -1;
    size_t done=0;
    while (done<UI_SIZE) {
        ssize_t got=pread(in,raw+done,UI_SIZE-done,(off_t)done);
        if (got<0 && errno==EINTR) continue;
        if (got<=0) {free(raw);return -1;}
        done+=(size_t)got;
    }
    if (!np_ui_transform(raw,UI_SIZE)) {free(raw);return -1;}
    char temp[]="/tmp/steamplay-intel-ui.XXXXXX";
    int fd=mkstemp(temp);
    if (fd<0) {free(raw);return -1;}
    unlink(temp);
    done=0;
    while (done<UI_SIZE) {
        ssize_t n=write(fd,raw+done,UI_SIZE-done);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) {close(fd);free(raw);return -1;}
        done+=(size_t)n;
    }
    free(raw);
    if (lseek(fd,0,SEEK_SET)!=0 ||
        ((flags&O_CLOEXEC) && fcntl(fd,F_SETFD,FD_CLOEXEC)<0)) {close(fd);return -1;}
    ui_log();
    return fd;
}
static int can_patch(const char *path,int flags) {
    return !(flags&(O_WRONLY|O_RDWR|O_CREAT|O_TRUNC|O_APPEND)) && target_path(path);
}
static int hook_open(const char *path,int flags,...) {
    mode_t mode=0;
    if (flags&O_CREAT) {va_list ap;va_start(ap,flags);mode=(mode_t)va_arg(ap,int);va_end(ap);}
    if (!can_patch(path,flags))
        return (flags&O_CREAT) ? open(path,flags,mode) : open(path,flags);
    int fd=raw_open(path,flags,mode);
    if (fd<0) return fd;
    int patched=patched_fd(fd,flags);
    if (patched<0) return fd;
    close(fd);return patched;
}
static int hook_openat(int dir,const char *path,int flags,...) {
    mode_t mode=0;
    if (flags&O_CREAT) {va_list ap;va_start(ap,flags);mode=(mode_t)va_arg(ap,int);va_end(ap);}
    if (!can_patch(path,flags))
        return (flags&O_CREAT) ? openat(dir,path,flags,mode) : openat(dir,path,flags);
    int fd=raw_openat(dir,path,flags,mode);
    if (fd<0) return fd;
    int patched=patched_fd(fd,flags);
    if (patched<0) return fd;
    close(fd);return patched;
}
static FILE *hook_fopen(const char *path,const char *mode) {
    /* Calls from the interposing image itself resolve to the original. */
    if (!mode || mode[0]!='r' || strchr(mode,'+') || !target_path(path)) return fopen(path,mode);
    int flags=O_RDONLY;
    if (strchr(mode,'e')) flags|=O_CLOEXEC;
    int fd=raw_open(path,flags,0);
    if (fd<0) return fopen(path,mode);
    int patched=patched_fd(fd,flags);
    if (patched<0) {close(fd);return fopen(path,mode);}
    close(fd);
    FILE *f=fdopen(patched,mode);
    if (!f) {close(patched);return fopen(path,mode);}
    return f;
}

/* Keep the insert only for the actual Steam client and its CEF helper.
 * Other subprocesses receive their original environment minus our insert.
 * No global environment changes and no system-library code patching. */
static int keep_insert(const char *path) {
    const char *active=getenv("STEAMPLAY_INTEL_ACTIVE_EXE");
    const char *session=getenv("STEAMPLAY_INTEL_SESSION_UI");
    return path && ((active && !strcmp(path,active)) ||
                    (!(session && !strcmp(session,"1")) && np_backend_enabled() && helper_path(path)));
}
static int clean_env(const char *path,char *const envp[],char ***out) {
    *out=NULL;
    if (!runtime_enabled() || keep_insert(path) || !envp) return 0;
    size_t count=0;int found=0;
    while(envp[count]) {
        if(!strncmp(envp[count],"DYLD_INSERT_LIBRARIES=",22)) found=1;
        ++count;
    }
    if(!found) return 0;
    char **clean=calloc(count+1,sizeof(char *));
    if(!clean) return ENOMEM;
    size_t j=0;
    for(size_t i=0;i<count;++i)
        if(strncmp(envp[i],"DYLD_INSERT_LIBRARIES=",22)) clean[j++]=envp[i];
    *out=clean;
    return 0;
}
extern int np_startup_before_exec(const char *);
extern void np_startup_restore(const char *);
static int hook_execve(const char *path,char *const argv[],char *const envp[]) {
    char **clean=NULL;int rc=clean_env(path,envp,&clean);
    if(rc) {errno=rc;return -1;}
    int swapped=np_startup_before_exec(path);
    rc=execve(path,argv,clean?clean:envp);
    int e=errno;if(swapped)np_startup_restore(path);free(clean);errno=e;return rc;
}
static int hook_spawn(pid_t *pid,const char *path,const posix_spawn_file_actions_t *fa,
                      const posix_spawnattr_t *attr,char *const argv[],char *const envp[]) {
    char **clean=NULL;int rc=clean_env(path,envp,&clean);
    if(rc) return rc;
    int swapped=np_startup_before_exec(path);
    rc=posix_spawn(pid,path,fa,attr,argv,clean?clean:envp);
    if(rc && swapped)np_startup_restore(path);free(clean);return rc;
}
static int hook_spawnp(pid_t *pid,const char *path,const posix_spawn_file_actions_t *fa,
                       const posix_spawnattr_t *attr,char *const argv[],char *const envp[]) {
    char **clean=NULL;int rc=clean_env(path,envp,&clean);
    if(rc) return rc;
    int swapped=np_startup_before_exec(path);
    rc=posix_spawnp(pid,path,fa,attr,argv,clean?clean:envp);
    if(rc && swapped)np_startup_restore(path);free(clean);return rc;
}
static int hook_execv(const char *path,char *const argv[]) {
    int swapped=np_startup_before_exec(path);
    int rc=execv(path,argv);int e=errno;
    if(swapped)np_startup_restore(path);
    errno=e;return rc;
}
static int hook_execvp(const char *path,char *const argv[]) {
    int swapped=np_startup_before_exec(path);
    int rc=execvp(path,argv);int e=errno;
    if(swapped)np_startup_restore(path);
    errno=e;return rc;
}
INTERPOSE(hook_execv,execv);
INTERPOSE(hook_execvp,execvp);
INTERPOSE(hook_open,open);
INTERPOSE(hook_openat,openat);
INTERPOSE(hook_fopen,fopen);
INTERPOSE(hook_execve,execve);
INTERPOSE(hook_spawn,posix_spawn);
INTERPOSE(hook_spawnp,posix_spawnp);
#endif
