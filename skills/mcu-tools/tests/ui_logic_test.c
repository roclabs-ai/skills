/*
 * Host-side unit tests for UI credentials, access, conditions, input and local state.
 * Build: make test-ui-logic
 */

#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "protocol/modbus_points.h"
#include "business/wash_catalog.h"
#include "security/wash_credentials.h"
#include "ui/ui_condition.h"
#include "security/wash_crypto.h"
#include "ui/ui_input.h"
#include "app/wash_local_state_internal.h"
#include "ui/ui_local_state.h"

static int failures = 0;

static void expect_true(int cond, const char *name)
{
    if(!cond) {
        fprintf(stderr, "FAIL: %s\n", name);
        failures += 1;
    }
    else {
        printf("ok: %s\n", name);
    }
}

static void test_ui_crypto(void)
{
    static const uint8_t expected_once[UI_SHA256_SIZE] = {
        0x12, 0x0F, 0xB6, 0xCF, 0xFC, 0xF8, 0xB3, 0x2C,
        0x43, 0xE7, 0x22, 0x52, 0x56, 0xC4, 0xF8, 0x37,
        0xA8, 0x65, 0x48, 0xC9, 0x2C, 0xCC, 0x35, 0x48,
        0x08, 0x05, 0x98, 0x7C, 0xB7, 0x0B, 0xE1, 0x7B,
    };
    static const uint8_t expected_twice[UI_SHA256_SIZE] = {
        0xAE, 0x4D, 0x0C, 0x95, 0xAF, 0x6B, 0x46, 0xD3,
        0x2D, 0x0A, 0xDF, 0xF9, 0x28, 0xF0, 0x6D, 0xD0,
        0x2A, 0x30, 0x3F, 0x8E, 0xF3, 0xC2, 0x51, 0xDF,
        0xD6, 0xE2, 0xD8, 0x5A, 0x95, 0x47, 0x4C, 0x43,
    };
    uint8_t output[UI_SHA256_SIZE];

    expect_true(ui_pbkdf2_hmac_sha256((const uint8_t *)"password", 8U,
                                      (const uint8_t *)"salt", 4U, 1U,
                                      output) == 0 &&
                ui_crypto_constant_time_equal(output, expected_once, sizeof(output)),
                "PBKDF2-HMAC-SHA256 iteration-1 vector");
    expect_true(ui_pbkdf2_hmac_sha256((const uint8_t *)"password", 8U,
                                      (const uint8_t *)"salt", 4U, 2U,
                                      output) == 0 &&
                ui_crypto_constant_time_equal(output, expected_twice, sizeof(output)),
                "PBKDF2-HMAC-SHA256 iteration-2 vector");
    output[0] ^= 1U;
    expect_true(!ui_crypto_constant_time_equal(output, expected_twice, sizeof(output)),
                "constant-time digest comparison rejects mismatch");
    ui_crypto_secure_zero(output, sizeof(output));
}

static int load_access_fixture(const char *path, wash_auth_credentials_t *out)
{
    wash_auth_credentials_t decoded;
    int rc = wash_credentials_load(path, &decoded);
    if(!rc) {
        decoded.revision = 1; /* The unit fixture owns this standalone snapshot. */
        *out = decoded;
        ui_crypto_secure_zero(&decoded, sizeof(decoded));
    }
    return rc;
}

static int access_fixture_level(const wash_auth_credentials_t *credentials, const char *password)
{
    int level = 0;
    (void)wash_auth_check_password(credentials, password, &level);
    return level;
}

static void test_ui_access_policy(void)
{
    char hash_file[] = "/tmp/wash-panel-password-test-XXXXXX";
    char link_path[160];
    int descriptor;
    FILE *stream;
    wash_auth_credentials_t credentials;

    (void)load_access_fixture("", &credentials);
    expect_true(wash_catalog_page_level(WASH_CATALOG_PARAMETER_SETTINGS_UUID) == 2,
                "parameter settings requires level 2");
    expect_true(wash_catalog_page_level(WASH_CATALOG_NET_SETTINGS_UUID) == 3,
                "network settings requires level 3");
    expect_true(wash_catalog_page_level(WASH_CATALOG_OTHER_SETTINGS_UUID) == 3,
                "other settings requires level 3");
    expect_true(wash_catalog_page_level(WASH_CATALOG_ADVANCED_SETTINGS_UUID) == 4,
                "advanced settings requires level 4");
    expect_true(access_fixture_level(&credentials, "1234") == 1,
                "level 1 password recognized");
    expect_true(access_fixture_level(&credentials, "11775188") == 2,
                "level 2 password recognized");
    expect_true(access_fixture_level(&credentials, "80987760") == 3,
                "level 3 password recognized");
    expect_true(access_fixture_level(&credentials, "80981177") == 4,
                "level 4 password recognized");
    expect_true(access_fixture_level(&credentials, "wrong") == 0,
                "invalid password rejected");
    expect_true(!(wash_catalog_page_level(WASH_CATALOG_PARAMETER_SETTINGS_UUID) <= 1),
                "level 1 cannot open parameter settings");
    expect_true((wash_catalog_page_level(WASH_CATALOG_PARAMETER_SETTINGS_UUID) <= 3),
                "higher level can open parameter settings");
    expect_true(!(wash_catalog_page_level(WASH_CATALOG_NET_SETTINGS_UUID) <= 2),
                "level 2 cannot open network settings");
    expect_true(!(wash_catalog_page_level(WASH_CATALOG_ADVANCED_SETTINGS_UUID) <= 3),
                "level 3 cannot open advanced settings");
    expect_true((wash_catalog_page_level(WASH_CATALOG_ADVANCED_SETTINGS_UUID) <= 4),
                "level 4 can open advanced settings");

    descriptor = mkstemp(hash_file);
    expect_true(descriptor >= 0, "create password hash fixture");
    if(descriptor >= 0) close(descriptor);
    stream = fopen(hash_file, "w");
    if(stream != NULL) {
        fputs("THP1,10000,a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5a5\n", stream);
        fputs("1,352559ba3b553bed61655e4f7e513dbafbba280d6fbf86a46a72d43d86a8702f\n", stream);
        fputs("2,f109c90217823e90b4206c865fbdc9421c65d122145ca801f6265ed7e410919f\n", stream);
        fputs("3,4b7f47040af46a75a81ad3ae489597c58295fa8d3dc8ea0d7f6433f398be8fc0\n", stream);
        fputs("4,098deb5a62dd661260f267126fa353d8443ac639402ab7903cb6ca4f71a8adea\n", stream);
        fclose(stream);
    }
    expect_true(load_access_fixture(hash_file, &credentials) == 0,
                "load mode-0600 password hash file");
    expect_true(access_fixture_level(&credentials, "33334444") == 3,
                "provisioned PBKDF2 password recognized");
    snprintf(link_path, sizeof(link_path), "%s.link", hash_file);
    (void)unlink(link_path);
    expect_true(symlink(hash_file, link_path) == 0 &&
                load_access_fixture(link_path, &credentials) == -1,
                "reject symlinked password hash file");
    (void)unlink(link_path);
    expect_true(link(hash_file, link_path) == 0 &&
                load_access_fixture(hash_file, &credentials) == -1,
                "reject multiply linked password hash file");
    (void)unlink(link_path);
    expect_true(load_access_fixture(hash_file, &credentials) == 0,
                "accept password hash file again after hardlink removal");
    (void)chmod(hash_file, 0644);
    expect_true(load_access_fixture(hash_file, &credentials) == -1,
                "reject password hash file with broad permissions");
    (void)load_access_fixture("", &credentials);
    unlink(hash_file);
    ui_crypto_secure_zero(&credentials, sizeof(credentials));
}

static ui_generated_condition_t local_equal_condition(uint32_t address,
                                                       int32_t expected)
{
    ui_generated_condition_t condition;
    memset(&condition, 0, sizeof(condition));
    condition.register_id = UI_LOCAL_REGISTER_RW;
    condition.address = address;
    condition.expected_a = expected;
    condition.source = UI_CONDITION_SOURCE_LOCAL;
    condition.comparator_a = UI_CONDITION_EQUAL;
    condition.relation = UI_CONDITION_AND;
    condition.within_relation = UI_CONDITION_AND;
    return condition;
}

/* Narrow condition tests borrow an instance without an application or DB. */
static wash_local_state_t local_state_fixture;

static void test_ui_conditions(void)
{
    ui_generated_condition_t conditions[2];

    wash_local_state_reset(&local_state_fixture);
    ui_local_state_bind(&local_state_fixture);
    conditions[0] = local_equal_condition(101U, 0);
    expect_true(ui_condition_list_met(conditions, 1U),
                "unset local condition register evaluates as zero");
    (void)wash_local_state_restore(&local_state_fixture, &(wash_setting_t){101U, 1U}, 1);
    expect_true(!ui_condition_list_met(conditions, 1U),
                "local equal condition tracks state changes");

    conditions[0] = local_equal_condition(100U, 1);
    conditions[1] = local_equal_condition(100U, 2);
    conditions[1].relation = UI_CONDITION_OR;
    (void)wash_local_state_restore(&local_state_fixture, &(wash_setting_t){100U, 2U}, 1);
    expect_true(ui_condition_list_met(conditions, 2U),
                "ordered FStudio OR condition is preserved");
    (void)wash_local_state_restore(&local_state_fixture, &(wash_setting_t){100U, 3U}, 1);
    expect_true(!ui_condition_list_met(conditions, 2U),
                "OR condition rejects unmatched local state");

    conditions[0] = local_equal_condition(100U, 1);
    conditions[0].expected_b = 2;
    conditions[0].comparator_b = UI_CONDITION_EQUAL;
    conditions[0].within_relation = UI_CONDITION_OR;
    (void)wash_local_state_restore(&local_state_fixture, &(wash_setting_t){100U, 2U}, 1);
    expect_true(ui_condition_list_met(conditions, 1U),
                "two-comparator condition preserves inner OR");
    conditions[0].source = UI_CONDITION_SOURCE_DISABLED;
    expect_true(!ui_condition_list_met(conditions, 1U),
                "disabled external/FLink condition fails closed");
}

static void test_ui_input_conversion(void)
{
    const mb_point_desc_t *signed_point;
    const mb_point_desc_t *scaled_point;
    int signed_id = mb_point_find(1U, MB_AREA_HOLDING, 57U);
    int scaled_id = mb_point_find(1U, MB_AREA_HOLDING, 38U);
    int32_t raw = 0;

    expect_true(signed_id >= 0 && scaled_id >= 0, "find input conversion points");
    if(signed_id < 0 || scaled_id < 0) return;
    signed_point = mb_point_by_id(signed_id);
    scaled_point = mb_point_by_id(scaled_id);
    expect_true(ui_input_engineering_to_raw(signed_point, "-20", &raw) == MB_OK &&
                raw == -20, "parse signed engineering input");
    expect_true(ui_input_engineering_to_raw(scaled_point, "1.0", &raw) == MB_OK &&
                raw == 10, "parse scaled engineering input");
    expect_true(ui_input_engineering_to_raw(scaled_point, "1.05", &raw) == MB_ERR_RANGE,
                "reject value outside register step");
    expect_true(ui_input_engineering_to_raw(scaled_point, "2.0", &raw) == MB_ERR_RANGE,
                "reject engineering value outside source limits");
    expect_true(ui_input_engineering_to_raw(scaled_point, "not-a-number", &raw) ==
                MB_ERR_INVALID_ARG, "reject malformed engineering input");
}

static void test_ui_local_state(void)
{
    uint32_t value = 99U;
    wash_local_state_reset(&local_state_fixture);
    ui_local_state_bind(&local_state_fixture);
    expect_true(ui_local_state_get(65791U, 799998U, &value) == 1 && value == 0U,
                "unset local register reads zero");
    expect_true(ui_local_state_set(65791U, 799998U, 3U) == 0,
                "set local register");
    expect_true(ui_local_state_get(65791U, 799998U, &value) == 0 && value == 3U,
                "read local register");
    expect_true(ui_local_state_toggle(254U, 799998U, &value) == 0 && value == 1U,
                "toggle local bit on");
    expect_true(ui_local_state_toggle(254U, 799998U, &value) == 0 && value == 0U,
                "toggle local bit off");

    wash_setting_t changes[WASH_SETTINGS_CAPACITY];
    expect_true(ui_local_state_set(UI_LOCAL_REGISTER_RW, 100, 2) == -1, "uncommitted RW rejected");
    ui_local_state_begin_preview();
    expect_true(ui_local_state_set(UI_LOCAL_REGISTER_RW, 100, 2) == 0, "RW preview accepted");
    expect_true(ui_local_state_end_preview(changes) == 1, "preview collects RW changes");
    expect_true(ui_local_state_get(UI_LOCAL_REGISTER_RW, 100, &value) == 1 && !value, "preview leaves old state effective");
    expect_true(wash_local_state_restore(&local_state_fixture, changes, 1) == 0, "apply committed RW");
    expect_true(ui_local_state_get(UI_LOCAL_REGISTER_RW, 100, &value) == 0 && value == 2, "committed setting effective");

}


int main(void)
{
    test_ui_crypto();
    test_ui_access_policy();
    test_ui_conditions();
    test_ui_input_conversion();
    test_ui_local_state();

    if(failures != 0) {
        fprintf(stderr, "%d test(s) failed\n", failures);
        return 1;
    }
    printf("all UI logic unit tests passed\n");
    return 0;
}
