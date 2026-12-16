#define _POSIX_C_SOURCE 200809L
#include "storage/wash_operation_log.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static uint64_t now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000U + (uint64_t)t.tv_nsec / 1000000U;
}
static void pause_ms(unsigned ms)
{
    struct timespec t = {(time_t)(ms / 1000U), (long)(ms % 1000U) * 1000000L};
    nanosleep(&t, NULL);
}
static wash_operation_event_t event(const char *name)
{
    wash_operation_event_t e;
    memset(&e, 0, sizeof(e));
    e.operation_id = wash_operation_log_next_id();
    e.request_id = 42; e.parent_request_id = 41;
    snprintf(e.category, sizeof(e.category), "modbus");
    snprintf(e.name, sizeof(e.name), "%s", name);
    strcpy(e.target, "0X51"); strcpy(e.phase, "release");
    strcpy(e.result, "write_ack"); strcpy(e.source, "touch");
    return e;
}
static void submit(const char *name)
{
    wash_operation_event_t e = event(name);
    assert(wash_operation_log_submit(&e) == 0);
}
static wash_operation_log_status_t status(void)
{
    wash_operation_log_status_t s;
    wash_operation_log_status(&s);
    return s;
}
static void written(uint64_t wanted)
{
    uint64_t deadline = now_ms() + 5000U;
    while(status().written < wanted && now_ms() < deadline) pause_ms(5U);
    assert(status().written == wanted);
}
static void failed(int error)
{
    uint64_t deadline = now_ms() + 4000U;
    while(status().error != error && now_ms() < deadline) pause_ms(5U);
    assert(status().error == error);
}
static void path(char *out, const char *directory, const char *name)
{
    assert(snprintf(out, 1024, "%s/%s", directory, name) < 1024);
}
static unsigned lines(const char *filename)
{
    FILE *file = fopen(filename, "rb");
    unsigned count = 0;
    int c;
    assert(file);
    while((c = fgetc(file)) != EOF) if(c == '\n') ++count;
    assert(fclose(file) == 0);
    return count;
}

static void basic(const char *directory)
{
    char file[1024];
    struct stat st;
    wash_operation_event_t e = event("顶刷\"旋转\\\n");
    uint64_t first = e.operation_id;
    assert(first > 0U);
    assert(wash_operation_log_submit(&e) == ENODEV);
    assert(wash_operation_log_start("") == 0);
    assert(wash_operation_log_submit(&e) == 0 && status().accepted == 0);
    assert(wash_operation_log_stop(20) == 0);
    path(file, directory, "basic.jsonl");
    assert(wash_operation_log_start(file) == 0);
    e.has_value = 1; e.value = -12;
    e.has_operation_result = 1; e.operation_error = -3;
    assert(wash_operation_log_submit(&e) == 0);
    memset(e.name, 'x', sizeof(e.name)); /* Producer storage is not retained. */
    e = event("no-value"); e.value = 87654321;
    assert(wash_operation_log_submit(&e) == 0);
    assert(status().queued == 2U && status().written == 0U);
    assert(stat(file, &st) != 0 && errno == ENOENT); /* No per-submit disk I/O. */
    written(2);
    assert(wash_operation_log_stop(2000) == 0 && lines(file) == 2);
    int fd = open(file, O_WRONLY | O_APPEND);
    assert(fd >= 0 && write(fd, "{\"incomplete\":", 14) == 14 && close(fd) == 0);
    assert(wash_operation_log_start(file) == 0);
    e = event("restart-after-partial-tail");
    assert(e.operation_id > first && wash_operation_log_submit(&e) == 0);
    assert(wash_operation_log_stop(2000) == 0 && lines(file) == 3);
    assert((stat(file, &st) == 0) && (st.st_mode & 0777) == 0600);
    puts("ok: deferred batches, owned copies, null value, append/restart, partial tail repair");
}

static void rotation(const char *directory)
{
    char file[1024], old[1030];
    struct stat st;
    unsigned i;
    path(file, directory, "rotation.jsonl");
    assert(wash_operation_log_start(file) == 0);
    wash_operation_log_test_file_limit(2048U);
    for(i = 0; i < 40U; ++i) {
        wash_operation_event_t e = event("rotate");
        e.has_value = 1; e.value = i;
        assert(wash_operation_log_submit(&e) == 0);
    }
    assert(wash_operation_log_stop(3000U) == 0 && status().written == 40U);
    assert(stat(file, &st) == 0 && st.st_size <= 2048);
    snprintf(old, sizeof(old), "%s.1", file);
    assert(stat(old, &st) == 0 && st.st_size <= 2048);
    snprintf(old, sizeof(old), "%s.2", file);
    assert(stat(old, &st) == 0 && st.st_size <= 2048);
    snprintf(old, sizeof(old), "%s.3", file);
    assert(stat(old, &st) != 0 && errno == ENOENT);
    puts("ok: size rotation retains only current plus two prior files");
}

static wash_operation_log_page_t *take_page_result(uint64_t ticket, int error)
{
    wash_operation_log_page_t *page = NULL;
    uint64_t deadline = now_ms() + 5000U;
    int rc = 0;
    while((rc = wash_operation_log_query_take(ticket, &page)) == 0 && now_ms() < deadline)
        pause_ms(5);
    assert(rc == 1 && page != NULL && page->error == error);
    return page;
}

static wash_operation_log_page_t *take_page(uint64_t ticket)
{
    return take_page_result(ticket, 0);
}

static void query_recovery(const char *directory)
{
    for(int with_write = 1; with_write >= 0; --with_write) {
        char folder[1024], offline[1024], file[1024];
        path(folder, directory, with_write ? "query-write-recovery" : "query-read-recovery");
        path(offline, directory, with_write ? "query-write-offline" : "query-read-offline");
        path(file, folder, "events.jsonl");
        assert(mkdir(folder, 0700) == 0);
        assert(wash_operation_log_start(file) == 0);
        submit("before-storage-failure");
        assert(wash_operation_log_stop(2000) == 0);
        /* Make storage unavailable while retaining the existing files. This
         * also exercises the real open failure when tests run as root. */
        assert(rename(folder, offline) == 0);
        assert(wash_operation_log_start(file) == 0);
        uint64_t ticket;
        assert(wash_operation_log_query_begin(0, &ticket) == 0);
        wash_operation_log_page_t *page = take_page_result(ticket, ENOENT);
        assert(page->count == 0 && page->total == 0); free(page);
        if(!with_write) {
            assert(wash_operation_log_query_begin(0, &ticket) == 0);
            page = take_page_result(ticket, ENOENT);
            assert(page->count == 0 && page->total == 0); free(page);
        }
        assert(rename(offline, folder) == 0);
        if(with_write) {
            submit("after-storage-recovery");
            written(1);
            assert(status().error == 0);
            assert(wash_operation_log_wait_ready(1000) == 0);
        }
        /* Both a recovered writer and a read-only retry must recover without
         * restarting the logger, preserving every previously saved record. */
        assert(wash_operation_log_query_begin(0, &ticket) == 0);
        page = take_page(ticket);
        assert(page->total == 1U + (unsigned)with_write && page->count == page->total);
        assert(strstr(page->rows[with_write], "before-storage-failure"));
        if(with_write) assert(strstr(page->rows[0], "after-storage-recovery"));
        free(page);
        assert(status().error == 0 && status().written == (uint64_t)with_write);
        assert(wash_operation_log_stop(2000) == 0);
        assert(lines(file) == 1U + (unsigned)with_write);
    }
    puts("ok: log queries recover after a failed open, with or without new writes; existing records remain intact");
}

static void read_queries(const char *directory)
{
    char file[1024], name[40], old[1030];
    uint64_t ticket, rejected;
    wash_operation_log_page_t *page;
    path(file, directory, "read-pages.jsonl");
    assert(wash_operation_log_start(file) == 0);
    /* The framebuffer runtime starts logging lazily, without wait_ready(). */
    wash_operation_log_test_file_limit(8192);
    assert(wash_operation_log_query_begin(0, &ticket) == 0);
    page = take_page(ticket);
    assert(page->total == 0 && page->count == 0);
    free(page);
    for(unsigned i = 0; i < 24; ++i) {
        snprintf(name, sizeof(name), "read-row-%02u", i);
        submit(name);
    }
    written(24);
    snprintf(old, sizeof(old), "%s.1", file);
    assert(access(old, F_OK) == 0); /* Pages cross a real rotation boundary. */
    assert(wash_operation_log_stop(2000) == 0);
    assert(wash_operation_log_start(file) == 0);
    for(unsigned p = 0; p < 4; ++p) {
        assert(wash_operation_log_query_begin(p, &ticket) == 0);
        assert(wash_operation_log_query_begin(0, &rejected) == EBUSY && rejected == 0);
        page = take_page(ticket);
        assert(page->page == p && page->total == 24 && page->count == (p < 3 ? 8U : 0U));
        for(size_t i = 0; i < page->count; ++i) {
            snprintf(name, sizeof(name), "read-row-%02u", 23U - p * 8U - (unsigned)i);
            assert(strstr(page->rows[i], name) != NULL);
        }
        free(page);
        assert(wash_operation_log_query_take(ticket, &page) == -ENOENT);
    }
    wash_operation_log_test_block(1);
    submit("read-query-cancel");
    assert(wash_operation_log_test_wait_blocked(1800));
    uint64_t start = now_ms();
    assert(wash_operation_log_query_begin(0, &ticket) == 0);
    wash_operation_log_query_cancel(ticket);
    assert(wash_operation_log_query_take(ticket, &page) == -ENOENT);
    assert(now_ms() - start < 100U); /* The caller never waits for disk. */
    assert(wash_operation_log_query_begin(0, &ticket) == 0);
    wash_operation_log_test_block(0);
    page = take_page(ticket);
    assert(page->total == 25 && strstr(page->rows[0], "read-query-cancel"));
    free(page);
    wash_operation_log_test_partial_write(700U, ENOSPC);
    submit("read-uncommitted-first"); submit("read-uncommitted-second");
    failed(ENOSPC);
    assert(wash_operation_log_query_begin(0, &ticket) == 0);
    page = take_page(ticket);
    assert(page->total == 25 && strstr(page->rows[0], "read-query-cancel"));
    free(page);
    written(3); /* One earlier record plus the retried two-record batch. */
    assert(wash_operation_log_stop(2000) == 0);
    assert(wash_operation_log_query_begin(0, &ticket) == ENODEV);
    path(file, directory, "missing-read-directory/log.jsonl");
    assert(wash_operation_log_start(file) == 0);
    assert(wash_operation_log_query_begin(0, &ticket) == 0);
    uint64_t deadline = now_ms() + 2000U;
    int rc;
    while((rc = wash_operation_log_query_take(ticket, &page)) == 0 && now_ms() < deadline)
        pause_ms(5);
    assert(rc == 1 && page && page->error == ENOENT && page->total == 0 && page->count == 0);
    free(page);
    assert(wash_operation_log_query_begin(0, &ticket) == 0);
    page = take_page_result(ticket, ENOENT);
    assert(page->total == 0 && page->count == 0);
    free(page);
    assert(wash_operation_log_stop(2000) == ENOENT);
    puts("ok: lazy read startup/failure, persisted pages, rotation/restart, no uncommitted batch, busy and nonblocking cancellation");
}

#define PRODUCERS 6U
#define EVENTS 100U
static uint64_t ids[PRODUCERS][EVENTS];
static void *produce(void *argument)
{
    size_t producer = (size_t)argument;
    unsigned i;
    for(i = 0; i < EVENTS; ++i) {
        wash_operation_event_t e = event("concurrent");
        ids[producer][i] = e.operation_id;
        int rc = wash_operation_log_submit(&e);
        assert(rc == 0 || rc == ENOBUFS);
    }
    return NULL;
}
static void full_queue(const char *directory)
{
    char file[1024];
    pthread_t producers[PRODUCERS];
    unsigned i, j, a, b;
    path(file, directory, "queue.jsonl");
    assert(wash_operation_log_start(file) == 0);
    wash_operation_log_test_block(1);
    submit("first");
    assert(wash_operation_log_test_wait_blocked(1800U));
    uint64_t start = now_ms();
    for(i = 0; i < PRODUCERS; ++i) assert(pthread_create(&producers[i], NULL, produce, (void *)(size_t)i) == 0);
    for(i = 0; i < PRODUCERS; ++i) assert(pthread_join(producers[i], NULL) == 0);
    assert(now_ms() - start < 500U); /* Writers do not wait for disk or capacity. */
    assert(status().queued == WASH_OPERATION_LOG_CAPACITY);
    assert(status().accepted == WASH_OPERATION_LOG_CAPACITY && status().written == 0U);
    assert(status().dropped == PRODUCERS * EVENTS + 1U - WASH_OPERATION_LOG_CAPACITY);
    for(i = 0; i < PRODUCERS; ++i) for(j = 0; j < EVENTS; ++j)
        for(a = i; a < PRODUCERS; ++a) for(b = a == i ? j + 1U : 0U; b < EVENTS; ++b)
            assert(ids[i][j] != ids[a][b]);
    wash_operation_log_test_fail(ENOSPC);
    wash_operation_log_test_block(0);
    failed(ENOSPC);
    assert(status().queued == WASH_OPERATION_LOG_CAPACITY && status().written == 0U);
    wash_operation_log_test_fail(0);
    written(WASH_OPERATION_LOG_CAPACITY);
    assert(wash_operation_log_stop(2000U) == 0);
    assert(lines(file) == WASH_OPERATION_LOG_CAPACITY + 1U);
    puts("ok: concurrent IDs, 256-slot queue, nonblocking drop-new, ENOSPC recovery and gap");
}

static void partial_write(const char *directory)
{
    char file[1024];
    struct stat st;
    path(file, directory, "partial.jsonl");
    assert(wash_operation_log_start(file) == 0);
    wash_operation_log_test_partial_write(700U, ENOSPC);
    submit("partial-first"); submit("partial-second"); submit("partial-third");
    failed(ENOSPC);
    assert(stat(file, &st) == 0 && st.st_size == 700);
    assert(status().queued == 3U && status().written == 0U);
    written(3U);
    assert(wash_operation_log_stop(2000U) == 0 && lines(file) == 3U);
    puts("ok: partial multi-record batch is rolled back and retried without duplicates");
}

static void bounded_stop(const char *directory)
{
    char file[1024];
    path(file, directory, "blocked.jsonl");
    assert(wash_operation_log_start(file) == 0);
    wash_operation_log_test_block(1); submit("blocked-writer");
    assert(wash_operation_log_test_wait_blocked(1800U));
    uint64_t start = now_ms();
    assert(wash_operation_log_stop(30U) == ETIMEDOUT);
    assert(now_ms() - start < 200U);
    assert(status().running && status().queued == 1U);
    assert(wash_operation_log_start(file) == EBUSY);
    wash_operation_log_test_block(0);
    uint64_t deadline = now_ms() + 2500U;
    while(status().running && now_ms() < deadline) pause_ms(5U);
    assert(!status().running && lines(file) == 1U);
    assert(wash_operation_log_start(file) == 0);
    submit("after-blocked-stop");
    assert(wash_operation_log_stop(2000U) == 0 && lines(file) == 2U);
    puts("ok: bounded stop preserves live writer ownership and prevents premature restart");
}

static void startup_ready(const char *directory)
{
    char file[1024], folder[1024];
    struct stat st;
    assert(wash_operation_log_wait_ready(20U) == ENODEV);
    path(file, directory, "ready.jsonl");
    assert(wash_operation_log_start(file) == 0);
    assert(wash_operation_log_wait_ready(1000U) == 0);
    assert(stat(file, &st) == 0 && S_ISREG(st.st_mode));
    assert(status().accepted == 0U && status().written == 0U);
    submit("after-ready");
    assert(wash_operation_log_stop(1000U) == 0);

    path(folder, directory, "invalid-log-directory");
    assert(mkdir(folder, 0700) == 0);
    assert(wash_operation_log_start(folder) == 0);
    assert(wash_operation_log_wait_ready(1000U) != 0);
    assert(status().error != 0 && status().accepted == 0U);
    assert(wash_operation_log_stop(1000U) != 0);

    path(file, directory, "blocked-start.jsonl");
    assert(wash_operation_log_start(file) == 0);
    wash_operation_log_test_block(1);
    uint64_t start = now_ms();
    assert(wash_operation_log_wait_ready(30U) == ETIMEDOUT);
    assert(now_ms() - start < 200U && status().running);
    assert(wash_operation_log_test_wait_blocked(1000U));
    assert(wash_operation_log_start(file) == EBUSY);
    assert(wash_operation_log_stop(30U) == ETIMEDOUT);
    wash_operation_log_test_block(0);
    uint64_t deadline = now_ms() + 1000U;
    while(status().running && now_ms() < deadline) pause_ms(5U);
    assert(!status().running);
    assert(wash_operation_log_start(file) == 0);
    assert(wash_operation_log_wait_ready(1000U) == 0);
    submit("after-start-timeout");
    assert(wash_operation_log_stop(1000U) == 0);
    puts("ok: log startup waits for file readiness; failure and timeout retain writer ownership");
}

static void missing_directory(const char *directory)
{
    char folder[1024], file[1024];
    path(folder, directory, "late-directory");
    path(file, folder, "recovered.jsonl");
    assert(wash_operation_log_start(file) == 0); submit("missing-directory");
    failed(ENOENT);
    assert(status().queued == 1U && status().written == 0U);
    assert(mkdir(folder, 0700) == 0);
    written(1U);
    assert(wash_operation_log_stop(2000U) == 0);
    puts("ok: real open failure retains records until the directory becomes available");
}

static void permanent_failure(const char *directory)
{
    char file[1024];
    path(file, directory, "readonly.jsonl");
    assert(wash_operation_log_start(file) == 0);
    wash_operation_log_test_fail(EROFS);
    submit("cannot-persist");
    failed(EROFS);
    uint64_t start = now_ms();
    int rc = wash_operation_log_stop(40U);
    assert(rc == EROFS || rc == ETIMEDOUT);
    assert(now_ms() - start < 250U);
    uint64_t deadline = now_ms() + 1000U;
    while(status().running && now_ms() < deadline) pause_ms(5U);
    assert(!status().running && status().error == EROFS);
    assert(status().written == 0U && status().queued == 1U);
    puts("ok: permanent disk failure stops within budget without claiming persistence");
}

static void malformed_text(const char *directory)
{
    char file[1024];
    wash_operation_event_t e = event("unused");
    path(file, directory, "utf8.jsonl");
    memset(e.name, 'a', sizeof(e.name));
    e.name[sizeof(e.name) - 1U] = (char)0xe4; /* Truncated UTF-8, no NUL. */
    memset(e.reason, 1, sizeof(e.reason));
    assert(wash_operation_log_start(file) == 0);
    assert(wash_operation_log_submit(&e) == 0);
    assert(wash_operation_log_stop(2000U) == 0);
    puts("ok: bounded strings and malformed UTF-8 produce parseable JSON");
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IOLBF, 0);
    if(argc == 3) {
        assert(wash_operation_log_start(argv[2]) == 0);
        submit(argv[1]);
        if(strcmp(argv[1], "--hold") == 0) {
            written(1U); puts("READY"); assert(getchar() == 'q');
        }
        else if(strcmp(argv[1], "--contend") == 0) {
            uint64_t deadline = now_ms() + 3000U;
            while(!status().error && now_ms() < deadline) pause_ms(5U);
            assert(status().error == EACCES || status().error == EAGAIN);
            assert(status().queued == 1U && status().written == 0U);
            puts("CONTENDED"); assert(getchar() == 'q'); written(1U);
        }
        else assert(strcmp(argv[1], "--restart-process") == 0);
        assert(wash_operation_log_stop(2000U) == 0);
        return 0;
    }
    assert(argc == 2);
    query_recovery(argv[1]);
    basic(argv[1]); rotation(argv[1]); full_queue(argv[1]); partial_write(argv[1]);
    bounded_stop(argv[1]); startup_ready(argv[1]); permanent_failure(argv[1]);
    missing_directory(argv[1]); malformed_text(argv[1]); read_queries(argv[1]);
    return 0;
}
