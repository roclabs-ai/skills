#include "app/wash_app.h"
#include "app/wash_local_state_internal.h"
#include "business/wash_ops.h"
#include "storage/wash_operation_log.h"
#include "sqlite3.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define RW_INPUT "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|681a726b-370b-42a0-b6c4-ef64ab2fdd76|input"

static int failures;
static void expect(int cond, const char *name)
{
    if(cond) return;
    fprintf(stderr, "FAIL %s\n", name);
    ++failures;
}

static uint64_t now_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
}

static void sleep_ms(unsigned ms)
{
    struct timespec delay = {(time_t)(ms / 1000U), (long)(ms % 1000U) * 1000000L};
    while(nanosleep(&delay, &delay) && errno == EINTR) {}
}

static int wait_saved(wash_ops_t *ops, wash_app_t *app, uint64_t version)
{
    uint64_t deadline = now_ms() + 5000;
    do {
        wash_ops_poll(ops, (uint32_t)now_ms());
        if(!wash_app_save_busy(app) && wash_app_settings_version(app) != version) return 1;
        sleep_ms(2);
    } while(now_ms() < deadline);
    return !wash_app_save_busy(app) && wash_app_settings_version(app) != version;
}

static int database_value(const char *path)
{
    sqlite3 *db = NULL;
    sqlite3_stmt *statement = NULL;
    int value = -1;
    if(sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY, NULL) == SQLITE_OK &&
       sqlite3_prepare_v2(db, "SELECT value FROM settings WHERE address=100", -1,
                          &statement, NULL) == SQLITE_OK && sqlite3_step(statement) == SQLITE_ROW)
        value = sqlite3_column_int(statement, 0);
    sqlite3_finalize(statement);
    sqlite3_close(db);
    return value;
}

static void check_save_log(const char *path, uint64_t local_scope, uint64_t remote_id)
{
    FILE *stream = fopen(path, "r");
    char line[4096], local_match[80], remote_match[80];
    int local_found = 0, remote_found = 0;
    snprintf(local_match, sizeof(local_match), "\"operation_id\":%llu,", (unsigned long long)local_scope);
    snprintf(remote_match, sizeof(remote_match), "\"operation_id\":%llu,", (unsigned long long)remote_id);
    expect(stream != NULL, "open real-save operation log");
    if(stream == NULL) return;
    while(fgets(line, sizeof(line), stream)) {
        if(strstr(line, local_match) && strstr(line, "\"source\":\"ui\"") &&
           strstr(line, "\"result\":\"saved\"")) local_found++;
        if(strstr(line, remote_match) && strstr(line, "\"source\":\"remote\"") &&
           strstr(line, "\"result\":\"saved\"")) remote_found++;
    }
    fclose(stream);
    expect(local_found == 1, "real SQLite save preserves one local UI scope log");
    expect(remote_found == 1, "real SQLite save logs the remote origin after disconnect");
}

int main(void)
{
    char dir[] = "/tmp/wash-ops-save-XXXXXX";
    char database[128], log_path[128];
    wash_app_t *app = NULL;
    wash_ops_t *ops = NULL;
    wash_caller_t caller;
    wash_ops_receipt_t receipt;
    const wash_app_alarm_source_t source = {-1, 1};
    uint64_t version, local_scope = wash_operation_log_next_id(), remote_id = 0, epoch = 0;
    const char *reason = NULL;
    uint32_t value = 0;
    if(!mkdtemp(dir)) return 1;
    snprintf(database, sizeof(database), "%s/wash.db", dir);
    snprintf(log_path, sizeof(log_path), "%s/operations.jsonl", dir);
    expect(wash_operation_log_start(log_path) == 0, "start isolated real-save log");
    if(setenv("WASH_DATABASE_FILE", database, 1) != 0) return 1;
    if(wash_app_start(&app, &source, 1) != 0 || wash_app_storage_error(app)) {
        fprintf(stderr, "FAIL app start\n");
        return 1;
    }
    expect(wash_ops_create(&ops, app, NULL) == 0, "ops create");
    memset(&caller, 0, sizeof(caller));
    caller.level = 4;
    caller.operation_scope_id = local_scope;
    caller.boot_id = wash_ops_boot_id(ops);
    version = wash_app_settings_version(app);
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 1, 3, &receipt) == WASH_OPS_OK, "first save accepted");
    expect(receipt.step_count == 1 && receipt.steps[0].state == 0 &&
           receipt.steps[0].value == 3, "save exposes pending local step");
    expect(wash_app_save_busy(app), "save slot occupied before anyone queries");
    /* No query. The runtime must take the result itself. */
    expect(wait_saved(ops, app, version), "save finishes with no query");
    expect(wash_ops_query_ref(ops, receipt.ref, caller.level, &receipt) == WASH_OPS_OK &&
           receipt.terminal == 1 && receipt.step_count == 1 &&
           receipt.steps[0].state == 1, "query exposes confirmed save step");
    expect(!wash_app_save_busy(app), "save slot released");
    expect(wash_local_state_get(wash_app_local_state(app), WASH_LOCAL_REGISTER_RW, 100U, &value) == 0 &&
           value == 3U, "saved value is live");
    version = wash_app_settings_version(app);
    caller.operation_scope_id = wash_operation_log_next_id();
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 1, 4, &receipt) == WASH_OPS_OK, "next save accepted");
    expect(wait_saved(ops, app, version), "second save finishes");
    value = 0;
    expect(wash_local_state_get(wash_app_local_state(app), WASH_LOCAL_REGISTER_RW, 100U, &value) == 0 &&
           value == 4U, "second value replaced the first");
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 1, 99, &receipt) == WASH_OPS_RANGE, "out of range is rejected");
    value = 0;
    expect(wash_local_state_get(wash_app_local_state(app), WASH_LOCAL_REGISTER_RW, 100U, &value) == 0 &&
           value == 4U, "rejected save leaves the live value");
    version = wash_app_settings_version(app);
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 0, 0, &receipt) == WASH_OPS_DENIED &&
           strcmp(receipt.reason, "value_required") == 0 && !wash_app_save_busy(app),
           "missing local value rejects before starting a save");
    expect(database_value(database) == 4 && wash_app_settings_version(app) == version,
           "missing value preserves real SQLite value and version");
    caller.remote = 1;
    caller.connection_id = 7;
    caller.request_seq = 1;
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
           "acquire remote control for real save");
    caller.control_epoch = epoch;
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 0, 0, &receipt) == WASH_OPS_DENIED &&
           strcmp(receipt.reason, "value_required") == 0 && database_value(database) == 4,
           "missing remote value also preserves SQLite");
    wash_storage_test_block(wash_app_storage(app), 1);
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 1, 5, &receipt) == WASH_OPS_OK, "save accepted before disconnect");
    expect(wash_storage_test_wait_blocked(wash_app_storage(app), 1000),
           "remote SQLite save is still blocked before disconnect");
    remote_id = receipt.internal_id;
    expect(remote_id != local_scope, "remote save id differs from the UI scope");
    wash_ops_connection_lost(ops, 7, (uint32_t)now_ms());
    expect(wash_app_save_busy(app), "disconnected save remains owned by the runtime");
    wash_storage_test_block(wash_app_storage(app), 0);
    expect(wait_saved(ops, app, version), "disconnect does not cancel an accepted save");
    expect(database_value(database) == 5, "remote save commits despite the lost connection");
    caller = (wash_caller_t){0};
    caller.level = 4;
    caller.operation_scope_id = wash_operation_log_next_id();
    version = wash_app_settings_version(app);
    expect(wash_ops_submit(ops, &caller, RW_INPUT, 1, 6, &receipt) == WASH_OPS_OK, "next save after disconnect");
    expect(wait_saved(ops, app, version), "next local save finishes");
    wash_ops_destroy(ops);
    wash_app_stop(app, 2000);
    expect(wash_operation_log_stop(2000) == 0, "flush real-save log");
    check_save_log(log_path, local_scope, remote_id);
    if(failures) {
        fprintf(stderr, "%d real-save checks failed\n", failures);
        return 1;
    }
    printf("business save checks passed\n");
    return 0;
}
