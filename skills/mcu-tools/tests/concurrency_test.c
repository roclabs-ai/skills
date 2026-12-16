#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "security/wash_auth_worker.h"
#include "security/wash_crypto.h"
#include "storage/wash_storage.h"
#include "storage/wash_operation_log.h"
#include "protocol/modbus_worker.h"

#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static uint64_t monotonic_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
}

static void sleep_ms(unsigned milliseconds)
{
    struct timespec delay = {(time_t)(milliseconds / 1000U),
                             (long)(milliseconds % 1000U) * 1000000L};
    while(nanosleep(&delay, &delay) != 0 && errno == EINTR) {}
}

static wash_auth_credentials_t fixture_credentials(void)
{
    wash_auth_credentials_t credentials = {0};
    static const char *passwords[] = {"00123456", "23456789", "34567890", "45678901"};
    credentials.revision = 42;
    credentials.iterations = WASH_AUTH_MIN_ITERATIONS;
    memset(credentials.salt, 17, sizeof(credentials.salt));
    for(unsigned i = 0; i < WASH_AUTH_LEVEL_COUNT; ++i)
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)passwords[i], strlen(passwords[i]),
            credentials.salt, sizeof(credentials.salt), credentials.iterations, credentials.hashes[i]));
    return credentials;
}

static void wait_online(mb_worker_t *worker)
{
    uint64_t deadline = monotonic_ms() + 3000;
    while(mb_worker_link_state(worker) != MB_LINK_ONLINE && monotonic_ms() < deadline) sleep_ms(5);
    assert(mb_worker_link_state(worker) == MB_LINK_ONLINE);
}

static void completed_mock_write(mb_worker_t *worker, int value, uint64_t operation_id)
{
    mb_request_origin_t origin = {MB_SOURCE_UI, operation_id};
    uint64_t id = 0;
    assert(mb_worker_request_write(worker, MB_COIL_65, value, 1, origin, &id) == MB_OK && id);
    uint64_t deadline = monotonic_ms() + 3000;
    mb_request_result_t result = {0};
    do {
        assert(mb_worker_query_request(worker, id, &origin, &result) == MB_OK);
        if(result.state == MB_REQUEST_COMPLETED) break;
        sleep_ms(5);
    } while(monotonic_ms() < deadline);
    assert(result.state == MB_REQUEST_COMPLETED);
    assert(result.audit.valid && result.audit.sent && result.audit.result == MB_OK);
    assert(result.audit.point_id == MB_COIL_65 && result.audit.new_value == value);
    assert(result.origin.operation_id == operation_id);
}

static void completed_settings(wash_storage_t *storage, uint64_t id)
{
    uint64_t deadline = monotonic_ms() + 3000;
    int error = 0;
    wash_save_state_t state;
    do {
        state = wash_storage_settings_result(storage, id, &error);
        if(state != WASH_SAVE_PENDING) break;
        sleep_ms(5);
    } while(monotonic_ms() < deadline);
    assert(state == WASH_SAVE_OK && !error);
    wash_storage_ack_settings(storage, id);
}

static void completed_auth(wash_auth_worker_t *auth, uint64_t id, uint64_t revision)
{
    wash_auth_result_t result;
    assert(wash_auth_worker_test_wait_ready(auth, 3000));
    assert(!wash_auth_worker_take_result(auth, &result));
    assert(result.request_id == id && result.credentials_revision == revision);
    assert(result.matched_level == 2 && !result.error);
}

static void blocked_storage_does_not_block_auth_or_modbus(wash_storage_t *storage,
    wash_auth_worker_t *auth, mb_worker_t *modbus, const wash_auth_credentials_t *credentials)
{
    wash_setting_t setting = {100, 3};
    uint64_t save_id, auth_id;
    wash_storage_test_block(storage, 1);
    assert(!wash_storage_submit_settings(storage, &setting, 1, &save_id));
    assert(wash_storage_test_wait_blocked(storage, 1000));
    assert(wash_storage_settings_result(storage, save_id, NULL) == WASH_SAVE_PENDING);

    /* Leave SQLite blocked until BOTH independent workers return terminal
     * success, proving neither worker depends on the storage executor. */
    assert(!wash_auth_worker_submit(auth, credentials, "23456789", &auth_id));
    completed_auth(auth, auth_id, credentials->revision);
    assert(wash_storage_settings_result(storage, save_id, NULL) == WASH_SAVE_PENDING);
    completed_mock_write(modbus, 1, 101);
    assert(wash_storage_settings_result(storage, save_id, NULL) == WASH_SAVE_PENDING);

    wash_storage_test_block(storage, 0);
    completed_settings(storage, save_id);
}

static void blocked_auth_does_not_block_storage_or_modbus(wash_storage_t *storage,
    wash_auth_worker_t *auth, mb_worker_t *modbus, const wash_auth_credentials_t *credentials)
{
    uint64_t auth_id, save_id;
    wash_auth_result_t result;
    wash_auth_worker_test_block(auth, 1);
    assert(!wash_auth_worker_submit(auth, credentials, "23456789", &auth_id));
    assert(wash_auth_worker_test_wait_blocked(auth, 1000));
    assert(wash_auth_worker_take_result(auth, &result) == EAGAIN);

    wash_setting_t settings[] = {{100, 4}, {101, 99}};
    assert(!wash_storage_submit_settings(storage, settings, 2, &save_id));
    completed_settings(storage, save_id);
    assert(wash_auth_worker_take_result(auth, &result) == EAGAIN);
    completed_mock_write(modbus, 0, 102);
    assert(wash_auth_worker_take_result(auth, &result) == EAGAIN);

    wash_auth_worker_test_block(auth, 0);
    completed_auth(auth, auth_id, credentials->revision);
}

int main(void)
{
    char directory[] = "/tmp/wash-concurrency-test-XXXXXX", database[512];
    assert(mkdtemp(directory));
    snprintf(database, sizeof(database), "%s/wash.db", directory);
    wash_storage_t *storage = NULL;
    wash_auth_worker_t *auth = NULL;
    mb_worker_t *modbus = NULL;
    wash_storage_snapshot_t initial;
    wash_auth_credentials_t credentials = fixture_credentials();
    assert(!wash_operation_log_start(""));
    assert(!wash_storage_start(&storage, database, "", "", 4, &initial));
    assert(initial.settings_count == 0);
    assert(!wash_auth_worker_start(&auth));
    mb_worker_config_t config;
    mb_worker_config_defaults(&config);
    config.client.device = "mock-concurrency-fixture";
    assert(mb_worker_start(&modbus, &config) == MB_OK);
    wait_online(modbus);

    blocked_storage_does_not_block_auth_or_modbus(storage, auth, modbus, &credentials);
    blocked_auth_does_not_block_storage_or_modbus(storage, auth, modbus, &credentials);

    assert(mb_worker_wait_idle(modbus, 2000) == MB_OK);
    mb_worker_stop(modbus);
    assert(!wash_auth_worker_stop(auth, 2000));
    assert(wash_auth_worker_test_live_workers() == 0);
    assert(!wash_storage_stop(storage, 2000));
    /* Reopen the isolated database to distinguish committed writes from a
     * merely accepted or in-memory result during the blocked-auth scenario. */
    assert(!wash_storage_start(&storage, database, "", "", 4, &initial));
    assert(initial.settings_count == 2);
    assert(initial.settings[0].address == 100 && initial.settings[0].value == 4);
    assert(initial.settings[1].address == 101 && initial.settings[1].value == 99);
    assert(!wash_storage_stop(storage, 2000));
    assert(!wash_operation_log_stop(2000));
    ui_crypto_secure_zero(&credentials, sizeof(credentials));
    ui_crypto_secure_zero(&initial, sizeof(initial));
    assert(!unlink(database));
    assert(!rmdir(directory));
    puts("storage/auth/mock Modbus concurrency tests passed");
    return 0;
}
