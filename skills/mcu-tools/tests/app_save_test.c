#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "app/wash_app.h"
#include "app/wash_local_state_internal.h"
#include "security/wash_auth_session.h"
#include "security/wash_crypto.h"
#include "storage/wash_operation_log.h"
#include "sqlite3.h"

#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static uint64_t now_ms(void)
{
    struct timespec now; assert(!clock_gettime(CLOCK_MONOTONIC, &now));
    return (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
}
static void sleep_ms(unsigned ms)
{
    struct timespec delay = {(time_t)(ms / 1000U), (long)(ms % 1000U) * 1000000L};
    while(nanosleep(&delay, &delay) && errno == EINTR) {}
}
static wash_app_t *new_app(const char *database)
{
    wash_app_t *app = NULL;
    const wash_app_alarm_source_t source = {0, 1};
    assert(!setenv("WASH_DATABASE_FILE", database, 1));
    assert(!wash_app_start(&app, &source, 1));
    assert(app && !wash_app_storage_error(app));
    assert(wash_app_settings_version(app) == 1 && !wash_app_save_busy(app));
    return app;
}
static uint32_t value(wash_app_t *app, uint32_t reg, uint32_t address)
{
    uint32_t result = 0;
    (void)wash_local_state_get(wash_app_local_state(app), reg, address, &result);
    return result;
}
static void await_storage(wash_app_t *app, uint64_t ticket, wash_app_save_kind_t kind)
{
    uint64_t deadline = now_ms() + 5000;
    wash_save_state_t state;
    do {
        state = kind == WASH_APP_SAVE_SETTINGS ?
            wash_storage_settings_result(wash_app_storage(app), ticket, NULL) :
            wash_storage_password_result(wash_app_storage(app), ticket, NULL, NULL);
        if(state != WASH_SAVE_PENDING) break;
        sleep_ms(1);
    } while(now_ms() < deadline);
    assert(state == WASH_SAVE_OK || state == WASH_SAVE_FAILED);
}
static wash_app_save_result_t finish(wash_app_t *app, uint64_t ticket, wash_app_save_kind_t kind)
{
    await_storage(app, ticket, kind);
    wash_app_poll(app);
    wash_app_save_result_t result;
    assert(wash_app_take_save_result(app, ticket, &result) == 1);
    assert(result.ticket == ticket && result.kind == kind);
    assert(wash_app_take_save_result(app, ticket, &result) == -ENOENT);
    assert(!wash_app_save_busy(app));
    return result;
}
static void configure_passwords(const char *path)
{
    static const char *passwords[] = {"00123456", "23456789", "34567890", "45678901"};
    uint8_t salt[16] = {0}, hash[32];
    FILE *file = fopen(path, "w");
    assert(file && !chmod(path, 0600));
    assert(fputs("THP1,10000,00000000000000000000000000000000\n", file) >= 0);
    for(unsigned i = 0; i < 4; ++i) {
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)passwords[i], strlen(passwords[i]),
                                     salt, sizeof(salt), 10000, hash));
        assert(fprintf(file, "%u,", i + 1U) > 0);
        for(unsigned j = 0; j < sizeof(hash); ++j) assert(fprintf(file, "%02x", hash[j]) == 2);
        assert(fputc('\n', file) != EOF);
    }
    assert(!fclose(file));
    ui_crypto_secure_zero(hash, sizeof(hash));
}

static void state_instances(void)
{
    wash_local_state_t first = {0}, second = {0};
    wash_setting_t changes[WASH_SETTINGS_CAPACITY];
    uint32_t observed = 99;
    assert(!wash_local_state_set(&first, WASH_LOCAL_REGISTER_LW, 9, 7));
    assert(wash_local_state_get(&second, WASH_LOCAL_REGISTER_LW, 9, &observed) == 1 && !observed);
    assert(wash_local_state_set(&first, WASH_LOCAL_REGISTER_RW, 100, 2) == -1);
    wash_local_state_begin_preview(&first);
    assert(!wash_local_state_set(&first, WASH_LOCAL_REGISTER_RW, 100, 2));
    assert(!wash_local_state_set(&first, WASH_LOCAL_REGISTER_LW, 9, 4));
    assert(wash_local_state_end_preview(&first, changes) == 1);
    assert(changes[0].address == 100 && changes[0].value == 2);
    assert(wash_local_state_get(&first, WASH_LOCAL_REGISTER_RW, 100, &observed) == 1 && !observed);
    assert(!wash_local_state_get(&first, WASH_LOCAL_REGISTER_LW, 9, &observed) && observed == 7);
    assert(!wash_local_state_reserve(&first, changes, 1));
    assert(!wash_local_state_set(&first, WASH_LOCAL_REGISTER_SRW, 4, 8));
    wash_local_state_publish_reserved(&first, changes, 1);
    assert(!wash_local_state_get(&first, WASH_LOCAL_REGISTER_RW, 100, &observed) && observed == 2);
    assert(!wash_local_state_get(&first, WASH_LOCAL_REGISTER_SRW, 4, &observed) && observed == 8);
    assert(wash_local_state_set(&first, WASH_LOCAL_REGISTER_RW, 100, 3) == -1);
    assert(!wash_local_state_set(&first, WASH_LOCAL_REGISTER_RW, 100, 2));
    wash_local_state_reset(&second);
    assert(wash_local_state_copy_settings(&second, changes, WASH_SETTINGS_CAPACITY) == 0);
    puts("app save: independent local instances and staging preserve effective values");
}

static void settings_contract(void)
{
    wash_app_t *app = new_app(":memory:");
    wash_setting_t changes[] = {{100, 3}, {777, 1}};
    uint64_t ticket = 0, rejected = 0;
    wash_app_save_result_t result;
    wash_storage_test_block(wash_app_storage(app), 1);
    assert(!wash_app_submit_settings(app, changes, 2, 4100, 0, &ticket) && ticket);
    assert(wash_storage_test_wait_blocked(wash_app_storage(app), 1000));
    changes[0].value = 999; /* Storage and app both own the accepted value. */
    assert(wash_app_save_busy(app));
    assert(wash_app_take_save_result(app, ticket, &result) == 0);
    assert(wash_app_take_save_result(app, ticket + 1, &result) == -ENOENT);
    assert(wash_app_submit_password(app, "00765432", 4101, 0, &rejected) == EBUSY && !rejected);
    assert(wash_app_submit_settings(app, changes, 2, 4102, 0, &rejected) == EBUSY && !rejected);
    wash_app_poll(app);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 100) == 0 && wash_app_settings_version(app) == 1);
    assert(!wash_local_state_set(wash_app_local_state(app), WASH_LOCAL_REGISTER_LW, 777, 42));
    wash_storage_test_block(wash_app_storage(app), 0);
    await_storage(app, ticket, WASH_APP_SAVE_SETTINGS);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 100) == 0); /* Main-thread publication. */
    wash_app_poll(app);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 100) == 3);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 777) == 1);
    assert(value(app, WASH_LOCAL_REGISTER_LW, 777) == 42);
    assert(wash_app_settings_version(app) == 2);
    assert(wash_storage_settings_result(wash_app_storage(app), ticket, NULL) == WASH_SAVE_UNKNOWN);
    assert(wash_app_save_busy(app));
    assert(wash_app_submit_settings(app, changes, 2, 4102, 0, &rejected) == EBUSY);
    wash_app_poll(app);
    assert(wash_app_settings_version(app) == 2);
    assert(wash_app_take_save_result(app, ticket, &result) == 1);
    assert(result.ticket == ticket && result.operation_id == 4100 && result.kind == WASH_APP_SAVE_SETTINGS);
    assert(!result.error && result.version == 2);
    assert(wash_app_take_save_result(app, ticket, &result) == -ENOENT);
    wash_storage_test_fail(wash_app_storage(app), SQLITE_BUSY);
    assert(!wash_app_submit_settings(app, changes, 2, 4103, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_SETTINGS);
    assert(result.error == SQLITE_BUSY && result.version == 2 && result.operation_id == 4103);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 100) == 3 && wash_app_settings_version(app) == 2);
    wash_storage_test_fail(wash_app_storage(app), 0);
    assert(!wash_app_submit_settings(app, changes, 2, 4104, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_SETTINGS);
    assert(!result.error && result.version == 3 && value(app, WASH_LOCAL_REGISTER_RW, 100) == 999);
    wash_alarm_save_status_t status;
    wash_app_alarm_save_status(app, &status);
    assert(!status.error && !status.fatal);
    wash_app_stop(app, 2000);
    puts("app save: copied batch, publish-after-commit, once-only result and failure rollback");
}

static void capacity_and_versions(void)
{
    wash_app_t *app = new_app(":memory:");
    uint64_t ticket = 99;
    wash_setting_t setting = {100, 7}, duplicate[] = {{100, 7}, {100, 8}};
    assert(wash_app_submit_settings(app, duplicate, 2, 4200, 0, &ticket) == EINVAL && !ticket);
    assert(!wash_app_save_busy(app));
    uint64_t previous = wash_app_test_settings_version(app, UINT64_MAX);
    assert(wash_app_submit_settings(app, &setting, 1, 4201, 0, &ticket) == EOVERFLOW && !ticket);
    assert(wash_app_test_settings_version(app, previous) == UINT64_MAX);
    uint64_t counter = wash_app_test_credentials_counter(UINT64_MAX);
    assert(wash_app_submit_password(app, "00765432", 4202, 0, &ticket) == EOVERFLOW && !ticket);
    assert(wash_app_test_credentials_counter(counter) == UINT64_MAX);
    wash_local_state_t *state = wash_app_local_state(app);
    for(uint32_t i = 0; i < 127; ++i) assert(!wash_local_state_set(state, WASH_LOCAL_REGISTER_LW, i, i));
    wash_storage_test_block(wash_app_storage(app), 1);
    assert(!wash_app_submit_settings(app, &setting, 1, 4203, 0, &ticket));
    assert(wash_storage_test_wait_blocked(wash_app_storage(app), 1000));
    assert(wash_local_state_set(state, WASH_LOCAL_REGISTER_LW, 999, 1) == -1);
    assert(!wash_local_state_set(state, WASH_LOCAL_REGISTER_LW, 0, 99));
    wash_storage_test_block(wash_app_storage(app), 0);
    wash_app_save_result_t result = finish(app, ticket, WASH_APP_SAVE_SETTINGS);
    assert(!result.error && value(app, WASH_LOCAL_REGISTER_RW, 100) == 7);
    assert(value(app, WASH_LOCAL_REGISTER_LW, 0) == 99);
    setting.address = 101;
    assert(wash_app_submit_settings(app, &setting, 1, 4204, 0, &ticket) == ENOSPC && !ticket);
    assert(!wash_app_save_busy(app));
    wash_app_stop(app, 2000);

    app = new_app(":memory:"); state = wash_app_local_state(app);
    for(uint32_t i = 0; i < 127; ++i) assert(!wash_local_state_set(state, WASH_LOCAL_REGISTER_LW, i, i));
    wash_storage_test_fail(wash_app_storage(app), SQLITE_BUSY);
    assert(!wash_app_submit_settings(app, &setting, 1, 4205, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_SETTINGS);
    assert(result.error == SQLITE_BUSY && result.version == 1);
    assert(!wash_local_state_set(state, WASH_LOCAL_REGISTER_LW, 999, 1));
    assert(value(app, WASH_LOCAL_REGISTER_RW, setting.address) == 0);
    wash_app_stop(app, 2000);
    puts("app save: duplicate/capacity/version admission and reservation release");
}

static void password_contract(void)
{
    wash_app_t *app = new_app(":memory:");
    wash_auth_credentials_t before, after;
    assert(!wash_app_credentials_snapshot(app, &before));
    wash_storage_test_block(wash_app_storage(app), 1);
    char password[] = "00765432";
    uint64_t ticket;
    assert(!wash_app_submit_password(app, password, 4300, 0, &ticket));
    assert(wash_storage_test_wait_blocked(wash_app_storage(app), 1000));
    ui_crypto_secure_zero(password, sizeof(password));
    assert(!wash_app_credentials_snapshot(app, &after) && !memcmp(&before, &after, sizeof(before)));
    wash_storage_test_block(wash_app_storage(app), 0);
    wash_app_save_result_t result = finish(app, ticket, WASH_APP_SAVE_PASSWORD);
    assert(!result.error && result.version > before.revision && result.operation_id == 4300);
    assert(!wash_app_credentials_snapshot(app, &after));
    assert(after.revision == result.version && wash_password_matches("00765432", &after.lock_password));
    before = after;
    wash_storage_test_fail(wash_app_storage(app), SQLITE_BUSY);
    assert(!wash_app_submit_password(app, "00765433", 4301, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_PASSWORD);
    assert(result.error == SQLITE_BUSY && result.version == before.revision);
    assert(!wash_app_credentials_snapshot(app, &after) && !memcmp(&before, &after, sizeof(before)));
    wash_storage_test_fail(wash_app_storage(app), 0);
    assert(!wash_app_submit_password(app, "23456789", 4302, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_PASSWORD);
    assert(result.error == WASH_PASSWORD_CONFLICT && result.version == before.revision);
    assert(!wash_app_credentials_snapshot(app, &after) && !memcmp(&before, &after, sizeof(before)));
    wash_storage_test_random_fail(wash_app_storage(app), 1);
    assert(!wash_app_submit_password(app, "00765433", 4303, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_PASSWORD);
    assert(result.error == WASH_PASSWORD_RANDOM_FAILED && result.version == before.revision);
    assert(!wash_app_credentials_snapshot(app, &after) && !memcmp(&before, &after, sizeof(before)));
    wash_storage_test_random_fail(wash_app_storage(app), 0);
    assert(wash_app_submit_password(app, "not digits", 4304, 0, &ticket) == EINVAL && !ticket);

    wash_auth_session_t session;
    wash_auth_session_init(&session, wash_app_auth(app));
    assert(!wash_auth_session_set_credentials(&session, &before));
    wash_auth_worker_test_delay(wash_app_auth(app), 700);
    assert(!wash_auth_session_submit(&session, "00765432", 1, 1, 1, 0));
    assert(wash_auth_worker_test_wait_blocked(wash_app_auth(app), 1000));
    assert(!wash_app_submit_password(app, "00765433", 4305, 0, &ticket));
    result = finish(app, ticket, WASH_APP_SAVE_PASSWORD);
    assert(!result.error && result.version > before.revision);
    assert(!wash_app_credentials_snapshot(app, &after));
    assert(!wash_auth_session_set_credentials(&session, &after));
    assert(wash_auth_worker_test_wait_ready(wash_app_auth(app), 5000));
    wash_auth_session_event_t event = wash_auth_session_poll(&session, 1000, 1, 1);
    assert(event.kind == WASH_AUTH_EVENT_STALE && !wash_auth_session_level(&session, 1000));
    ui_crypto_secure_zero(&before, sizeof(before));
    ui_crypto_secure_zero(&after, sizeof(after));
    ui_crypto_secure_zero(&session, sizeof(session));
    wash_app_stop(app, 2000);
    puts("app save: credential publication, failed save preservation and stale auth result");
}

static void *release_storage(void *storage)
{ sleep_ms(150); wash_storage_test_block(storage, 0); return NULL; }

static void accepted_save_outlives_app(const char *database)
{
    wash_app_t *app = new_app(database);
    wash_setting_t setting = {44, 55};
    uint64_t ticket;
    assert(!wash_app_submit_settings(app, &setting, 1, 4400, 0, &ticket));
    assert(wash_app_stop_checked(app, 2000) == 0); /* No UI take is needed. */
    app = new_app(database);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 44) == 55);
    setting.value = 66;
    wash_storage_test_block(wash_app_storage(app), 1);
    assert(!wash_app_submit_settings(app, &setting, 1, 4401, 0, &ticket));
    assert(wash_storage_test_wait_blocked(wash_app_storage(app), 1000));
    pthread_t release;
    assert(!pthread_create(&release, NULL, release_storage, wash_app_storage(app)));
    uint64_t started = now_ms();
    assert(wash_app_stop_checked(app, 20) == ETIMEDOUT);
    assert(now_ms() - started < 100);
    assert(!pthread_join(release, NULL));
    uint64_t deadline = now_ms() + 5000;
    while((wash_storage_test_live_workers() || wash_auth_worker_test_live_workers()) && now_ms() < deadline)
        sleep_ms(1);
    assert(!wash_storage_test_live_workers() && !wash_auth_worker_test_live_workers());
    app = new_app(database);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 44) == 66);
    wash_storage_test_fail(wash_app_storage(app), SQLITE_BUSY);
    setting.value = 77;
    assert(!wash_app_submit_settings(app, &setting, 1, 4402, 0, &ticket));
    assert(wash_app_stop_checked(app, 2000) == SQLITE_BUSY);
    app = new_app(database);
    assert(value(app, WASH_LOCAL_REGISTER_RW, 44) == 66);
    wash_app_stop(app, 2000);
    puts("app save: accepted save survives view absence and bounded app destruction");
}

int main(void)
{
    char directory[] = "/tmp/wash-app-save-test-XXXXXX", database[512], configuration[512];
    assert(mkdtemp(directory));
    snprintf(database, sizeof(database), "%s/wash.db", directory);
    snprintf(configuration, sizeof(configuration), "%s/passwords", directory);
    configure_passwords(configuration);
    assert(!setenv("WASH_PASSWORD_HASH_FILE", configuration, 1));
    assert(!setenv("WASH_ALARM_HISTORY_FILE", "", 1));
    assert(!setenv("WASH_LOCAL_STATE_FILE", "", 1));
    assert(!wash_operation_log_start(""));
    assert(!wash_app_save_busy(NULL));
    wash_app_poll(NULL);
    wash_app_save_result_t result;
    assert(wash_app_take_save_result(NULL, 1, &result) == -EINVAL);
    state_instances();
    settings_contract();
    capacity_and_versions();
    password_contract();
    accepted_save_outlives_app(database);
    assert(!wash_storage_test_live_workers() && !wash_auth_worker_test_live_workers());
    assert(!wash_operation_log_stop(2000));
    assert(!unlink(database) && !unlink(configuration) && !rmdir(directory));
    puts("app save tests passed");
    return 0;
}
