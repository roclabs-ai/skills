#define _POSIX_C_SOURCE 200809L
#include "platform/wash_device_info.h"
#include "security/wash_crypto.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void expect_id(const char *serial, const char *expected)
{
    wash_device_identity_t identity;
    assert(wash_device_identity_from_serial(serial, &identity) == 0);
    assert(strcmp(identity.device_id, expected) == 0);
    assert(strlen(identity.chip_serial) == 32U);
}

static void file_case(const char *text, int valid)
{
    char path[] = "/tmp/wash-device-info-XXXXXX";
    int fd = mkstemp(path);
    wash_device_identity_t identity;
    assert(fd >= 0 && write(fd, text, strlen(text)) == (ssize_t)strlen(text));
    close(fd);
    int rc = wash_device_identity_read(path, &identity);
    unlink(path);
    assert((rc == 0) == valid);
    if(valid) assert(strcmp(identity.device_id, "731793197585") == 0);
    else assert(identity.device_id[0] == 0 && identity.chip_serial[0] == 0);
}

int main(void)
{
    static const char *bad[] = {NULL, "", "00000000000000000000000000000000",
        "20681d9801040a5000005c000000000", "g0681d9801040a5000005c0000000000",
        "20681d9801040a5000005c0000000000extra", "20681d9801040a50 0005c0000000000"};
    uint8_t digest[UI_SHA256_SIZE];
    static const uint8_t abc[] = {0xba,0x78,0x16,0xbf,0x8f,0x01,0xcf,0xea,
        0x41,0x41,0x40,0xde,0x5d,0xae,0x22,0x23,0xb0,0x03,0x61,0xa3,0x96,0x17,
        0x7a,0x9c,0xb4,0x10,0xff,0x61,0xf2,0x00,0x15,0xad};
    ui_sha256((const uint8_t *)"abc", 3, digest);
    assert(memcmp(digest, abc, sizeof(abc)) == 0);
    expect_id("20681d9801040a5000005c0000000000", "731793197585");
    expect_id(" \t20681D9801040A5000005C0000000000\r\n", "731793197585");
    expect_id("00000000000000000000000000000001", "162864966174");
    expect_id("ffffffffffffffffffffffffffffffff", "893258022956");
    expect_id("00000000000000000000000000000033", "002430905484");
    for(size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i) {
        wash_device_identity_t identity;
        memset(&identity, 'x', sizeof(identity));
        assert(wash_device_identity_from_serial(bad[i], &identity) != 0);
        assert(identity.device_id[0] == 0 && identity.chip_serial[0] == 0);
    }
    file_case("platform : sunxi\n sunxi_serial : 20681D9801040A5000005C0000000000\n", 1);
    file_case("sunxi_serial:20681d9801040a5000005c0000000000", 1);
    file_case("other_serial:20681d9801040a5000005c0000000000\n", 0);
    file_case("sunxi_serial:00000000000000000000000000000000\n", 0);
    file_case("sunxi_serial:20681d9801040a5000005c0000000000\nsunxi_serial:20681d9801040a5000005c0000000000\n", 0);
    puts("device identity: SHA-256 vector, approved ID, leading zeros, normalization and unavailable input PASS");
    return 0;
}
