#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "storage/wash_storage.h"
#include "platform/wash_cond.h"
#include "sqlite3.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static void sleep_ms(unsigned ms)
{
    struct timespec delay = {(time_t)(ms / 1000U), (long)(ms % 1000U) * 1000000L};
    nanosleep(&delay, NULL);
}

static void all_reclaimed(void)
{
    uint64_t deadline = wash_monotonic_ms() + 3000U;
    while(wash_storage_test_live_workers() && wash_monotonic_ms() < deadline) sleep_ms(2);
    assert(wash_storage_test_live_workers() == 0);
}

static void bounded(uint64_t started, unsigned lower, unsigned upper)
{
    uint64_t elapsed = wash_monotonic_ms() - started;
    assert(elapsed >= lower && elapsed < upper);
}

int main(void)
{
    char directory[] = "/tmp/wash-storage-start-XXXXXX", database[512];
    assert(mkdtemp(directory));
    snprintf(database, sizeof(database), "%s/state.db", directory);
    wash_storage_snapshot_t *initial = malloc(sizeof(*initial));
    wash_storage_snapshot_t *unchanged = malloc(sizeof(*unchanged));
    assert(initial && unchanged);
    memset(initial, 0xA5, sizeof(*initial));
    memcpy(unchanged, initial, sizeof(*initial));
    wash_storage_t *storage = (wash_storage_t *)1;
    uint64_t started = wash_monotonic_ms();
    assert(wash_storage_start_with_timeout(&storage, database, "", "", 4, initial, 0) == WASH_STORAGE_INIT_TIMEOUT);
    assert(!storage && !memcmp(initial, unchanged, sizeof(*initial)));
    bounded(started, 0, 100);
    assert(wash_storage_test_live_workers() == 0);

    wash_storage_test_next_start(220, 0, 0);
    started = wash_monotonic_ms();
    assert(wash_storage_start_with_timeout(&storage, database, "", "", 4, initial, 35) == WASH_STORAGE_INIT_TIMEOUT);
    bounded(started, 25, 200);
    assert(!storage && !memcmp(initial, unchanged, sizeof(*initial)));
    assert(wash_storage_test_live_workers() == 1);
    /* The worker cannot retain caller output memory after a timeout. ASan
     * also checks this path when the dedicated fixture is sanitizer-built. */
    memset(initial, 0xCC, sizeof(*initial));
    free(initial);
    initial = NULL;
    all_reclaimed();
    assert(access(database, F_OK) != 0); /* No late initialization after cancellation. */

    /* Here initialization succeeds and owns a live SQLite handle and snapshot
     * before the caller times out. Only publishing the ready signal is slow. */
    initial = malloc(sizeof(*initial));
    assert(initial);
    /* Create the schema before the short publication deadline. Slow CI disks
     * must not turn this into a different test of unfinished initialization. */
    assert(!wash_storage_start(&storage, database, "", "", 4, initial));
    assert(!wash_storage_stop(storage, 1000));
    all_reclaimed();
    memcpy(initial, unchanged, sizeof(*initial));
    wash_storage_test_next_publish_delay(250);
    started = wash_monotonic_ms();
    assert(wash_storage_start_with_timeout(&storage, database, "", "", 4, initial, 60) == WASH_STORAGE_INIT_TIMEOUT);
    bounded(started, 45, 220);
    assert(!storage && !memcmp(initial, unchanged, sizeof(*initial)));
    assert(wash_storage_test_publish_waiters() == 1 && wash_storage_test_live_workers() == 1);
    assert(access(database, F_OK) == 0); /* This late worker has touched the DB. */
    free(initial);
    initial = NULL;
    all_reclaimed();
    assert(wash_storage_test_publish_waiters() == 0);

    initial = malloc(sizeof(*initial));
    assert(initial);
    assert(!wash_storage_start(&storage, database, "", "", 4, initial));
    assert(!wash_storage_stop(storage, 1000));
    all_reclaimed();
    memset(initial, 0xA5, sizeof(*initial));
    wash_storage_test_next_start(0, SQLITE_SCHEMA, 220);
    started = wash_monotonic_ms();
    assert(wash_storage_start_with_timeout(&storage, ":memory:", "", "", 4, initial, 45) == SQLITE_SCHEMA);
    bounded(started, 30, 200);
    assert(!storage && !memcmp(initial, unchanged, sizeof(*initial)));
    assert(wash_storage_test_live_workers() == 1);
    all_reclaimed();

    /* Slow cleanup also consumes the stop caller's original budget. */
    wash_storage_test_next_start(0, 0, 220);
    assert(!wash_storage_start(&storage, database, "", "", 4, initial));
    assert(initial->settings_count == 0 && initial->alarm_count == 0);
    started = wash_monotonic_ms();
    assert(wash_storage_stop(storage, 35) == SQLITE_BUSY);
    storage = NULL;
    bounded(started, 25, 200);
    all_reclaimed();

    /* SQLite BUSY is an observed database error, not startup wait expiry. */
    sqlite3 *locked = NULL;
    assert(sqlite3_open(database, &locked) == SQLITE_OK);
    assert(sqlite3_exec(locked, "BEGIN EXCLUSIVE", NULL, NULL, NULL) == SQLITE_OK);
    assert(wash_storage_start_with_timeout(&storage, database, "", "", 4, initial, 1000) == SQLITE_BUSY);
    assert(!storage);
    assert(sqlite3_exec(locked, "ROLLBACK", NULL, NULL, NULL) == SQLITE_OK);
    assert(sqlite3_close(locked) == SQLITE_OK);
    all_reclaimed();

    for(unsigned i = 0; i < 8; ++i) {
        wash_storage_test_next_start(80, 0, 0);
        assert(wash_storage_start_with_timeout(&storage, ":memory:", "", "", 4, initial, 10) == WASH_STORAGE_INIT_TIMEOUT);
        assert(!storage);
    }
    all_reclaimed();
    /* Fault configuration is one-shot, including after abandoned startup. */
    assert(!wash_storage_start(&storage, database, "", "", 4, initial));
    assert(!wash_storage_stop(storage, 1000));
    all_reclaimed();
    free(initial);
    free(unchanged);
    assert(!unlink(database));
    assert(!rmdir(directory));
    puts("storage bounded startup, failure cleanup and late-owner reclamation passed");
    return 0;
}
