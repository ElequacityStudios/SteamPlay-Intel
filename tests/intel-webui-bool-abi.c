/* Synthetic SysV AMD64 Boolean return: deliberately dirty upper EAX bits,
 * as in the actual Steam RegisterHandler function. */
#include "webui-abi.h"
#include <stdio.h>
#if !defined(__x86_64__)
#error Intel-only ABI fixture
#endif
__attribute__((naked,noinline)) static bool accepted(uintptr_t registry, void *record) {
    __asm__ volatile("movl $0x12345601, %eax\n\tretq");
}
__attribute__((naked,noinline)) static bool rejected(uintptr_t registry, void *record) {
    __asm__ volatile("movl $0x12345600, %eax\n\tretq");
}
int main(void) {
    np_register_fn volatile fn = accepted;
    if (!fn(0,0)) return 1;
    fn = rejected;
    if (fn(0,0)) return 2;
    puts("INTEL_WEBUI_BOOL_ABI_OK");
    return 0;
}
