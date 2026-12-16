#define _POSIX_C_SOURCE 200809L
#include "storage/wash_storage.h"
#include "storage/wash_operation_log.h"
#include "sqlite3.h"
#include <assert.h>
#include <stdio.h>
#include <time.h>

static void pause_ms(unsigned ms)
{
    struct timespec t = {ms / 1000, (long)(ms % 1000) * 1000000L};
    nanosleep(&t, NULL);
}
static wash_save_state_t wait_save(wash_storage_t *s, uint64_t id, int password)
{
    for(unsigned i = 0; i < 500; ++i) {
        wash_save_state_t state = password ? wash_storage_password_result(s, id, NULL, NULL) :
            wash_storage_settings_result(s, id, NULL);
        if(state != WASH_SAVE_PENDING) return state;
        pause_ms(10);
    }
    assert(!"storage result timeout"); return WASH_SAVE_UNKNOWN;
}
int main(int argc, char **argv)
{
    assert(argc == 2);
    wash_storage_t *s = NULL;
    wash_storage_snapshot_t initial;
    wash_operation_log_status_t status;
    uint64_t id, rejected;
    wash_setting_t values[] = {{100, 2}, {101, 9}};
    wash_password_authority_t authority = {0}; authority.iterations = 10000;
    assert(!wash_operation_log_start(argv[1]));
    assert(!wash_storage_start(&s, ":memory:", "", "", 64, &initial));
    wash_storage_test_block(s, 1);
    assert(!wash_storage_submit_settings_for_operation(s, values, 2, 600, 0, &id));
    assert(wash_storage_test_wait_blocked(s, 1000));
    wash_operation_log_status(&status);
    assert(status.accepted == 0); /* Admission is not a completed save. */
    assert(wash_storage_submit_settings_for_operation(s, values, 2, 601, 1, &rejected) == SQLITE_BUSY);
    assert(rejected == 0);
    wash_storage_test_block(s, 0);
    assert(wait_save(s, id, 0) == WASH_SAVE_OK);
    wash_storage_ack_settings(s, id);
    wash_storage_test_fail(s, SQLITE_READONLY);
    assert(!wash_storage_submit_settings_for_operation(s, values, 2, 602, 1, &id));
    assert(wait_save(s, id, 0) == WASH_SAVE_FAILED);
    wash_storage_ack_settings(s, id);
    wash_storage_test_fail(s, 0);
    assert(wash_storage_submit_password_for_operation(s, "secret-invalid", &authority, 603, 1, &id) == SQLITE_MISUSE);
    assert(!wash_storage_submit_password_for_operation(s, "87654321", &authority, 604, 1, &id));
    assert(wait_save(s, id, 1) == WASH_SAVE_OK);
    wash_storage_ack_password(s, id);
    wash_storage_test_fail(s, SQLITE_READONLY);
    assert(!wash_storage_submit_password_for_operation(s, "76543210", &authority, 605, 0, &id));
    assert(wait_save(s, id, 1) == WASH_SAVE_FAILED);
    wash_storage_ack_password(s, id);
    wash_storage_test_fail(s, 0);
    wash_alarm_t alarm = {1, 0, 1, 100, 0};
    assert(!wash_storage_submit_alarms(s, &alarm, 1, &id));
    assert(!wash_storage_stop(s, 2000));
    assert(!wash_operation_log_stop(2000));
    /* Append after restarting both services; no startup/import/alarm events. */
    assert(!wash_operation_log_start(argv[1]));
    assert(!wash_storage_start(&s, ":memory:", "", "", 64, &initial));
    assert(!wash_storage_submit_settings_for_operation(s, values, 1, 606, 1, &id));
    assert(wait_save(s, id, 0) == WASH_SAVE_OK);
    wash_storage_ack_settings(s, id);
    assert(!wash_storage_stop(s, 2000));
    assert(!wash_operation_log_stop(2000));
    puts("storage operation log fixture passed");
    return 0;
}
