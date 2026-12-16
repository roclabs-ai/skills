/* Built without WASH_BUILTIN_CREDENTIALS, like the device binaries. */
#include "security/wash_credentials.h"

#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#ifdef WASH_BUILTIN_CREDENTIALS
#error "device credential test must not enable the built-in migration hashes"
#endif

int main(void)
{
    char directory[] = "/tmp/wash-credentials-device-XXXXXX";
    char path[256];
    wash_auth_credentials_t loaded;
    FILE *file;
    int level;

    memset(&loaded, 0xA5, sizeof(loaded));
    assert(wash_credentials_load("", &loaded) == -1);
    for(size_t i = 0; i < sizeof(loaded); ++i) assert(((unsigned char *)&loaded)[i] == 0xA5);

    assert(mkdtemp(directory) != NULL);
    snprintf(path, sizeof(path), "%s/passwords.thp", directory);
    file = fopen(path, "w");
    assert(file != NULL);
    fprintf(file, "THP1,20000,00112233445566778899aabbccddeeff\n");
    for(level = 1; level <= 4; ++level)
        fprintf(file, "%d,%064d\n", level, level);
    assert(fclose(file) == 0);
    assert(chmod(path, 0600) == 0);
    assert(wash_credentials_load(path, &loaded) == 0 && loaded.iterations == 20000U);
    assert(unlink(path) == 0 && rmdir(directory) == 0);

    puts("device credentials reject the empty path and still load a provisioned THP1 file");
    return 0;
}
