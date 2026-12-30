#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <CommonCrypto/CommonDigest.h>
extern int np_ui_transform(unsigned char *,size_t);
int main(int argc,char **argv) {
    if(argc!=2) return 1;
    FILE *f=fopen(argv[1],"rb");if(!f)return 2;
    if(fseek(f,0,SEEK_END))return 3;
    long len=ftell(f);if(len<=0 || len>32000000)return 4;
    rewind(f);
    unsigned char *raw=malloc((size_t)len);if(!raw)return 5;
    if(fread(raw,1,(size_t)len,f)!=(size_t)len)return 6;
    fclose(f);
    raw[0]^=1;
    if(np_ui_transform(raw,(size_t)len))return 7;
    raw[0]^=1;
    if(!np_ui_transform(raw,(size_t)len))return 8;
    unsigned char digest[32];CC_SHA256(raw,(CC_LONG)len,digest);
    for(int i=0;i<32;++i)printf("%02x",digest[i]);
    puts("");
    free(raw);return 0;
}
