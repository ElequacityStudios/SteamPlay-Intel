#include "request-string.h"
#include <stdio.h>
#include <assert.h>

static const char tool[]="steamplay-intel-proton";
static unsigned char storage[24] __attribute__((aligned(8)));
static unsigned char backing[128];
static int read_fixture(uintptr_t p,void *out,size_t n) {
    uintptr_t a=(uintptr_t)storage, b=(uintptr_t)backing;
    if ((p>=a && p-a<=sizeof(storage) && n<=sizeof(storage)-(p-a)) ||
        (p>=b && p-b<=sizeof(backing) && n<=sizeof(backing)-(p-b))) {
        memcpy(out,(void *)p,n); return 1;
    }
    return 0;
}
static void check(unsigned tag,int expected,int expected_layout) {
    int layout=0;
    assert(np_decode_request_name(read_fixture,(uintptr_t)storage|tag,tool,&layout)==expected);
    assert(layout==expected_layout);
}
int main(void) {
    size_t n=strlen(tool);
    assert(n<=22);
    memset(storage,0,24);
    storage[0]=(unsigned char)(n<<1);
    memcpy(storage+1,tool,n+1);
    check(2,NP_NAME_TOOL,NP_LAYOUT_STANDARD);
    memset(storage,0,24);
    memcpy(storage,tool,n+1); storage[23]=(unsigned char)n;
    check(3,NP_NAME_TOOL,NP_LAYOUT_ALTERNATE);
    memset(storage,0,24);
    check(1,NP_NAME_DEFAULT,NP_LAYOUT_BOTH);
    uint64_t ptr=(uintptr_t)backing, len=n;
    memcpy(backing,tool,n+1);
    memset(storage,0,24); storage[0]=0x41;
    memcpy(storage+8,&len,8); memcpy(storage+16,&ptr,8);
    check(2,NP_NAME_TOOL,NP_LAYOUT_STANDARD);
    memset(storage,0,24);
    memcpy(storage,&ptr,8); memcpy(storage+8,&len,8); storage[23]=0x80;
    check(3,NP_NAME_TOOL,NP_LAYOUT_ALTERNATE);
    memset(storage,0xff,24);
    check(3,NP_NAME_INVALID,NP_LAYOUT_NONE);
    puts("INTEL_REQUEST_STRING_ABI_OK");
    return 0;
}
