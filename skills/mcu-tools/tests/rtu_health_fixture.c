#define _POSIX_C_SOURCE 200809L
/* Host fixture: real RTU backend, state stream, and explicit test commands. */
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "protocol/modbus_worker.h"

static int direct_send_failure(const char *device)
{
    mb_client_storage_t storage;
    mb_client_config_t config;
    mb_client_t *client;
    int rc;
    mb_client_config_defaults(&config);
    config.device = device;
    config.serial_mode = MB_SERIAL_RS232;
    config.response_timeout_ms = 50U;
    config.byte_timeout_ms = 10U;
    client = mb_client_create(&storage, &config);
    if(client == NULL || mb_client_connect(client) != MB_OK) return 4;
    puts("READY");
    fflush(stdout);
    if(getchar() != 'w') return 5;
    rc = mb_client_write_bit(client, 64, 1);
    printf("SEND %d\n", rc);
    mb_client_destroy(client);
    return rc == MB_OK ? 6 : 0;
}

int main(int argc, char **argv)
{
    mb_worker_config_t config;
    mb_worker_t *worker = NULL;
    mb_snapshot_t snap, previous;
    unsigned ticks;
    if(argc < 2 || argc > 3) return 2;
    if(argc == 3 && strcmp(argv[2], "send-failure") == 0)
        return direct_send_failure(argv[1]);
    memset(&previous, 0xff, sizeof(previous));
    mb_worker_config_defaults(&config);
    config.client.device = argv[1];
    config.client.serial_mode = MB_SERIAL_RS232;
    config.client.response_timeout_ms = 50U;
    config.client.byte_timeout_ms = 10U;
    config.fast_period_ms = config.normal_period_ms = config.slow_period_ms = 60000U;
    config.alarm_period_ms = argc == 3 ? 60000U : 100U;
    config.reconnect_min_ms = 100U;
    config.reconnect_max_ms = 800U;
    config.stale_after_ms = 100U;
    setvbuf(stdout, NULL, _IOLBF, 0);
    if(mb_worker_start(&worker, &config) != MB_OK) return 3;
    (void)fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK);
    for(ticks = 0U; ticks < 15000U; ++ticks) {
        char command;
        struct timespec pause = {0, 2000000L};
        if(read(STDIN_FILENO, &command, 1) == 1) {
            if(command == 'q') break;
            if(command == 'w')
                printf("WRITE %d\n", mb_worker_request_write(worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL));
        }
        (void)mb_worker_get_snapshot(worker, &snap);
        if(snap.link != previous.link || snap.consecutive_failures != previous.consecutive_failures ||
           snap.data_valid != previous.data_valid) {
            printf("STATE %d %u %d\n", (int)snap.link,
                   (unsigned)snap.consecutive_failures, snap.data_valid);
            previous = snap;
        }
        nanosleep(&pause, NULL);
    }
    mb_worker_stop(worker);
    puts("STOPPED");
    return 0;
}
