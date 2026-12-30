/* Test the actual 32-bit Steam client import bypass and trampoline without
 * logging in, altering game state, or calling Steamworks APIs. */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

int main(void)
{
    HMODULE client, bridge;
    const unsigned char *entry, *target;
    uint32_t destination;
    if (sizeof(void *) != 4) return 10;
    client = LoadLibraryW(L"C:\\Program Files (x86)\\Steam\\steamclient.dll");
    if (!client) {
        fprintf(stderr, "INTEL_STEAMCLIENT32_LOAD_FAILED winerror=%lu\n", (unsigned long)GetLastError());
        return 11;
    }
    bridge = GetModuleHandleW(L"lsteamclient.dll");
    if (!bridge) {
        fprintf(stderr, "INTEL_STEAMCLIENT32_BRIDGE_NOT_LOADED\n");
        return 12;
    }
    entry = (const unsigned char *)GetProcAddress(client, "CreateInterface");
    target = (const unsigned char *)GetProcAddress(bridge, "CreateInterface");
    if (!entry || !target) return 13;
    if (entry[0] != 0xb8 || entry[5] != 0xff || entry[6] != 0xe0) {
        fprintf(stderr, "INTEL_STEAMCLIENT32_TRAMPOLINE_MISSING\n");
        return 14;
    }
    memcpy(&destination, entry + 1, sizeof(destination));
    if (destination != (uintptr_t)target) {
        fprintf(stderr, "INTEL_STEAMCLIENT32_TRAMPOLINE_TARGET_WRONG\n");
        return 15;
    }
    puts("INTEL_STEAMCLIENT32_REDIRECT_OK");
    return 0;
}
