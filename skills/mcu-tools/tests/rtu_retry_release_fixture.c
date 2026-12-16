#define _POSIX_C_SOURCE 200809L
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
#include "protocol/modbus_worker.h"

static uint64_t now_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
}

static int edge(mb_worker_t *worker, int pressed, uint64_t *id)
{
    int rc = mb_worker_request_write_edge(worker, MB_COIL_65, pressed, 1,
                                          MB_ORIGIN_UI, id);
    printf("QUEUED %s %d %" PRIu64 " %" PRIu64 "\n",
           pressed ? "ON" : "OFF", rc, *id, now_ms());
    return rc;
}

/* One local PTY peer controls replies. Long periodic intervals isolate a single
 * logical read; response timeout, retry budget and edge priority remain defaults. */
int main(int argc, char **argv)
{
    mb_worker_config_t config;
    mb_worker_t *worker = NULL;
    uint64_t on = 0, off = 0;
    unsigned on_done = 0, off_done = 0, ready = 0, watching = 0;
    uint32_t before_failures = 0, before_successes = 0;
    int status = 0;
    if(argc != 2) return 2;
    setvbuf(stdout, NULL, _IOLBF, 0);
    mb_worker_config_defaults(&config);
    config.client.device = argv[1];
    config.client.serial_mode = MB_SERIAL_RS232;
    config.fast_period_ms = config.normal_period_ms = config.slow_period_ms =
        config.alarm_period_ms = 60000U;
    printf("CONFIG timeout=%u retries=%u\n", config.client.response_timeout_ms,
           config.max_retries);
    if(mb_worker_start(&worker, &config) != MB_OK) return 3;
    (void)fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);
    uint64_t deadline = now_ms() + 15000U;
    while(now_ms() < deadline) {
        char command;
        mb_snapshot_t snapshot;
        mb_request_result_t result;
        struct timespec pause = {0, 1000000L};
        (void)mb_worker_get_snapshot(worker, &snapshot);
        if(!ready && snapshot.quality[MB_HR_309] == MB_QUALITY_GOOD) {
            puts("READY"); ready = 1;
        }
        if(read(STDIN_FILENO, &command, 1) == 1) {
            if(command == 'q') break;
            if(command == 'o' || command == 'b') status |= edge(worker, 1, &on);
            if(command == 'r' || command == 'b') status |= edge(worker, 0, &off);
            if(command == 'h' || command == 'c') {
                int16_t point = command == 'h' ? MB_HR_258 : MB_COIL_201;
                before_failures = snapshot.failure_count;
                before_successes = snapshot.success_count;
                watching = 1;
                int rc = mb_worker_set_subscription(worker, &point, 1U, 0U);
                printf("SUB %c %d\n", command, rc);
                status |= rc;
            }
        }
        if(on && !on_done && mb_worker_query_request(worker, on, NULL, &result) == MB_OK &&
           result.state == MB_REQUEST_COMPLETED) {
            printf("RESULT ON %" PRIu64 " %d %" PRIu64 "\n",
                   on, result.audit.result, now_ms());
            on_done = 1;
        }
        if(off && !off_done && mb_worker_query_request(worker, off, NULL, &result) == MB_OK &&
           result.state == MB_REQUEST_COMPLETED) {
            printf("RESULT OFF %" PRIu64 " %d %" PRIu64 " parent=%" PRIu64 "\n",
                   off, result.audit.result, now_ms(), result.audit.press_request_id);
            off_done = 1;
        }
        if(watching && snapshot.failure_count != before_failures) {
            printf("READ_DONE failures=%u successes=%u consecutive=%u error=%d\n",
                   snapshot.failure_count - before_failures,
                   snapshot.success_count - before_successes,
                   snapshot.consecutive_failures, snapshot.last_error);
            watching = 0;
        }
        nanosleep(&pause, NULL);
    }
    mb_worker_stop(worker);
    puts("STOPPED");
    return status == 0 ? 0 : 4;
}
