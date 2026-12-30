#include "default-tool.h"
#include <assert.h>
#include <stdio.h>
int main(void) {
    assert(np_intel_should_default(1229490,1,false,true,true,false));
    assert(np_intel_should_default(1962700,5,false,true,true,false));
    assert(!np_intel_should_default(70,3,false,true,true,false));
    assert(!np_intel_should_default(220,2,false,true,true,false));
    assert(!np_intel_should_default(42,4,false,true,true,false));
    assert(!np_intel_should_default(42,UINT32_MAX,false,true,true,false));
    assert(!np_intel_should_default(0,1,false,true,true,false));
    assert(!np_intel_should_default(42,1,true,true,true,false));
    assert(!np_intel_should_default(42,1,false,false,true,false));
    assert(!np_intel_should_default(42,1,false,true,false,false));
    assert(!np_intel_should_default(42,1,false,true,true,true));
    puts("INTEL_DEFAULT_WINDOWS_TOOL_POLICY_OK");
}
