#include <stdio.h>
#include <string.h>
extern int np_intel_swap_checked(const char *,const char *,const char *,const char *);
int main(int argc,char **argv) {
    if(argc!=5)return 2;
    if(np_intel_swap_checked(argv[1],argv[2],argv[4],argv[3])!=-1 &&
       strcmp(argv[3],argv[4])) {
        /* target already contains desired 'before' bytes: no write is needed */
    }
    if(np_intel_swap_checked(argv[1],argv[2],argv[3],argv[4])!=0)return 3;
    if(np_intel_swap_checked(argv[1],argv[2],argv[3],argv[4])!=1)return 4;
    puts("INTEL_STARTUP_HANDOFF_FIXTURE_OK");
    return 0;
}
