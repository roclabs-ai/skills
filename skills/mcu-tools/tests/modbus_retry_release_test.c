#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "protocol/modbus_worker.h"

typedef struct {
    mb_worker_t *worker;
    mb_client_t *client;
    uint64_t cursor, barrier;
    uint32_t failures;
} retry_fixture_t;

static uint64_t retry_now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000U + (uint64_t)t.tv_nsec / 1000000U;
}

static void retry_pause(void)
{
    struct timespec t = {0, 1000000L};
    nanosleep(&t, NULL);
}

static int retry_start(retry_fixture_t *f, int alarm)
{
    mb_worker_config_t config;
    mb_snapshot_t snapshot;
    uint64_t end = retry_now() + 2000U;
    memset(f, 0, sizeof(*f));
    mb_worker_config_defaults(&config);
    /* Isolate a logical read. Real PTY tests retain the wire timeout/retries. */
    config.fast_period_ms = config.normal_period_ms = config.slow_period_ms = 60000U;
    config.alarm_period_ms = alarm ? (uint32_t)alarm : 60000U;
    config.stale_after_ms = 60000U;
    if(mb_worker_start(&f->worker, &config) != MB_OK) return 0;
    f->client = mb_worker_client(f->worker);
    while(retry_now() < end) {
        mb_worker_get_snapshot(f->worker, &snapshot);
        if(snapshot.quality[MB_HR_309] == MB_QUALITY_GOOD) return 1;
        retry_pause();
    }
    return 0;
}

static void retry_cleanup(retry_fixture_t *f)
{
    if(f->worker == NULL) return;
    if(f->barrier != 0U) mb_client_mock_release_blocked(f->client, f->barrier);
    mb_worker_stop(f->worker);
    f->worker = NULL;
}

static int retry_edge(retry_fixture_t *f, int on, uint64_t *id)
{
    return mb_worker_request_write_edge(f->worker, MB_COIL_65, on, 1,
                                        MB_ORIGIN_UI, id) == MB_OK;
}

static int retry_press(retry_fixture_t *f, uint64_t *id)
{
    return retry_edge(f, 1, id) && mb_worker_wait_idle(f->worker, 1000U) == MB_OK;
}

static int retry_begin(retry_fixture_t *f, int point, uint8_t fc, int pdu, int count)
{
    mb_snapshot_t snapshot;
    int16_t selected = (int16_t)point;
    if(mb_client_mock_trace_cursor(f->client, &f->cursor) != MB_OK ||
       mb_client_mock_block_next(f->client, f->cursor, fc, pdu, count, &f->barrier) != MB_OK)
        return 0;
    if(point >= 0 && mb_worker_set_subscription(f->worker, &selected, 1U, 0U) != MB_OK) return 0;
    if(mb_client_mock_wait_blocked(f->client, f->barrier, 2000U) != MB_OK) return 0;
    mb_worker_get_snapshot(f->worker, &snapshot);
    f->failures = snapshot.failure_count;
    return 1;
}

static int retry_handoff(retry_fixture_t *f, uint8_t fc, int pdu, int count)
{
    uint64_t next;
    if(mb_client_mock_release_and_block_next(f->client, f->barrier, fc, pdu, count, &next) != MB_OK)
        return 0;
    f->barrier = next;
    return mb_client_mock_wait_blocked(f->client, next, 2000U) == MB_OK;
}

static int retry_release(retry_fixture_t *f)
{
    int rc = mb_client_mock_release_blocked(f->client, f->barrier);
    if(rc == MB_OK) f->barrier = 0U;
    return rc == MB_OK;
}

static int retry_failed(retry_fixture_t *f, uint32_t expected)
{
    uint64_t end = retry_now() + 2000U;
    mb_snapshot_t snapshot;
    do {
        mb_worker_get_snapshot(f->worker, &snapshot);
        if(snapshot.failure_count >= expected) return snapshot.failure_count == expected;
        retry_pause();
    } while(retry_now() < end);
    return 0;
}

static size_t retry_trace(retry_fixture_t *f, mb_mock_transaction_t *trace)
{
    size_t count = 0U;
    if(mb_client_mock_trace_copy_after(f->client, f->cursor, trace, 64U, &count) != MB_OK)
        return 0U;
    return count;
}

#define CHECK(condition) do { if(!(condition)) { \
    fprintf(stderr, "retry-release %s:%d: %s\n", name, __LINE__, #condition); \
    failed = 1; goto done; } } while(0)

static int retry_repeated_case(const char *name, int point, uint8_t fc, int pdu, int count)
{
    retry_fixture_t f;
    mb_snapshot_t snapshot;
    mb_request_result_t result;
    mb_mock_transaction_t trace[64];
    uint64_t on1 = 0U, off1 = 0U, on2 = 0U, off2 = 0U;
    size_t i, total, selected = 0U, reads = 0U;
    const uint8_t expected[] = {0, 5, 0, 5, 5, 0};
    int failed = 0;
    CHECK(retry_start(&f, point < 0 ? 100 : 0));
    CHECK(retry_press(&f, &on1));
    CHECK(retry_begin(&f, point, fc, pdu, count));
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(retry_edge(&f, 0, &off1));
    CHECK(retry_handoff(&f, 5U, 64, 1));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 1U && snapshot.failure_count == f.failures);
    CHECK(retry_handoff(&f, fc, pdu, count));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 0U && snapshot.failure_count == f.failures);
    CHECK(mb_worker_query_request(f.worker, off1, NULL, &result) == MB_OK &&
          result.state == MB_REQUEST_COMPLETED && result.audit.press_request_id == on1);
    CHECK(retry_edge(&f, 1, &on2) && retry_edge(&f, 0, &off2));
    CHECK(retry_handoff(&f, 5U, 64, 1)); /* second read returned; paired ON runs first */
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 1U && snapshot.failure_count == f.failures);
    CHECK(retry_handoff(&f, 5U, 64, 1));
    CHECK(mb_worker_query_request(f.worker, on2, NULL, &result) == MB_OK &&
          result.state == MB_REQUEST_COMPLETED && result.audit.new_value == 1);
    CHECK(retry_handoff(&f, fc, pdu, count));
    CHECK(mb_worker_query_request(f.worker, off2, NULL, &result) == MB_OK &&
          result.state == MB_REQUEST_COMPLETED && result.audit.press_request_id == on2 &&
          result.audit.new_value == 0 && result.audit.result == MB_OK);
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 0U && snapshot.failure_count == f.failures);
    if(point < 0) CHECK(retry_handoff(&f, 3U, 260, 16)); /* next alarm cycle, after final block */
    else CHECK(retry_release(&f));
    CHECK(retry_failed(&f, f.failures + 1U));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 1U);
    total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) {
        int is_read = trace[i].fc == fc && trace[i].pdu_addr == pdu;
        if(is_read || (trace[i].fc == 5U && trace[i].pdu_addr == 64)) {
            CHECK(selected < sizeof(expected));
            CHECK((is_read ? 0U : trace[i].fc) == expected[selected++]);
            CHECK(trace[i].completed && trace[i].result == (is_read ? MB_ERR_TIMEOUT : MB_OK));
            if(is_read) reads++;
        }
        /* A paused final alarm block cannot advance to a new alarm cycle. */
        if(point < 0 && selected > 0U && selected < sizeof(expected))
            CHECK(!(trace[i].fc == 3U && trace[i].pdu_addr == 260));
    }
    CHECK(selected == sizeof(expected) && reads == 3U);
    printf("ok: %s R1/OFF/R2/ON/OFF/R3; attempts=3 logical_failure=1 final_consecutive=1\n", name);
done:
    retry_cleanup(&f);
    return failed;
}

static int retry_ordinary_case(void)
{
    const char *name = "ordinary-write-does-not-preempt-retry";
    retry_fixture_t f;
    mb_snapshot_t snapshot;
    mb_mock_transaction_t trace[64];
    size_t total, i, reads = 0U;
    uint64_t id;
    int failed = 0;
    CHECK(retry_start(&f, 0));
    CHECK(retry_begin(&f, MB_HR_258, 3U, 257, 1));
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(mb_worker_request_write(f.worker, MB_HR_18, 24, 1, MB_ORIGIN_UI, &id) == MB_OK);
    CHECK(retry_handoff(&f, 6U, 17, 1));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 3U && snapshot.failure_count == f.failures + 1U);
    total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) if(trace[i].fc == 3U && trace[i].pdu_addr == 257) reads++;
    CHECK(reads == 3U && total == 4U && trace[3].fc == 6U);
    puts("ok: ordinary write keeps R1/R2/R3/write order; original retry budget unchanged");
done:
    retry_cleanup(&f);
    return failed;
}

static int retry_subscription_case(void)
{
    const char *name = "subscription-cancels-suspended-read";
    retry_fixture_t f;
    mb_snapshot_t snapshot;
    mb_mock_transaction_t trace[64];
    int16_t next = MB_HR_257;
    uint64_t on, off;
    size_t i, total, old_reads = 0U, new_reads = 0U;
    int failed = 0;
    CHECK(retry_start(&f, 0) && retry_press(&f, &on));
    CHECK(retry_begin(&f, MB_HR_258, 3U, 257, 1));
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(retry_edge(&f, 0, &off) && retry_handoff(&f, 5U, 64, 1));
    CHECK(mb_worker_set_subscription(f.worker, &next, 1U, 0U) == MB_OK);
    CHECK(retry_handoff(&f, 3U, 256, 1));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.failure_count == f.failures && snapshot.consecutive_failures == 0U);
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(retry_release(&f) && retry_failed(&f, f.failures + 1U));
    total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) if(trace[i].fc == 3U) {
        if(trace[i].pdu_addr == 257) old_reads++;
        if(trace[i].pdu_addr == 256) new_reads++;
    }
    CHECK(old_reads == 1U && new_reads == 3U);
    puts("ok: subscription discards old continuation; old_attempts=1 new_attempts=3 logical_failure=1");
done:
    retry_cleanup(&f);
    return failed;
}

static int retry_offline_case(void)
{
    const char *name = "offline-discards-suspended-read";
    retry_fixture_t f;
    mb_snapshot_t snapshot;
    mb_mock_transaction_t trace[64];
    uint64_t on, off, id;
    size_t i, total, reads = 0U;
    int failed = 0;
    CHECK(retry_start(&f, 0) && retry_press(&f, &on));
    mb_client_mock_set_timeout(f.client, 1);
    for(i = 0U; i < 8U; ++i) {
        CHECK(mb_worker_request_write(f.worker, MB_HR_18, 24, 1, MB_ORIGIN_UI, &id) == MB_OK);
        CHECK(mb_worker_wait_idle(f.worker, 1000U) == MB_OK);
    }
    CHECK(retry_begin(&f, MB_HR_258, 3U, 257, 1));
    CHECK(retry_edge(&f, 0, &off) && retry_handoff(&f, 5U, 64, 1));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.consecutive_failures == 9U && snapshot.failure_count == f.failures);
    CHECK(retry_handoff(&f, 3U, 260, 16));
    mb_worker_get_snapshot(f.worker, &snapshot);
    CHECK(snapshot.link == MB_LINK_DISCONNECTED && snapshot.consecutive_failures == 10U &&
          snapshot.failure_count == f.failures + 1U);
    total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) if(trace[i].fc == 3U && trace[i].pdu_addr == 257) reads++;
    CHECK(reads == 1U);
    mb_client_mock_set_timeout(f.client, 0);
    CHECK(retry_handoff(&f, 3U, 257, 1));
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(retry_release(&f) && retry_failed(&f, f.failures + 2U));
    reads = 0U; total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) if(trace[i].fc == 3U && trace[i].pdu_addr == 257) reads++;
    CHECK(reads == 4U);
    puts("ok: offline finalizes suspended logical failure once; probe recovers; next read has three attempts");
done:
    retry_cleanup(&f);
    return failed;
}

static int retry_reconnect_case(void)
{
    const char *name = "descriptor-reconnect-discards-suspended-read";
    retry_fixture_t f;
    mb_snapshot_t before, after;
    mb_mock_transaction_t trace[64];
    uint64_t on, off;
    size_t i, total, reads = 0U;
    int failed = 0;
    CHECK(retry_start(&f, 0) && retry_press(&f, &on));
    CHECK(retry_begin(&f, MB_HR_258, 3U, 257, 1));
    mb_client_mock_set_transient_read_failures(f.client, 1U, MB_ERR_TIMEOUT);
    CHECK(retry_edge(&f, 0, &off) && retry_handoff(&f, 5U, 64, 1));
    mb_worker_get_snapshot(f.worker, &before);
    CHECK(before.consecutive_failures == 1U && before.failure_count == f.failures);
    /* Descriptor loss occurs during the held OFF transaction, below the ten
     * failure offline threshold. Reopening still invalidates the old cursor. */
    mb_client_mock_set_online(f.client, 0);
    CHECK(retry_handoff(&f, 3U, 257, 1));
    mb_worker_get_snapshot(f.worker, &after);
    CHECK(after.reconnect_count == before.reconnect_count + 1U &&
          after.failure_count == f.failures + 1U);
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(retry_release(&f) && retry_failed(&f, f.failures + 2U));
    total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) if(trace[i].fc == 3U && trace[i].pdu_addr == 257) reads++;
    CHECK(reads == 4U);
    puts("ok: descriptor reconnect discards old attempt budget; old=1 new=3 logical_failures=2");
done:
    retry_cleanup(&f);
    return failed;
}

static int retry_completed_alarm_switch_case(void)
{
    const char *name = "completed-alarm-then-subscription-switch";
    retry_fixture_t f;
    mb_snapshot_t before, after;
    mb_mock_transaction_t trace[64];
    int16_t selected = MB_HR_258;
    size_t i, total;
    int after_last_alarm = 0, saw_page = 0, failed = 0;
    CHECK(retry_start(&f, 1000));
    CHECK(retry_begin(&f, -1, 3U, 308, 3));
    mb_worker_get_snapshot(f.worker, &before);
    CHECK(mb_worker_set_subscription(f.worker, &selected, 1U, 0U) == MB_OK);
    CHECK(retry_handoff(&f, 3U, 257, 1));
    mb_worker_get_snapshot(f.worker, &after);
    CHECK(after.success_count == before.success_count + 1U &&
          after.failure_count == before.failure_count);
    total = retry_trace(&f, trace);
    for(i = 0U; i < total; ++i) {
        if(trace[i].fc == 3U && trace[i].pdu_addr == 308) {
            CHECK(trace[i].completed && trace[i].result == MB_OK);
            after_last_alarm = 1;
        }
        if(after_last_alarm) CHECK(!(trace[i].fc == 3U && trace[i].pdu_addr == 260));
        if(trace[i].fc == 3U && trace[i].pdu_addr == 257) saw_page = 1;
    }
    CHECK(after_last_alarm && saw_page);
    puts("ok: completed alarm cycle commits its deadline before adopting a changed page");
done:
    retry_cleanup(&f);
    return failed;
}

typedef struct { mb_worker_t *worker; atomic_int done; } retry_stop_t;
static void *retry_stop_main(void *data)
{
    retry_stop_t *stop = data;
    mb_worker_stop(stop->worker);
    atomic_store(&stop->done, 1);
    return NULL;
}

static int retry_stop_case(void)
{
    const char *name = "stop-discards-suspended-read";
    retry_fixture_t f;
    retry_stop_t stop;
    pthread_t thread;
    uint64_t on, off, end, next;
    int failed = 0;
    CHECK(retry_start(&f, 0) && retry_press(&f, &on));
    CHECK(retry_begin(&f, MB_HR_258, 3U, 257, 1));
    mb_client_mock_set_transient_read_failures(f.client, 3U, MB_ERR_TIMEOUT);
    CHECK(retry_edge(&f, 0, &off) && retry_handoff(&f, 5U, 64, 1));
    stop.worker = f.worker; atomic_init(&stop.done, 0);
    CHECK(pthread_create(&thread, NULL, retry_stop_main, &stop) == 0);
    end = retry_now() + 1000U;
    while(mb_worker_test_running(f.worker) && retry_now() < end) retry_pause();
    if(mb_worker_test_running(f.worker)) {
        fputs("stop did not close admission\n", stderr); _Exit(1);
    }
    /* Any resumed read would block at the new barrier and fail this bounded
     * stop test. Correct exit only finishes the already in-flight OFF. */
    if(mb_client_mock_release_and_block_next(f.client, f.barrier, 3U, 257, 1, &next) != MB_OK)
        _Exit(1);
    end = retry_now() + 1000U;
    while(!atomic_load(&stop.done) && retry_now() < end) retry_pause();
    if(!atomic_load(&stop.done)) {
        fputs("stop resumed a suspended read\n", stderr); _Exit(1);
    }
    pthread_join(thread, NULL);
    f.worker = NULL;
    puts("ok: stop finishes in-flight OFF without resuming suspended read");
done:
    retry_cleanup(&f);
    return failed;
}

int test_modbus_retry_release(void)
{
    int failures = 0;
    failures += retry_repeated_case("register-repeated-yield", MB_HR_258, 3U, 257, 1);
    failures += retry_repeated_case("coil-repeated-yield", MB_COIL_201, 1U, 200, 1);
    failures += retry_repeated_case("alarm-last-block-repeated-yield", -1, 3U, 308, 3);
    failures += retry_ordinary_case();
    failures += retry_subscription_case();
    failures += retry_offline_case();
    failures += retry_reconnect_case();
    failures += retry_completed_alarm_switch_case();
    failures += retry_stop_case();
    return failures;
}
