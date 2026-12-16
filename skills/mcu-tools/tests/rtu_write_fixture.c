#define _POSIX_C_SOURCE 200809L
/* Host-only real RTU fixture. Commands enter the worker's normal request API. */
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "protocol/modbus_worker.h"

static const int16_t feedback_points[] = {
    MB_COIL_251, MB_HR_218, MB_HR_257, MB_HR_221
};

static int subscribe(mb_worker_t *worker, int enabled)
{
    return mb_worker_set_subscription(worker,
        enabled ? feedback_points : NULL,
        enabled ? sizeof(feedback_points) / sizeof(feedback_points[0]) : 0U, 0U);
}

static void print_values(mb_worker_t *worker)
{
    mb_snapshot_t snap;
    (void)mb_worker_get_snapshot(worker, &snap);
    printf("VALUES %u %u %d %u %u %u %u %u\n",
        (unsigned)snap.values[MB_COIL_251], (unsigned)snap.values[MB_HR_218],
        (int)(int16_t)snap.values[MB_HR_257], (unsigned)snap.values[MB_HR_221],
        (unsigned)snap.values[MB_COIL_51], (unsigned)snap.values[MB_HR_18],
        (unsigned)snap.values[MB_HR_57], (unsigned)snap.values[MB_HR_21]);
}

int main(int argc, char **argv)
{
    mb_worker_config_t config;
    mb_worker_t *worker = NULL;
    uint64_t pending_id = 0U, last_id = 0U;
    unsigned ticks;
    int ready = 0;
    if(argc != 2) return 2;
    mb_worker_config_defaults(&config);
    config.client.device = argv[1];
    config.client.serial_mode = MB_SERIAL_RS232;
    config.client.response_timeout_ms = 80U;
    config.client.byte_timeout_ms = 10U;
    config.fast_period_ms = config.normal_period_ms = 60000U;
    config.slow_period_ms = config.alarm_period_ms = 60000U;
    config.stale_after_ms = 60000U;
    config.reconnect_min_ms = 100U;
    config.reconnect_max_ms = 200U;
    config.max_retries = 2U; /* Read retries must never replay these writes. */
    setvbuf(stdout, NULL, _IOLBF, 0);
    if(mb_worker_start(&worker, &config) != MB_OK) return 3;
    if(subscribe(worker, 1) != MB_OK) return 4;
    (void)fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);
    for(ticks = 0U; ticks < 15000U; ++ticks) {
        char command;
        struct timespec pause = {0, 2000000L};
        if(!ready) {
            mb_snapshot_t snap;
            size_t i;
            (void)mb_worker_get_snapshot(worker, &snap);
            for(i = 0U; i < sizeof(feedback_points) / sizeof(feedback_points[0]); ++i)
                if(snap.quality[feedback_points[i]] != MB_QUALITY_GOOD) break;
            if(i == sizeof(feedback_points) / sizeof(feedback_points[0])) {
                ready = 1;
                puts("READY");
                print_values(worker);
            }
        }
        if(read(STDIN_FILENO, &command, 1) == 1) {
            int point_id = -1;
            int32_t value = 0;
            if(command == 'q') break;
            if(command == 'e' || command == 'p')
                printf("SUB %c %d\n", command, subscribe(worker, command == 'p'));
            if(command == 'v') print_values(worker);
            if(command == 'r' && last_id != 0U) {
                mb_request_result_t result;
                (void)mb_worker_query_request(worker, last_id, NULL, &result);
                printf("CHECK %" PRIu64 " %d %d\n", last_id,
                       (int)result.state, (int)result.audit.result);
            }
            if(command == 'a' && last_id != 0U) {
                mb_request_result_t result;
                (void)mb_worker_query_request(worker, last_id, NULL, &result);
                printf("EVIDENCE %d %d %u %d %d %d %u\n",
                    (int)result.audit.step_result, result.audit.sent,
                    (unsigned)result.audit.step_exception_code,
                    (int)mb_write_classify_step(result.audit.sent, result.audit.cancelled,
                        result.audit.step_result, result.audit.step_exception_code),
                    (int)result.audit.operation_outcome, (int)result.audit.operation_error,
                    (unsigned)result.audit.operation_exception_code);
            }
            if(command == 'c') { point_id = MB_COIL_51; value = 1; }
            if(command == 'u') { point_id = MB_HR_18; value = 24; }
            if(command == 's') { point_id = MB_HR_57; value = -12; }
            if(command == 'm') { point_id = MB_HR_21; value = 0x12345; }
            if(point_id >= 0) {
                int rc;
                if(pending_id != 0U) return 5;
                rc = mb_worker_request_write(worker, point_id, value, 1,
                                             MB_ORIGIN_DIAGNOSTIC, &pending_id);
                printf("QUEUED %c %d %" PRIu64 "\n", command, rc, pending_id);
                last_id = pending_id;
            }
        }
        if(pending_id != 0U) {
            mb_request_result_t result;
            if(mb_worker_query_request(worker, pending_id, NULL, &result) != MB_OK)
                return 6;
            if(result.state == MB_REQUEST_COMPLETED) {
                printf("RESULT %" PRIu64 " %d %d %d\n", pending_id,
                       (int)result.state, (int)result.audit.result, result.audit.cancelled);
                print_values(worker);
                pending_id = 0U;
            }
        }
        nanosleep(&pause, NULL);
    }
    mb_worker_stop(worker);
    puts("STOPPED");
    return 0;
}
