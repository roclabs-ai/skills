#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "app/wash_app.h"
#include "security/wash_auth_session.h"
#include "security/wash_crypto.h"
#include "storage/wash_operation_log.h"
#include "security/wash_credentials.h"
#include "sqlite3.h"

#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

/* Isolated sources are injected, so this fixture links no generated UI metadata. */
static const wash_app_alarm_source_t alarm_sources[] = {{0, 1}, {1, 1}, {2, 1}, {3, 1}};
static int start_app(wash_app_t **out)
{
    return wash_app_start(out, alarm_sources, sizeof(alarm_sources) / sizeof(alarm_sources[0]));
}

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

static void wait_save(wash_app_t *app, uint64_t id, wash_app_save_kind_t kind)
{
    uint64_t deadline = monotonic_ms() + 5000;
    wash_app_save_result_t result;
    int rc;
    do {
        wash_app_poll(app);
        rc = wash_app_take_save_result(app, id, &result);
        if(rc) break;
        sleep_ms(5);
    } while(monotonic_ms() < deadline);
    assert(rc == 1 && !result.error && result.kind == kind && result.ticket == id);
}

static void save_password(wash_app_t *app)
{
    uint64_t id = 0;
    assert(!wash_app_submit_password(app, "00765432", 0, 0, &id));
    wait_save(app, id, WASH_APP_SAVE_PASSWORD);
}

static void check_auth(wash_app_t *app, const char *password, int level)
{
    wash_auth_credentials_t credentials;
    wash_auth_result_t result;
    uint64_t id;
    assert(!wash_app_credentials_snapshot(app, &credentials));
    assert(!wash_auth_worker_submit(wash_app_auth(app), &credentials, password, &id));
    assert(wash_auth_worker_test_wait_ready(wash_app_auth(app), 5000));
    assert(!wash_auth_worker_take_result(wash_app_auth(app), &result));
    assert(result.request_id == id && !result.error && result.matched_level == level);
    ui_crypto_secure_zero(&credentials, sizeof(credentials));
}

static void normal_and_restore(void)
{
    wash_app_t *app = NULL;
    size_t count = 99;
    assert(!start_app(&app));
    assert(app && !wash_app_storage_error(app));
    assert(wash_app_storage(app) && wash_app_alarm_history(app, NULL, NULL) && wash_app_auth(app));
    assert(wash_app_local_state(app));
    count = wash_local_state_copy_settings(wash_app_local_state(app), NULL, 0);
    assert(count == 0);
    const wash_alarm_t *history = wash_app_alarm_history(app, &count, NULL);
    assert(history && count == 0);
    assert(wash_app_alarm_state(app, 0) == WASH_ALARM_UNKNOWN);
    wash_auth_credentials_t before, committed, restored;
    wash_password_authority_t authority_before, authority_after;
    assert(!wash_app_credentials_snapshot(app, &before));
    assert(before.revision && !before.lock_override);
    wash_auth_credentials_t observed;
    assert(!wash_app_credentials_snapshot(app, &observed));
    assert(before.revision == observed.revision);
    assert(!wash_app_password_authority(app, &authority_before));
    assert(authority_before.iterations == before.iterations);
    assert(!memcmp(authority_before.salt, before.salt, sizeof(authority_before.salt)));
    assert(!memcmp(authority_before.hashes, &before.hashes[1], sizeof(authority_before.hashes)));
    uint64_t rejected_id = 99;
    assert(wash_app_submit_password(app, "invalid", 0, 0, &rejected_id) == EINVAL && !rejected_id);
    assert(!wash_app_credentials_snapshot(app, &committed));
    assert(!memcmp(&before, &committed, sizeof(before)));
    check_auth(app, "00123456", 1);
    wash_setting_t settings[] = {{100, 3}, {777, 1}};
    uint64_t id;
    assert(!wash_app_submit_settings(app, settings, 2, 0, 0, &id));
    wait_save(app, id, WASH_APP_SAVE_SETTINGS);
    mb_snapshot_t snapshot = {0};
    for(unsigned i = 0; i < 4; ++i) snapshot.quality[i] = MB_QUALITY_GOOD;
    snapshot.values[0] = 1;
    assert(wash_app_update_alarms(app, &snapshot, 1767225600) == 1);
    history = wash_app_alarm_history(app, &count, NULL);
    assert(count == 1 && history[0].active);
    wash_alarm_save_status_t alarm_status;
    wash_storage_alarm_status(wash_app_storage(app), &alarm_status);
    assert(alarm_status.requested == 1); /* App submitted the history change once. */
    save_password(app);
    assert(!wash_app_credentials_snapshot(app, &committed));
    assert(committed.revision > before.revision && committed.lock_override);
    assert(!wash_app_credentials_snapshot(app, &observed));
    assert(committed.revision == observed.revision);
    assert(wash_password_matches("00765432", &committed.lock_password));
    int level = 0;
    assert(!wash_auth_check_password(&committed, "00765432", &level) && level == 1);
    assert(!wash_app_password_authority(app, &authority_after));
    assert(!memcmp(&authority_before, &authority_after, sizeof(authority_before)));
    check_auth(app, "00765432", 1);
    wash_app_stop(app, 2000);
    assert(wash_auth_worker_test_live_workers() == 0);

    assert(!start_app(&app));
    assert(app && !wash_app_storage_error(app));
    assert(!wash_app_credentials_snapshot(app, &restored));
    assert(restored.revision > committed.revision && restored.lock_override);
    assert(!memcmp(&restored.lock_password, &committed.lock_password, sizeof(restored.lock_password)));
    assert(!wash_app_password_authority(app, &authority_after));
    assert(!memcmp(&authority_before, &authority_after, sizeof(authority_before)));
    wash_setting_t loaded[WASH_SETTINGS_CAPACITY];
    count = wash_local_state_copy_settings(wash_app_local_state(app), loaded, WASH_SETTINGS_CAPACITY);
    assert(count == 2 && loaded[0].address == 100 && loaded[0].value == 3);
    assert(loaded[1].address == 777 && loaded[1].value == 1);
    history = wash_app_alarm_history(app, &count, NULL);
    assert(count == 1 && history[0].active && history[0].occurred_at == 1767225600);
    assert(wash_app_alarm_state(app, 0) == WASH_ALARM_UNKNOWN);
    check_auth(app, "00765432", 1);
    check_auth(app, "00123456", 0);
    check_auth(app, "23456789", 2);
    /* Parsing another credential source cannot replace the active app snapshot
     * or the privileged credentials used when checking a new lock password. */
    wash_auth_credentials_t decoded;
    assert(!wash_credentials_load("", &decoded) && decoded.revision == 0);
    ui_crypto_secure_zero(&decoded, sizeof(decoded));
    assert(!wash_app_credentials_snapshot(app, &before));
    assert(!memcmp(&before, &restored, sizeof(restored)));
    assert(!wash_app_password_authority(app, &authority_after));
    assert(!memcmp(&authority_before, &authority_after, sizeof(authority_before)));
    check_auth(app, "23456789", 2);
    wash_app_stop(app, 2000);
    assert(wash_auth_worker_test_live_workers() == 0);
    ui_crypto_secure_zero(&observed, sizeof(observed));
    ui_crypto_secure_zero(&before, sizeof(before));
    ui_crypto_secure_zero(&committed, sizeof(committed));
    ui_crypto_secure_zero(&restored, sizeof(restored));
    ui_crypto_secure_zero(&authority_before, sizeof(authority_before));
    ui_crypto_secure_zero(&authority_after, sizeof(authority_after));
}

static void alarm_snapshot_contract(const char *database)
{
    wash_app_alarm_source_t sources[] = {{0, 1}, {1, 0}, {-1, 1}, {MB_POINT_COUNT, 1}};
    wash_app_t *app = NULL;
    assert(wash_app_start(&app, NULL, 4) != 0 && !app);
    assert(wash_app_start(&app, sources, 0) != 0 && !app);
    assert(wash_app_start(&app, sources, (size_t)UINT16_MAX + 1) != 0 && !app);
    assert(!setenv("WASH_DATABASE_FILE", ":memory:", 1));
    assert(!wash_app_start(&app, sources, 4) && !wash_app_storage_error(app));
    sources[0].point_id = -1; /* App must own its copy after start. */
    mb_snapshot_t snapshot = {0};
    snapshot.quality[0] = snapshot.quality[1] = MB_QUALITY_GOOD;
    snapshot.values[1] = 1;
    wash_app_alarm_source_t source = {0, 1};
    assert(wash_app_alarm_raw(NULL, &snapshot) == WASH_ALARM_RAW_UNKNOWN);
    assert(wash_app_alarm_raw(&source, NULL) == WASH_ALARM_RAW_UNKNOWN);
    assert(wash_app_alarm_raw(&sources[2], &snapshot) == WASH_ALARM_RAW_UNKNOWN);
    assert(wash_app_alarm_raw(&sources[3], &snapshot) == WASH_ALARM_RAW_UNKNOWN);
    assert(wash_app_update_alarms(NULL, &snapshot, 0) == -EINVAL);
    assert(wash_app_update_alarms(app, NULL, 0) == -EINVAL);
    assert(wash_app_update_alarms(app, &snapshot, 0) == 0);
    assert(wash_app_alarm_state(app, 0) == WASH_ALARM_NORMAL);
    assert(wash_app_alarm_state(app, 1) == WASH_ALARM_NORMAL);
    assert(wash_app_alarm_state(app, 2) == WASH_ALARM_UNKNOWN);
    assert(wash_app_alarm_state(app, 3) == WASH_ALARM_UNKNOWN);
    size_t count;
    uint64_t version;
    const wash_alarm_t *history = wash_app_alarm_history(app, &count, &version);
    assert(history && count == 0 && version == 1);
    snapshot.values[0] = 0xA5000001U; /* Original low-16-bit comparison. */
    assert(wash_app_alarm_raw(&source, &snapshot) == WASH_ALARM_RAW_TRIGGERED);
    /* One second before 2020 in UTC+8 is an unknown event date. Link-wide
     * flags stay zero: the per-point quality alone determines usability. */
    assert(wash_app_update_alarms(app, &snapshot, 1577807999) == 1);
    history = wash_app_alarm_history(app, &count, &version);
    assert(count == 1 && version == 2 && history[0].active && !history[0].occurred_at);
    wash_alarm_save_status_t status;
    wash_storage_alarm_status(wash_app_storage(app), &status);
    assert(status.requested == 1);
    assert(wash_app_update_alarms(app, &snapshot, 1767225600) == 0);
    snapshot.quality[0] = MB_QUALITY_STALE;
    assert(wash_app_alarm_raw(&source, &snapshot) == WASH_ALARM_RAW_UNKNOWN);
    assert(wash_app_update_alarms(app, &snapshot, 1767225600) == 0);
    history = wash_app_alarm_history(app, &count, &version);
    assert(count == 1 && version == 2 && history[0].active && !history[0].restored_at);
    assert(wash_app_alarm_state(app, 0) == WASH_ALARM_UNKNOWN);
    wash_storage_alarm_status(wash_app_storage(app), &status);
    assert(status.requested == 1); /* Quality changes never fabricate persistence. */
    snapshot.quality[0] = MB_QUALITY_GOOD;
    snapshot.values[0] = 0;
    assert(wash_app_update_alarms(app, &snapshot, 1577808000) == 1);
    history = wash_app_alarm_history(app, &count, &version);
    assert(count == 1 && version == 3 && !history[0].active);
    assert(history[0].restored_at == 1577808000);
    assert(wash_app_alarm_state(app, 0) == WASH_ALARM_NORMAL);
    snapshot.values[0] = 1;
    assert(wash_app_update_alarms(app, &snapshot, 1767225600) == 1);
    history = wash_app_alarm_history(app, &count, &version);
    assert(count == 2 && version == 4 && history[0].occurred_at == 1767225600);
    snapshot.values[0] = 0;
    assert(wash_app_update_alarms(app, &snapshot, INT64_MAX) == 1);
    history = wash_app_alarm_history(app, &count, &version);
    assert(count == 2 && version == 5 && !history[0].active && !history[0].restored_at);
    wash_storage_alarm_status(wash_app_storage(app), &status);
    assert(status.requested == 4);
    wash_app_stop(app, 2000);
    assert(!setenv("WASH_DATABASE_FILE", database, 1));
    assert(wash_auth_worker_test_live_workers() == 0);
}

static void unavailable_database(const char *directory, const char *database)
{
    wash_app_t *app = NULL;
    char unavailable[512];
    snprintf(unavailable, sizeof(unavailable), "%s/missing-parent/wash.db", directory);
    assert(!setenv("WASH_DATABASE_FILE", unavailable, 1));
    assert(!start_app(&app));
    assert(app && wash_app_storage_error(app));
    assert(!wash_app_storage(app) && !wash_app_alarm_history(app, NULL, NULL) && !wash_app_auth(app));
    wash_auth_credentials_t credentials;
    wash_password_authority_t authority;
    assert(wash_app_credentials_snapshot(app, &credentials) == ENODEV);
    assert(!credentials.revision);
    assert(wash_app_password_authority(app, &authority) == ENODEV);
    assert(!authority.iterations);
    assert(wash_local_state_copy_settings(wash_app_local_state(app), NULL, 0) == 0);
    wash_app_stop(app, 2000);
    assert(wash_auth_worker_test_live_workers() == 0);
    assert(!setenv("WASH_DATABASE_FILE", database, 1));
}

static void failed_configuration(const char *directory, const char *configuration)
{
    char path[512];
    snprintf(path, sizeof(path), "%s/invalid-passwords", directory);
    FILE *file = fopen(path, "w"); assert(file && !chmod(path, 0600));
    assert(fputs("invalid fixture\n", file) >= 0 && !fclose(file));
    assert(!setenv("WASH_PASSWORD_HASH_FILE", path, 1));
    wash_app_t *app = NULL;
    assert(start_app(&app) != 0 && app == NULL);
    assert(wash_auth_worker_test_live_workers() == 0);
    assert(!unlink(path));
    assert(!setenv("WASH_PASSWORD_HASH_FILE", configuration, 1));
}

static void unavailable_auth(void)
{
    wash_app_t *app = NULL;
    wash_auth_worker_test_fail_start(EAGAIN);
    assert(!start_app(&app));
    wash_auth_worker_test_fail_start(0);
    assert(app && !wash_app_storage_error(app));
    assert(wash_app_storage(app) && wash_app_alarm_history(app, NULL, NULL) && !wash_app_auth(app));
    wash_auth_session_t session;
    wash_auth_session_init(&session, wash_app_auth(app));
    assert(wash_auth_session_submit(&session, "23456789", 2, 1, 1, 0) == ENODEV);
    assert(wash_auth_session_level(&session, 0) == 0);
    wash_setting_t setting = {100, 4};
    uint64_t id;
    assert(!wash_app_submit_settings(app, &setting, 1, 0, 0, &id));
    wait_save(app, id, WASH_APP_SAVE_SETTINGS);
    wash_app_stop(app, 2000);
    assert(wash_auth_worker_test_live_workers() == 0);
}

static void repeated_lifecycle(void)
{
    for(unsigned i = 0; i < 4; ++i) {
        wash_app_t *app = NULL;
        assert(!start_app(&app));
        assert(app && !wash_app_storage_error(app) && wash_app_auth(app));
        assert(wash_auth_worker_test_live_workers() == 1);
        wash_setting_t settings[WASH_SETTINGS_CAPACITY];
        size_t count = wash_local_state_copy_settings(wash_app_local_state(app), settings, WASH_SETTINGS_CAPACITY);
        assert(count == 2 && settings[0].value == 4);
        wash_app_stop(app, 2000);
        assert(wash_auth_worker_test_live_workers() == 0);
    }
}

static void bounded_shutdown(void)
{
    wash_app_t *app = NULL;
    assert(!start_app(&app));
    wash_auth_worker_t *worker = wash_app_auth(app);
    wash_auth_credentials_t credentials;
    uint64_t id;
    assert(!wash_app_credentials_snapshot(app, &credentials));
    wash_auth_worker_test_delay(worker, 600);
    assert(!wash_auth_worker_submit(worker, &credentials, "23456789", &id));
    assert(wash_auth_worker_test_wait_blocked(worker, 500));
    /* A retryable alarm save consumes the storage shutdown budget. A running
     * verifier must not receive the same budget again after that deadline. */
    wash_storage_test_fail(wash_app_storage(app), SQLITE_BUSY);
    wash_alarm_t alarm = {2, 1, 1, 54321, 0};
    assert(!wash_storage_submit_alarms(wash_app_storage(app), &alarm, 1, NULL));
    uint64_t start = monotonic_ms();
    wash_app_stop(app, 200);
    assert(monotonic_ms() - start < 350);
    uint64_t deadline = monotonic_ms() + 5000;
    while(wash_auth_worker_test_live_workers() && monotonic_ms() < deadline) sleep_ms(10);
    assert(wash_auth_worker_test_live_workers() == 0);
    ui_crypto_secure_zero(&credentials, sizeof(credentials));
}

static void late_startup_keeps_maintenance(const char *directory, const char *database)
{
    char delayed_database[512];
    snprintf(delayed_database, sizeof(delayed_database), "%s/delayed.db", directory);
    assert(!setenv("WASH_DATABASE_FILE", delayed_database, 1));
    wash_app_t *app = NULL;
    /* Schema creation/fsync belongs outside the short ready-signal deadline;
     * the delayed worker below still opens and owns a real SQLite handle. */
    assert(!start_app(&app) && !wash_app_storage_error(app));
    wash_app_stop(app, 2000);
    assert(!wash_storage_test_live_workers() && !wash_auth_worker_test_live_workers());
    app = NULL;
    wash_storage_test_next_publish_delay(200);
    uint64_t start = monotonic_ms();
    assert(!wash_app_test_start_with_timeout(&app, alarm_sources,
        sizeof(alarm_sources) / sizeof(alarm_sources[0]), 50));
    assert(monotonic_ms() - start < 150);
    assert(app && wash_app_storage_error(app) == WASH_STORAGE_INIT_TIMEOUT);
    assert(!wash_app_storage(app) && !wash_app_auth(app));
    assert(!wash_app_alarm_history(app, NULL, NULL));
    assert(wash_storage_test_publish_waiters() == 1);
    assert(wash_storage_test_live_workers() == 1 && !wash_auth_worker_test_live_workers());
    assert(!access(delayed_database, F_OK)); /* Initialization really succeeded. */
    wash_setting_t setting = {100, 99};
    uint64_t ticket = 99;
    assert(wash_app_submit_settings(app, &setting, 1, 1, 0, &ticket) == ENODEV && !ticket);
    assert(wash_app_submit_password(app, "00765432", 2, 0, &ticket) == ENODEV && !ticket);
    wash_auth_credentials_t credentials;
    assert(wash_app_credentials_snapshot(app, &credentials) == ENODEV && !credentials.revision);
    uint64_t deadline = monotonic_ms() + 5000;
    while(wash_storage_test_live_workers() && monotonic_ms() < deadline) sleep_ms(5);
    assert(!wash_storage_test_live_workers() && !wash_storage_test_publish_waiters());
    wash_app_poll(app);
    assert(wash_app_storage_error(app) == WASH_STORAGE_INIT_TIMEOUT);
    assert(!wash_app_storage(app) && !wash_app_auth(app) && !wash_auth_worker_test_live_workers());
    assert(wash_app_submit_settings(app, &setting, 1, 3, 0, &ticket) == ENODEV && !ticket);
    wash_app_stop(app, 2000);
    /* Recovery requires an explicit new app; a late worker cannot re-enable it. */
    assert(!start_app(&app) && !wash_app_storage_error(app));
    assert(wash_app_storage(app) && wash_app_auth(app));
    assert(!wash_app_submit_settings(app, &setting, 1, 4, 0, &ticket));
    wait_save(app, ticket, WASH_APP_SAVE_SETTINGS);
    wash_app_stop(app, 2000);
    assert(!wash_storage_test_live_workers() && !wash_auth_worker_test_live_workers());
    assert(!unlink(delayed_database));
    assert(!setenv("WASH_DATABASE_FILE", database, 1));
    puts("app lifecycle: timed-out startup remains in maintenance after late initialization cleanup");
}

int main(void)
{
    char directory[] = "/tmp/wash-app-test-XXXXXX", database[512], configuration[512];
    assert(mkdtemp(directory));
    snprintf(database, sizeof(database), "%s/wash.db", directory);
    snprintf(configuration, sizeof(configuration), "%s/passwords", directory);
    configure_passwords(configuration);
    assert(!setenv("WASH_DATABASE_FILE", database, 1));
    assert(!setenv("WASH_PASSWORD_HASH_FILE", configuration, 1));
    assert(!setenv("WASH_ALARM_HISTORY_FILE", "", 1));
    assert(!setenv("WASH_LOCAL_STATE_FILE", "", 1));
    assert(!wash_operation_log_start(""));
    assert(start_app(NULL) != 0);
    wash_app_stop(NULL, 2000);
    assert(!wash_app_local_state(NULL));
    normal_and_restore();
    alarm_snapshot_contract(database);
    unavailable_database(directory, database);
    failed_configuration(directory, configuration);
    unavailable_auth();
    repeated_lifecycle();
    bounded_shutdown();
    late_startup_keeps_maintenance(directory, database);
    assert(!wash_operation_log_stop(2000));
    assert(!unlink(database));
    assert(!unlink(configuration));
    assert(!rmdir(directory));
    puts("app lifecycle tests passed");
    return 0;
}
