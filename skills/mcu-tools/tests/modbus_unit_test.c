/*
 * Host-side unit tests for Modbus adapter + worker (mock backend).
 * Build: make test-modbus
 */

#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif

#include <stdio.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "protocol/modbus_client.h"
#include "protocol/modbus_mock.h"
#include "protocol/modbus_points.h"
#include "protocol/modbus_poll_plan.h"
#include "protocol/modbus_runtime_config.h"
#include "protocol/modbus_worker.h"
#include "storage/wash_operation_log.h"
#include "platform/wash_cond.h"

static int failures = 0;

static void expect_true(int cond, const char *name)
{
    if(!cond) {
        fprintf(stderr, "FAIL: %s\n", name);
        failures += 1;
    }
    else {
        printf("ok: %s\n", name);
    }
}

static void test_points_table(void)
{
    expect_true(MB_POINT_COUNT == 286, "point count is 286");
    expect_true(mb_point_by_id(0) != NULL, "point 0 exists");
    expect_true(mb_point_by_id(MB_POINT_COUNT) == NULL, "point OOB is null");
    expect_true(mb_points[MB_HR_211].data_type == MB_TYPE_U32,
                "4X211 retains UInt32 source type");
    expect_true(mb_points[MB_HR_201].data_type == MB_TYPE_S16,
                "4X201 retains Int16 source type");
    expect_true(mb_points[MB_HR_57].min_value == -20 &&
                mb_points[MB_HR_57].max_value == 20,
                "4X57 retains source numeric limits");

    {
        int id = mb_point_find(1, MB_AREA_HOLDING, 262);
        expect_true(id >= 0, "find 4X262");
        if(id >= 0) {
            expect_true(mb_points[id].poll_group == MB_POLL_ALARM, "4X262 is alarm group");
            expect_true(mb_points[id].access == MB_ACCESS_READ,
                        "alarm point remains read-only");
        }
    }
}

static void test_addr_base(void)
{
    /* One-based (FStudio): main 262 → PDU 261 */
    expect_true(mb_main_to_pdu(262, 1) == 261, "one-based 262→261");
    expect_true(mb_main_to_pdu(1, 1) == 0, "one-based 1→0");
    expect_true(mb_main_to_pdu(0, 1) < 0, "one-based 0 invalid");

    /* Zero-based: main 262 → PDU 262 */
    expect_true(mb_main_to_pdu(262, 0) == 262, "zero-based 262→262");
    expect_true(mb_main_to_pdu(0, 0) == 0, "zero-based 0→0");
}

static void test_poll_plan(void)
{
    int saw_alarm_261 = 0;
    int saw_fast_coil_201 = 0;
    size_t i;
    unsigned alarm_span = 0;

    expect_true(mb_poll_plan_count >= 6, "poll plan has capture blocks");
    for(i = 0; i < mb_poll_plan_count; ++i) {
        const mb_poll_block_t *b = &mb_poll_plan[i];
        if(b->group == MB_POLL_ALARM && b->area == MB_AREA_HOLDING &&
           b->start_main == 261 && b->count == 16) {
            saw_alarm_261 = 1;
        }
        if(b->group == MB_POLL_FAST && b->area == MB_AREA_COIL &&
           b->start_main == 201 && b->count == 39) {
            saw_fast_coil_201 = 1;
        }
        if(b->group == MB_POLL_ALARM && b->area == MB_AREA_HOLDING) {
            alarm_span += b->count;
        }
    }
    expect_true(saw_alarm_261, "plan has 4X261 block qty16");
    expect_true(saw_fast_coil_201, "plan has 0X201 coil block qty39");
    expect_true(alarm_span == MB_ALARM_MAIN_COUNT, "alarm plan covers 51 registers");
}

static int plan_has_request(const mb_poll_request_t *requests,
                            size_t count,
                            uint8_t fc,
                            uint16_t pdu,
                            uint16_t quantity,
                            mb_poll_group_t group);

static void test_poll_plan_validation(void)
{
    mb_worker_config_t config;
    mb_poll_periods_t periods;
    mb_poll_block_t overlapping[] = {
        { MB_POLL_FAST, MB_AREA_HOLDING, 201, 1, MB_BLOCK_ALWAYS, 0U },
        { MB_POLL_FAST, MB_AREA_HOLDING, 201, 2, MB_BLOCK_ALWAYS, 0U },
    };
    mb_poll_block_t partial_u32[] = {
        { MB_POLL_NORMAL, MB_AREA_HOLDING, 211, 1, MB_BLOCK_ALWAYS, 0U },
    };
    mb_poll_block_t unknown_activation[] = {
        { MB_POLL_FAST, MB_AREA_COIL, 201, 39,
          (mb_poll_block_activation_t)99, 0U },
    };
    mb_poll_block_t slower_always_block[] = {
        { MB_POLL_NORMAL, MB_AREA_COIL, 201, 39, MB_BLOCK_ALWAYS, 0U },
    };
    mb_point_desc_t synthetic_points[MB_POINT_COUNT];
    uint8_t active[MB_POINT_COUNT];
    mb_poll_request_t requests[MB_MAX_EFFECTIVE_REQUESTS];
    size_t request_count = 0U;

    mb_worker_config_defaults(&config);
    periods.fast_ms = config.fast_period_ms;
    periods.normal_ms = config.normal_period_ms;
    periods.slow_ms = config.slow_period_ms;
    periods.alarm_ms = config.alarm_period_ms;

    expect_true(mb_poll_plan_validate_blocks(
                    mb_points, MB_POINT_COUNT, overlapping,
                    sizeof(overlapping) / sizeof(overlapping[0]),
                    config.client.station, config.client.addr_base,
                    &periods) == MB_ERR_INVALID_ARG,
                "fixed plan rejects overlapping blocks");
    expect_true(mb_poll_plan_validate_blocks(
                    mb_points, MB_POINT_COUNT, partial_u32,
                    sizeof(partial_u32) / sizeof(partial_u32[0]),
                    config.client.station, config.client.addr_base,
                    &periods) == MB_ERR_INVALID_ARG,
                "fixed plan rejects partial UInt32 coverage");
    expect_true(mb_poll_plan_validate_blocks(
                    mb_points, MB_POINT_COUNT, unknown_activation,
                    sizeof(unknown_activation) / sizeof(unknown_activation[0]),
                    config.client.station, config.client.addr_base,
                    &periods) == MB_ERR_INVALID_ARG,
                "fixed plan rejects unknown activation values");
    expect_true(mb_poll_plan_validate_blocks(
                    mb_points, MB_POINT_COUNT, slower_always_block,
                    sizeof(slower_always_block) / sizeof(slower_always_block[0]),
                    config.client.station, config.client.addr_base,
                    &periods) == MB_ERR_INVALID_ARG,
                "fixed plan rejects ALWAYS blocks slower than covered points");

    /* Use two synthetic readable Fast holding points separated by one address
     * to ensure residual merging does not silently read the gap. The complete
     * generated table remains present so every immutable fixed block still has
     * its required matching point. */
    memcpy(synthetic_points, mb_points, sizeof(synthetic_points));
    synthetic_points[0].area = MB_AREA_HOLDING;
    synthetic_points[0].main_addr = 500U;
    synthetic_points[0].pdu_offset = 499U;
    synthetic_points[0].read_fc = 3U;
    synthetic_points[0].access = MB_ACCESS_READ;
    synthetic_points[0].data_type = MB_TYPE_U16;
    synthetic_points[0].poll_group = MB_POLL_FAST;
    synthetic_points[1].area = MB_AREA_HOLDING;
    synthetic_points[1].main_addr = 502U;
    synthetic_points[1].pdu_offset = 501U;
    synthetic_points[1].read_fc = 3U;
    synthetic_points[1].access = MB_ACCESS_READ;
    synthetic_points[1].data_type = MB_TYPE_U16;
    synthetic_points[1].poll_group = MB_POLL_FAST;
    memset(active, 0, sizeof(active));
    active[0] = 1U;
    active[1] = 1U;
    expect_true(mb_poll_plan_build(
                    synthetic_points, MB_POINT_COUNT, active, 0U,
                    config.client.station, config.client.addr_base, &periods,
                    requests, MB_MAX_EFFECTIVE_REQUESTS,
                    &request_count) == MB_OK && request_count == 6U &&
                plan_has_request(requests, request_count, 3U, 499U, 1U,
                                 MB_POLL_FAST) &&
                plan_has_request(requests, request_count, 3U, 501U, 1U,
                                 MB_POLL_FAST) &&
                !plan_has_request(requests, request_count, 3U, 499U, 3U,
                                  MB_POLL_FAST),
                "residual plan does not merge across an unselected address");
}

static int plan_has_request(const mb_poll_request_t *requests,
                            size_t count,
                            uint8_t fc,
                            uint16_t pdu,
                            uint16_t quantity,
                            mb_poll_group_t group)
{
    size_t i;
    for(i = 0U; i < count; ++i) {
        if(requests[i].function_code == fc && requests[i].pdu_addr == pdu &&
           requests[i].count == quantity && requests[i].group == group) {
            return 1;
        }
    }
    return 0;
}

static size_t build_test_plan(const int16_t *point_ids,
                              size_t point_count,
                              uint32_t fixed_mask,
                              mb_poll_request_t *requests,
                              size_t capacity)
{
    mb_worker_config_t config;
    mb_poll_periods_t periods;
    uint8_t active[MB_POINT_COUNT];
    size_t i;
    size_t count = 0U;

    memset(active, 0, sizeof(active));
    for(i = 0U; i < point_count; ++i) active[point_ids[i]] = 1U;
    mb_worker_config_defaults(&config);
    periods.fast_ms = config.fast_period_ms;
    periods.normal_ms = config.normal_period_ms;
    periods.slow_ms = config.slow_period_ms;
    periods.alarm_ms = config.alarm_period_ms;
    expect_true(mb_poll_plan_build(mb_points, MB_POINT_COUNT, active,
                                   fixed_mask, config.client.station,
                                   config.client.addr_base, &periods,
                                   requests, capacity, &count) == MB_OK,
                "effective plan builds without worker I/O");
    return count;
}

static void test_effective_page_plans(void)
{
    mb_poll_request_t requests[MB_MAX_EFFECTIVE_REQUESTS];
    int16_t welcome[] = {MB_COIL_210, MB_COIL_218, MB_COIL_219};
    int16_t home[] = {
        MB_COIL_211, MB_COIL_212, MB_COIL_215, MB_COIL_216, MB_COIL_239,
        MB_COIL_205, MB_COIL_206, MB_HR_201, MB_COIL_214, MB_COIL_217,
        MB_COIL_201, MB_COIL_202, MB_COIL_210, MB_COIL_218, MB_COIL_219,
        MB_COIL_207, MB_COIL_208, MB_COIL_209, MB_COIL_203, MB_COIL_204,
        MB_COIL_213,
    };
    int16_t optional[9];
    int16_t vehicle[6];
    int16_t brush[] = {MB_COIL_251, MB_COIL_253, MB_COIL_254, MB_COIL_255,
                       MB_COIL_256, MB_COIL_257, MB_COIL_264, MB_COIL_265};
    int16_t u32[] = {MB_HR_211};
    size_t count;
    int i;

    count = build_test_plan(welcome, sizeof(welcome) / sizeof(welcome[0]),
                            0U, requests, MB_MAX_EFFECTIVE_REQUESTS);
    expect_true(count == 6U &&
                plan_has_request(requests, count, 1U, 209U, 1U, MB_POLL_FAST) &&
                plan_has_request(requests, count, 1U, 217U, 2U, MB_POLL_FAST) &&
                !plan_has_request(requests, count, 1U, 200U, 39U, MB_POLL_FAST) &&
                !plan_has_request(requests, count, 3U, 200U, 1U, MB_POLL_FAST),
                "Welcome has only 0X210/218/219 fast requests");

    count = build_test_plan(home, sizeof(home) / sizeof(home[0]), MB_FIXED_BLOCK_HOME,
                            requests, MB_MAX_EFFECTIVE_REQUESTS);
    expect_true(count == 6U &&
                plan_has_request(requests, count, 1U, 200U, 39U, MB_POLL_FAST) &&
                plan_has_request(requests, count, 3U, 200U, 1U, MB_POLL_FAST) &&
                !plan_has_request(requests, count, 1U, 209U, 1U, MB_POLL_FAST),
                "Home has merged fast blocks without residual duplicates");

    for(i = 0; i < 9; ++i) optional[i] =
        (int16_t)mb_point_find(1, MB_AREA_COIL, (uint16_t)(231 + i));
    count = build_test_plan(optional, 9U, 0U, requests, MB_MAX_EFFECTIVE_REQUESTS);
    expect_true(count == 5U &&
                plan_has_request(requests, count, 1U, 230U, 9U, MB_POLL_FAST) &&
                !plan_has_request(requests, count, 1U, 200U, 39U, MB_POLL_FAST),
                "optional page uses its exact fast window");

    for(i = 0; i < 6; ++i) vehicle[i] =
        (int16_t)mb_point_find(1, MB_AREA_COIL, (uint16_t)(301 + i));
    count = build_test_plan(vehicle, 6U, 0U, requests, MB_MAX_EFFECTIVE_REQUESTS);
    expect_true(count == 5U &&
                plan_has_request(requests, count, 1U, 300U, 6U, MB_POLL_FAST),
                "vehicle page uses the fast 0X301 window");

    count = build_test_plan(brush, sizeof(brush) / sizeof(brush[0]), 0U,
                            requests, MB_MAX_EFFECTIVE_REQUESTS);
    expect_true(count == 5U &&
                plan_has_request(requests, count, 1U, 250U, 15U, MB_POLL_FAST),
                "brush page uses the fast merged capture window");

    count = build_test_plan(u32, 1U, 0U, requests, MB_MAX_EFFECTIVE_REQUESTS);
    expect_true(count == 5U &&
                plan_has_request(requests, count, 3U, 210U, 2U, MB_POLL_NORMAL) &&
                !plan_has_request(requests, count, 3U, 210U, 1U, MB_POLL_NORMAL),
                "UInt32 4X211 is covered by one complete normal request");
}

typedef struct {
    mb_client_t *client;
    int result;
} mock_read_thread_args_t;

static void *run_blocked_mock_read(void *arg)
{
    mock_read_thread_args_t *args = (mock_read_thread_args_t *)arg;
    uint8_t bit = 0U;
    args->result = mb_client_read_bits(args->client, 200, 1, &bit);
    return NULL;
}

static void test_mock_trace_barrier(void)
{
    mb_client_storage_t storage;
    mb_client_config_t config;
    mb_client_t *client;
    mb_mock_transaction_t tx;
    mock_read_thread_args_t args;
    pthread_t thread;
    uint64_t cursor = 0U;
    uint64_t barrier_id = 0U;
    uint64_t dropped = 0U;

    mb_client_config_defaults(&config);
    client = mb_client_create(&storage, &config);
    expect_true(client != NULL, "trace mock client create");
    if(client == NULL) return;
    expect_true(mb_client_connect(client) == MB_OK, "trace mock client connect");
    expect_true(mb_client_mock_trace_clear(client) == MB_OK &&
                mb_client_mock_trace_cursor(client, &cursor) == MB_OK,
                "trace cursor starts after clear without resetting sequence");
    expect_true(mb_client_mock_block_next(client, cursor, 1U, 200, 1,
                                          &barrier_id) == MB_OK,
                "trace barrier arms exact FC/PDU/qty");
    memset(&args, 0, sizeof(args));
    args.client = client;
    expect_true(pthread_create(&thread, NULL, run_blocked_mock_read, &args) == 0,
                "trace blocked request starts in another thread");
    expect_true(mb_client_mock_wait_blocked(client, barrier_id, 1000U) == MB_OK,
                "trace barrier observes started request before result");
    expect_true(mb_client_mock_release_blocked(client, barrier_id) == MB_OK,
                "trace barrier releases request");
    (void)pthread_join(thread, NULL);
    expect_true(args.result == MB_OK &&
                mb_client_mock_wait_transaction(client, cursor, 1U, 200, 1,
                                                1000U, &tx) == MB_OK &&
                tx.completed && tx.result == MB_OK,
                "trace records completed transaction after barrier release");
    expect_true(mb_client_mock_trace_dropped_count(client, &dropped) == MB_OK &&
                dropped == 0U,
                "trace ring has no dropped transactions");
    mb_client_destroy(client);

    client = mb_client_create(&storage, &config);
    expect_true(client != NULL && mb_client_connect(client) == MB_OK,
                "trace client recreates for destroy barrier test");
    if(client == NULL) return;
    expect_true(mb_client_mock_trace_cursor(client, &cursor) == MB_OK &&
                mb_client_mock_block_next(client, cursor, 1U, 200, 1,
                                          &barrier_id) == MB_OK,
                "trace barrier arms before destroy");
    memset(&args, 0, sizeof(args));
    args.client = client;
    expect_true(pthread_create(&thread, NULL, run_blocked_mock_read, &args) == 0 &&
                mb_client_mock_wait_blocked(client, barrier_id, 1000U) == MB_OK,
                "destroy test reaches blocked transaction");
    mb_client_destroy(client);
    (void)pthread_join(thread, NULL);
    expect_true(args.result == MB_ERR_NO_CONN,
                "destroy releases barrier and waits for blocked transaction");
}

static void test_mock_write_count_survives_polling(void)
{
    mb_client_storage_t storage;
    mb_client_config_t config;
    mb_client_t *client;
    mb_mock_transaction_t trace[256];
    size_t copied = 0U;
    uint64_t count = 0U, dropped = 0U;
    uint8_t bit = 0U;

    mb_client_config_defaults(&config);
    client = mb_client_create(&storage, &config);
    expect_true(client != NULL && mb_client_connect(client) == MB_OK,
                "write-count mock client connects");
    if(client == NULL) return;
    expect_true(mb_client_mock_write_bit_count(client, 6, &count) == MB_OK && count == 0U,
                "write count starts at zero");
    expect_true(mb_client_write_bit(client, 6, 1) == MB_OK,
                "write counted before heavy read polling");
    for(unsigned i = 0; i < 512U; ++i)
        if(mb_client_read_bits(client, 200, 1, &bit) != MB_OK) {
            expect_true(0, "read polling remains healthy during trace eviction");
            break;
        }
    expect_true(mb_client_mock_trace_dropped_count(client, &dropped) == MB_OK && dropped > 0U &&
                mb_client_mock_trace_copy_after(client, 0U, trace, 256U, &copied) == MB_OK &&
                copied == 256U && trace[0].seq > 1U,
                "read polling evicts the original write from the bounded trace");
    expect_true(mb_client_mock_write_bit_count(client, 6, &count) == MB_OK && count == 1U,
                "write count survives trace eviction");
    expect_true(mb_client_write_bit(client, 7, 1) == MB_OK &&
                mb_client_mock_trace_clear(client) == MB_OK &&
                mb_client_mock_write_bit_count(client, 6, &count) == MB_OK && count == 1U,
                "another address and trace clearing preserve the original count");
    expect_true(mb_client_write_bit(client, 6, 1) == MB_OK &&
                mb_client_mock_write_bit_count(client, 6, &count) == MB_OK && count == 2U,
                "duplicate writes are counted separately");
    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_client_write_bit(client, 6, 1) == MB_ERR_TIMEOUT &&
                mb_client_mock_write_bit_count(client, 6, &count) == MB_OK && count == 3U,
                "failed attempts remain visible in the write count");
    expect_true(mb_client_mock_write_bit_count(NULL, 6, &count) == MB_ERR_INVALID_ARG &&
                mb_client_mock_write_bit_count(client, -1, &count) == MB_ERR_INVALID_ARG &&
                mb_client_mock_write_bit_count(client, 512, &count) == MB_ERR_INVALID_ARG &&
                mb_client_mock_write_bit_count(client, 6, NULL) == MB_ERR_INVALID_ARG,
                "write count rejects invalid clients, addresses and outputs");
    mb_client_destroy(client);
}

static void test_worker_startup_and_generation(void)
{
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_client_t *client;
    mb_mock_transaction_t tx;
    mb_poll_request_t plan[MB_MAX_EFFECTIVE_REQUESTS];
    int16_t home[] = {
        MB_COIL_211, MB_COIL_212, MB_COIL_215, MB_COIL_216, MB_COIL_239,
        MB_COIL_205, MB_COIL_206, MB_HR_201, MB_COIL_214, MB_COIL_217,
        MB_COIL_201, MB_COIL_202, MB_COIL_210, MB_COIL_218, MB_COIL_219,
        MB_COIL_207, MB_COIL_208, MB_COIL_209, MB_COIL_203, MB_COIL_204,
        MB_COIL_213,
    };
    int16_t welcome[] = {MB_COIL_210, MB_COIL_218, MB_COIL_219};
    int16_t optional[9];
    int16_t invalid = (int16_t)MB_POINT_COUNT;
    uint64_t cursor = 0U;
    uint64_t barrier_id = 0U;
    uint64_t generation;
    size_t plan_count = 0U;
    size_t trace_count = 0U;
    mb_mock_transaction_t trace[64];
    int i;
    int saw_welcome = 0;
    int home_frame_count = 0;
    int saw_optional = 0;
    int startup_page_frame = 0;

    for(i = 0; i < 9; ++i) optional[i] =
        (int16_t)mb_point_find(1, MB_AREA_COIL, (uint16_t)(231 + i));
    mb_worker_config_defaults(&config);
    config.fast_period_ms = 5000U;
    config.normal_period_ms = 5000U;
    config.slow_period_ms = 5000U;
    config.alarm_period_ms = 5000U;
    config.stale_after_ms = 10000U;
    expect_true(mb_worker_start(&worker, &config) == MB_OK,
                "generation worker starts with empty page");
    if(worker == NULL) return;
    client = mb_worker_client(worker);
    expect_true(mb_client_mock_wait_transaction(client, 0U, 3U, 260, 16,
                                                1000U, &tx) == MB_OK,
                "startup reaches first ALWAYS alarm frame");
    expect_true(mb_worker_copy_effective_plan(worker, plan,
                                              MB_MAX_EFFECTIVE_REQUESTS,
                                              &plan_count) == MB_OK &&
                plan_count == 4U &&
                plan_has_request(plan, plan_count, 3U, 260U, 16U, MB_POLL_ALARM) &&
                plan_has_request(plan, plan_count, 3U, 276U, 16U, MB_POLL_ALARM) &&
                plan_has_request(plan, plan_count, 3U, 292U, 16U, MB_POLL_ALARM) &&
                plan_has_request(plan, plan_count, 3U, 308U, 3U, MB_POLL_ALARM),
                "startup effective plan contains only four alarm segments");
    expect_true(mb_client_mock_trace_copy_after(client, 0U, trace, 64U,
                                                &trace_count) == MB_OK,
                "copy startup trace before page subscription");
    for(i = 0; i < (int)trace_count; ++i) {
        if(trace[i].fc == 1U ||
           (trace[i].fc == 3U && trace[i].pdu_addr < 260)) {
            startup_page_frame = 1;
        }
    }
    expect_true(!startup_page_frame,
                "startup trace contains no page or full-scan frame");
    expect_true(mb_client_mock_trace_clear(client) == MB_OK &&
                mb_client_mock_trace_cursor(client, &cursor) == MB_OK,
                "clear startup trace before page race");

    /* Arm before publishing Home so a fast worker cannot pass the barrier. */
    expect_true(mb_client_mock_block_next(client, cursor, 1U, 200, 39,
                                          &barrier_id) == MB_OK,
                "arm Home barrier before activating its subscription");
    generation = mb_worker_subscription_generation(worker);
    expect_true(mb_worker_set_subscription(worker, home,
                                           sizeof(home) / sizeof(home[0]),
                                           MB_FIXED_BLOCK_HOME) == MB_OK &&
                mb_worker_subscription_generation(worker) == generation + 1U,
                "Home subscription increments generation once");
    expect_true(mb_client_mock_wait_blocked(client, barrier_id, 1000U) == MB_OK,
                "Home first fast frame is the only blocked old request");
    generation = mb_worker_subscription_generation(worker);
    expect_true(mb_worker_set_subscription(worker, home,
                                           sizeof(home) / sizeof(home[0]),
                                           MB_FIXED_BLOCK_HOME) == MB_OK &&
                mb_worker_subscription_generation(worker) == generation,
                "identical Home subscription does not increment generation");
    expect_true(mb_worker_set_subscription(worker, home,
                                           sizeof(home) / sizeof(home[0]), 0U) == MB_OK &&
                mb_worker_subscription_generation(worker) == generation + 1U,
                "fixed mask change increments generation");
    generation = mb_worker_subscription_generation(worker);
    expect_true(mb_worker_set_subscription(worker, home,
                                           sizeof(home) / sizeof(home[0]),
                                           MB_FIXED_BLOCK_HOME) == MB_OK &&
                mb_worker_subscription_generation(worker) == generation + 1U,
                "restoring fixed mask increments generation");

    generation = mb_worker_subscription_generation(worker);
    home[0] = (int16_t)MB_COIL_201 + 1; /* Mutate caller storage after submit. */
    expect_true(mb_worker_set_subscription(worker, optional, 9U, 0U) == MB_OK &&
                mb_worker_subscription_generation(worker) == generation + 1U,
                "intermediate optional subscription increments generation");
    generation = mb_worker_subscription_generation(worker);
    expect_true(mb_worker_set_subscription(worker, welcome, 3U, 0U) == MB_OK &&
                mb_worker_subscription_generation(worker) == generation + 1U,
                "Welcome replaces Home with latest generation");
    expect_true(mb_worker_set_subscription(worker, &invalid, 1U, 0U) ==
                    MB_ERR_INVALID_ARG &&
                mb_worker_subscription_generation(worker) == generation + 1U,
                "invalid subscription leaves generation unchanged");
    expect_true(mb_client_mock_release_blocked(client, barrier_id) == MB_OK,
                "release one in-flight Home request");
    expect_true(mb_client_mock_wait_transaction(client, cursor, 1U, 209, 1,
                                                1000U, &tx) == MB_OK,
                "latest Welcome request follows in-flight Home frame");
    expect_true(mb_worker_copy_effective_plan(worker, plan,
                                              MB_MAX_EFFECTIVE_REQUESTS,
                                              &plan_count) == MB_OK,
                "copy effective plan after generation adoption");
    expect_true(plan_count == 6U &&
                plan_has_request(plan, plan_count, 1U, 209U, 1U, MB_POLL_FAST) &&
                plan_has_request(plan, plan_count, 1U, 217U, 2U, MB_POLL_FAST),
                "effective Worker plan is Welcome after caller mutation");
    expect_true(mb_client_mock_trace_copy_after(client, cursor, trace, 64U,
                                                &trace_count) == MB_OK,
                "copy post-switch trace");
    for(i = 0; i < (int)trace_count; ++i) {
        if(trace[i].fc == 1U && trace[i].pdu_addr == 209 && trace[i].count == 1) {
            saw_welcome = 1;
        }
        if(trace[i].fc == 1U && trace[i].pdu_addr == 200 && trace[i].count == 39) {
            home_frame_count += 1;
        }
        if(trace[i].fc == 1U && trace[i].pdu_addr == 230 && trace[i].count == 9) {
            saw_optional = 1;
        }
    }
    expect_true(saw_welcome && home_frame_count == 1 && !saw_optional,
                "post-switch trace contains Welcome, not intermediate Optional");
    mb_worker_stop(worker);
}

static void test_runtime_config(void)
{
    char path[160];
    char missing[160];
    char error[256];
    FILE *stream;
    mb_worker_config_t config;
    mb_runtime_config_storage_t storage;

    snprintf(path, sizeof(path), "/tmp/wash-panel-modbus-config-%ld.conf", (long)getpid());
    snprintf(missing, sizeof(missing), "/tmp/wash-panel-modbus-missing-%ld.conf", (long)getpid());
    unlink(path);
    unlink(missing);

    stream = fopen(path, "w");
    expect_true(stream != NULL, "create runtime config fixture");
    if(stream == NULL) return;
    fputs("# fixture\n"
          "device=/dev/ttyS4\n"
          "baud=9600\n"
          "parity=N\n"
          "data_bits=8\n"
          "stop_bits=1\n"
          "station=7\n"
          "address_base=0\n"
          "serial_mode=rs485\n"
          "rts_mode=none\n"
          "poll_fast_ms=250\n"
          "reconnect_min_ms=600\n"
          "reconnect_max_ms=9000\n"
          "max_retries=1\n"
          "allow_unconfirmed_writes=1\n", stream);
    fclose(stream);

    mb_worker_config_defaults(&config);
    expect_true(mb_runtime_config_load(path, &config, &storage, error, sizeof(error)) ==
                    MB_RUNTIME_CONFIG_OK,
                "load strict runtime config");
    expect_true(strcmp(config.client.device, "/dev/ttyS4") == 0 &&
                    config.client.baud_rate == 9600U && config.client.station == 7U &&
                    config.client.addr_base == 0U && config.fast_period_ms == 250U &&
                    config.reconnect_min_ms == 600U && config.reconnect_max_ms == 9000U &&
                    config.max_retries == 1U,
                "runtime config overrides worker defaults");

    stream = fopen(path, "w");
    if(stream != NULL) {
        fputs("baud=9600\nunknown_option=1\n", stream);
        fclose(stream);
    }
    mb_worker_config_defaults(&config);
    expect_true(mb_runtime_config_load(path, &config, &storage, error, sizeof(error)) ==
                    MB_RUNTIME_CONFIG_ERROR && strstr(error, "unknown key") != NULL,
                "runtime config rejects unknown keys");

    stream = fopen(path, "w");
    if(stream != NULL) {
        fputs("reconnect_min_ms=9000\nreconnect_max_ms=500\n", stream);
        fclose(stream);
    }
    mb_worker_config_defaults(&config);
    expect_true(mb_runtime_config_load(path, &config, &storage, error, sizeof(error)) ==
                    MB_RUNTIME_CONFIG_ERROR && strstr(error, "reconnect_max_ms") != NULL,
                "runtime config rejects inconsistent reconnect bounds");

    mb_worker_config_defaults(&config);
    expect_true(mb_runtime_config_load(missing, &config, &storage, error, sizeof(error)) ==
                    MB_RUNTIME_CONFIG_NOT_FOUND,
                "runtime config reports missing file distinctly");
    unlink(path);
}

static void test_alarm_quality(void)
{
    mb_snapshot_t snap;
    int point_id;

    memset(&snap, 0, sizeof(snap));
    point_id = mb_point_find(1, MB_AREA_HOLDING, MB_ALARM_MAIN_FIRST);
    expect_true(point_id >= 0, "find first alarm point");
    if(point_id < 0) {
        return;
    }

    snap.values[point_id] = 1U;
    snap.quality[point_id] = (uint8_t)MB_QUALITY_STALE;
    expect_true(mb_snapshot_alarm_active(&snap, 0) == -1,
                "stale alarm state is unknown");

    snap.quality[point_id] = (uint8_t)MB_QUALITY_GOOD;
    expect_true(mb_snapshot_alarm_active(&snap, 0) == 1,
                "good active alarm is reported");
    snap.values[point_id] = 0U;
    expect_true(mb_snapshot_alarm_active(&snap, 0) == 0,
                "good inactive alarm is reported");
}

static void test_mock_client(void)
{
    mb_client_storage_t storage;
    mb_client_config_t config;
    mb_client_t *client;
    uint8_t bits[4];
    uint16_t regs[4];
    int rc;

    mb_client_config_defaults(&config);
    client = mb_client_create(&storage, &config);
    expect_true(client != NULL, "mock client create");

    rc = mb_client_connect(client);
    expect_true(rc == MB_OK, "mock connect");

    mb_client_mock_set_bit(client, 0, 1);
    mb_client_mock_set_register(client, 10, 1234);

    rc = mb_client_read_bits(client, 0, 1, bits);
    expect_true(rc == MB_OK && bits[0] == 1, "mock read bit");

    rc = mb_client_read_registers(client, 10, 1, regs);
    expect_true(rc == MB_OK && regs[0] == 1234, "mock read reg");
    {
        const uint16_t wide_write[2] = {2U, 1U};
        uint16_t wide_read[2] = {0U, 0U};
        rc = mb_client_write_registers(client, 20, 2, wide_write);
        expect_true(rc == MB_OK, "mock FC16 write two registers");
        rc = mb_client_read_registers(client, 20, 2, wide_read);
        expect_true(rc == MB_OK && wide_read[0] == 2U && wide_read[1] == 1U,
                    "FC16 preserves UInt32 low-word-first order");
    }

    mb_client_mock_set_timeout(client, 1);
    rc = mb_client_read_bits(client, 0, 1, bits);
    expect_true(rc == MB_ERR_TIMEOUT, "mock timeout");

    mb_client_mock_set_timeout(client, 0);
    mb_client_mock_set_exception(client, 2);
    rc = mb_client_read_registers(client, 10, 1, regs);
    expect_true(rc == MB_ERR_EXCEPTION && mb_client_last_exception_code(client) == 2,
                "mock exception exposes the parsed code");
    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_client_read_registers(client, 10, 1, regs) == MB_ERR_TIMEOUT &&
                mb_client_last_exception_code(client) == 0,
                "later timeout cannot reuse the previous exception code");
    mb_client_mock_set_timeout(client, 0);

    mb_client_mock_set_exception(client, 0);
    mb_client_mock_set_online(client, 0);
    rc = mb_client_read_bits(client, 0, 1, bits);
    expect_true(rc == MB_ERR_NO_CONN, "mock offline");

    mb_client_destroy(client);
}

static void test_write_outcome_evidence(void)
{
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_client_t *client;
    mb_request_result_t result;
    mb_mock_transaction_t tx;
    uint64_t request = 0, press = 0, release = 0, cursor = 0;
    const int16_t feedback[] = {MB_COIL_251};
    unsigned code, i;
    expect_true(mb_write_classify_step(0, 1, MB_ERR_NO_CONN, 0) == MB_WRITE_NOT_ATTEMPTED &&
                mb_write_classify_step(0, 0, MB_OK, 0) == MB_WRITE_NOT_ATTEMPTED,
                "no attempted transaction cannot be a confirmed write");
    expect_true(mb_write_classify_step(1, 0, MB_OK, 0) == MB_WRITE_CONFIRMED &&
                mb_write_classify_step(1, 1, MB_ERR_TIMEOUT, 0) == MB_WRITE_UNCONFIRMED,
                "normal reply confirms a write; cancellation cannot undo an attempt");
    for(code = 0; code < 256; ++code) {
        int rejected = code == 1 || code == 2 || code == 3 || code == 6 || code == 10;
        expect_true(mb_write_classify_step(1, 0, MB_ERR_EXCEPTION, (uint8_t)code) ==
                    (rejected ? MB_WRITE_REJECTED : MB_WRITE_UNCONFIRMED),
                    "only explicit exception allowlist proves rejection");
    }
    for(i = 1; i <= 13; ++i)
        expect_true(mb_write_classify_step(1, 0, (mb_err_t)-(int)i, 0) == MB_WRITE_UNCONFIRMED,
                    "attempted error without affirmative rejection is unconfirmed");
    mb_worker_config_defaults(&config);
    config.fast_period_ms = config.normal_period_ms = config.slow_period_ms = 60000U;
    config.alarm_period_ms = config.stale_after_ms = 60000U;
    expect_true(mb_worker_start(&worker, &config) == MB_OK, "write evidence worker starts");
    if(worker == NULL) return;
    client = mb_worker_client(worker);
    expect_true(mb_client_mock_wait_transaction(client, 0, 3, 308, 3, 1000, &tx) == MB_OK,
                "write evidence worker initial alarm polling completes");
    for(code = 1; code <= 11; ++code) {
        mb_write_outcome_t expected;
        if(code == 9) continue; /* Reserved, not a defined Modbus exception. */
        expected = code == 1 || code == 2 || code == 3 || code == 6 || code == 10 ?
                   MB_WRITE_REJECTED : MB_WRITE_UNCONFIRMED;
        mb_client_mock_set_exception(client, (int)code);
        expect_true(mb_worker_request_write(worker, MB_COIL_51, 1, 0, MB_ORIGIN_UI, &request) == MB_OK &&
                    mb_worker_wait_idle(worker, 1000) == MB_OK, "exception write completes once");
        (void)mb_worker_query_request(worker, request, NULL, &result);
        expect_true(result.audit.step_result == MB_ERR_EXCEPTION &&
                    result.audit.step_exception_code == code && result.audit.operation_exception_code == code &&
                    result.audit.operation_outcome == expected,
                    "mock request stores the same standard exception and classification as RTU");
        mb_client_mock_set_exception(client, 0);
        (void)mb_client_mock_trace_cursor(client, &cursor);
        expect_true(mb_worker_set_subscription(worker, feedback, 1, 0) == MB_OK &&
                    mb_client_mock_wait_transaction(client, cursor, 1, 250, 15, 1000, &tx) == MB_OK,
                    "later successful poll replaces client transaction evidence");
        (void)mb_worker_query_request(worker, request, NULL, &result);
        expect_true(result.audit.step_exception_code == code && result.audit.operation_outcome == expected,
                    "later polling cannot overwrite per-request exception evidence");
        (void)mb_worker_set_subscription(worker, NULL, 0, 0);
    }
    mb_client_mock_set_exception(client, 2);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &press) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "pair begins with an explicitly rejected ON");
    mb_client_mock_set_exception(client, 0);
    for(i = 0; i <= MB_WORKER_RESULT_CAPACITY; ++i) {
        expect_true(mb_worker_request_write(worker, MB_COIL_51, i % 2, 0, MB_ORIGIN_UI, NULL) == MB_OK &&
                    mb_worker_wait_idle(worker, 1000) == MB_OK, "independent writes may evict ON history");
    }
    (void)mb_worker_query_request(worker, press, NULL, &result);
    expect_true(result.state == MB_REQUEST_EXPIRED, "ON audit has actually expired before OFF");
    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &release) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "OFF still attempted after rejected ON");
    (void)mb_worker_query_request(worker, release, NULL, &result);
    expect_true(result.audit.result == MB_ERR_EXCEPTION && result.audit.step_result == MB_ERR_TIMEOUT &&
                result.audit.operation_outcome == MB_WRITE_UNCONFIRMED &&
                result.audit.operation_error == MB_ERR_TIMEOUT && result.audit.operation_exception_code == 0,
                "OFF unknown dominates rejected ON without changing legacy first error");
    mb_client_mock_set_timeout(client, 0);
    mb_client_mock_set_exception(client, 5);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &press) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "ON accepted-in-progress exception is unconfirmed");
    mb_client_mock_set_exception(client, 0);
    for(i = 0; i <= MB_WORKER_RESULT_CAPACITY; ++i) {
        expect_true(mb_worker_request_write(worker, MB_COIL_51, i % 2, 0, MB_ORIGIN_UI, NULL) == MB_OK &&
                    mb_worker_wait_idle(worker, 1000) == MB_OK, "unconfirmed ON survives unrelated history wrap");
    }
    (void)mb_worker_query_request(worker, press, NULL, &result);
    expect_true(result.state == MB_REQUEST_EXPIRED, "unconfirmed ON no longer depends on query history");
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &release) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "OFF receives its normal write reply");
    (void)mb_worker_query_request(worker, release, NULL, &result);
    expect_true(result.audit.step_result == MB_OK && result.audit.step_exception_code == 0 &&
                result.audit.operation_outcome == MB_WRITE_UNCONFIRMED &&
                result.audit.operation_error == MB_ERR_EXCEPTION && result.audit.operation_exception_code == 5,
                "confirmed OFF retains unconfirmed ON exception as whole-pair evidence");
    mb_worker_stop(worker);
}

static const mb_release_evidence_t *find_release(const mb_release_evidence_t *report,
                                                 size_t count, int point)
{
    size_t i;
    for(i = 0; i < count; ++i) if(report[i].point_id == point) return &report[i];
    return NULL;
}

static void *wake_worker_wait(void *argument)
{
    mb_worker_t *worker = argument;
    uint64_t deadline = wash_monotonic_ms() + 300U;
    const int16_t point = MB_COIL_210;
    unsigned iteration = 0;
    while(wash_monotonic_ms() < deadline) {
        (void)mb_worker_set_subscription(worker, iteration % 2 ? &point : NULL,
                                         iteration % 2 ? 1 : 0, 0);
        ++iteration;
        usleep(1000);
    }
    return NULL;
}

static void test_worker_release_report(void)
{
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_client_t *client;
    mb_request_result_t result;
    mb_mock_transaction_t tx;
    mb_release_evidence_t report[MB_POINT_COUNT];
    const mb_release_evidence_t *entry;
    uint64_t on = 0, off = 0, newer_on = 0, second_on = 0, second_off = 0;
    uint64_t cursor = 0, barrier = 0, next_barrier = 0, rejected = 99;
    size_t count = 99;
    unsigned i;
    mb_worker_config_defaults(&config);
    config.fast_period_ms = config.normal_period_ms = config.slow_period_ms = 60000U;
    config.alarm_period_ms = config.stale_after_ms = 60000U;
    expect_true(mb_worker_start(&worker, &config) == MB_OK, "release report worker starts");
    if(worker == NULL) return;
    client = mb_worker_client(worker);
    expect_true(mb_client_mock_wait_transaction(client, 0, 3, 308, 3, 1000, &tx) == MB_OK,
                "release report starts after initial alarm reads");
    expect_true(mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK && count == 0,
                "new worker has no invented release obligations");
    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &on) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "timed out ON still creates a release obligation");
    expect_true(mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK &&
                count == 1 && report[0].press_request_id == on && report[0].release_request_id == 0 &&
                report[0].state == MB_REQUEST_NOT_FOUND,
                "release report explicitly says no OFF has been accepted yet");
    mb_client_mock_set_timeout(client, 0);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &off) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "normal OFF follows uncertain ON");
    (void)mb_worker_query_request(worker, off, NULL, &result);
    expect_true(result.audit.result == MB_ERR_TIMEOUT && result.audit.step_result == MB_OK &&
                mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK && count == 0,
                "release confirmation uses OFF step, independently from failed pair result");
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &on) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "next ON creates a new obligation");
    mb_client_mock_set_exception(client, 2);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &off) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "rejected OFF leaves the queue idle");
    expect_true(mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK &&
                count == 1 && report[0].press_request_id == on && report[0].release_request_id == off &&
                report[0].state == MB_REQUEST_COMPLETED && report[0].sent && !report[0].cancelled &&
                report[0].step_result == MB_ERR_EXCEPTION && report[0].step_exception_code == 2 &&
                report[0].outcome == MB_WRITE_REJECTED,
                "idle queue retains exact rejected OFF evidence");
    mb_client_mock_set_exception(client, 0);
    for(i = 0; i <= MB_WORKER_RESULT_CAPACITY; ++i)
        expect_true(mb_worker_request_write(worker, MB_COIL_51, i % 2, 0, MB_ORIGIN_UI, NULL) == MB_OK &&
                    mb_worker_wait_idle(worker, 1000) == MB_OK, "unrelated writes wrap result history");
    (void)mb_worker_query_request(worker, off, NULL, &result);
    expect_true(result.state == MB_REQUEST_EXPIRED &&
                mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK &&
                count == 1 && report[0].release_request_id == off && report[0].step_exception_code == 2,
                "release evidence survives result-history eviction");
    expect_true(mb_worker_request_write(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, NULL) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK &&
                mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK && count == 1,
                "ordinary write zero cannot erase a tracked momentary release");
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &newer_on) == MB_OK &&
                mb_worker_request_write_edge(worker, MB_COIL_64, 1, 1, MB_ORIGIN_UI, &second_on) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "new ON and another point are tracked separately");
    expect_true(mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK && count == 2,
                "new ON never clears the prior point obligation");
    entry = find_release(report, count, MB_COIL_65);
    expect_true(entry != NULL && entry->press_request_id == newer_on && entry->release_request_id == 0,
                "new ON records the current press awaiting a matching OFF");
    expect_true(mb_worker_copy_pending_releases(worker, report, 1, &count) == MB_ERR_RANGE && count == 2 &&
                mb_worker_copy_pending_releases(worker, NULL, 0, &count) == MB_ERR_RANGE && count == 2,
                "undersized release reports disclose truncation and the full count");
    expect_true(mb_worker_begin_shutdown(worker) == MB_OK && mb_worker_begin_shutdown(worker) == MB_OK,
                "closing admission is idempotent");
    expect_true(mb_worker_request_write(worker, MB_COIL_51, 1, 0, MB_ORIGIN_UI, &rejected) == MB_ERR_BUSY && !rejected,
                "shutdown rejects new ordinary writes without assigning an ID");
    rejected = 99;
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_51, 1, 1, MB_ORIGIN_UI, &rejected) == MB_ERR_BUSY && !rejected,
                "shutdown rejects new presses");
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_51, 0, 1, MB_ORIGIN_UI, NULL) == MB_ERR_BUSY &&
                mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_ERR_BUSY,
                "shutdown admits only an outstanding press's same-source OFF");
    (void)mb_client_mock_trace_cursor(client, &cursor);
    expect_true(mb_client_mock_block_next(client, cursor, 5, 64, 1, &barrier) == MB_OK &&
                mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &off) == MB_OK &&
                mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK &&
                mb_worker_request_write_edge(worker, MB_COIL_64, 0, 1, MB_ORIGIN_UI, &second_off) == MB_OK,
                "shutdown still accepts necessary OFF for both existing presses");
    (void)mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count);
    entry = find_release(report, count, MB_COIL_65);
    expect_true(entry != NULL && entry->state == MB_REQUEST_RUNNING && entry->release_request_id == off &&
                entry->outcome == MB_WRITE_UNCONFIRMED,
                "in-flight OFF stays in release report");
    entry = find_release(report, count, MB_COIL_64);
    expect_true(entry != NULL && entry->state == MB_REQUEST_QUEUED && entry->release_request_id == second_off &&
                entry->outcome == MB_WRITE_UNCONFIRMED,
                "queued OFF stays in release report after UI has let go");
    expect_true(mb_worker_wait_idle(worker, 5) == MB_ERR_TIMEOUT,
                "waiting budget expiration does not invent an OFF result");
    {
        pthread_t waking;
        int created = pthread_create(&waking, NULL, wake_worker_wait, worker);
        expect_true(created == 0, "worker wait wakeup storm starts");
        if(!created) {
            uint64_t started = wash_monotonic_ms();
            int waited = mb_worker_wait_idle(worker, 60);
            uint64_t elapsed = wash_monotonic_ms() - started;
            expect_true(waited == MB_ERR_TIMEOUT && elapsed >= 45 && elapsed < 200,
                        "worker idle budget survives repeated condition notifications");
            (void)pthread_join(waking, NULL);
        }
    }
    expect_true(mb_client_mock_release_and_block_next(client, barrier, 5, 63, 1, &next_barrier) == MB_OK &&
                mb_client_mock_wait_blocked(client, next_barrier, 1000) == MB_OK,
                "first OFF finishes normally while the second remains pending");
    expect_true(mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK && count == 1 &&
                report[0].point_id == MB_COIL_64 && report[0].press_request_id == second_on,
                "one confirmed OFF clears only its own point");
    mb_client_mock_set_timeout(client, 1);
    (void)mb_client_mock_release_blocked(client, next_barrier);
    expect_true(mb_worker_wait_idle(worker, 1000) == MB_OK &&
                mb_worker_copy_pending_releases(worker, report, MB_POINT_COUNT, &count) == MB_OK && count == 1 &&
                report[0].state == MB_REQUEST_COMPLETED && report[0].step_result == MB_ERR_TIMEOUT &&
                report[0].outcome == MB_WRITE_UNCONFIRMED,
                "failed OFF remains unconfirmed even when all accepted writes have finished");
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_64, 0, 1, MB_ORIGIN_UI, NULL) == MB_ERR_BUSY,
                "shutdown does not create a second attempt for a completed failed OFF");
    mb_worker_stop(worker);
}

static void test_worker_queue_policy(void)
{
    uint8_t priorities[] = {0U, 1U, 1U, 0U};
    uint8_t fair_priorities[11] = {0U, 1U, 1U, 1U, 1U, 1U, 1U, 1U, 1U, 1U, 1U};
    uint8_t full_priorities[MB_WORKER_QUEUE_CAPACITY + 1U];
    int order[MB_WORKER_QUEUE_CAPACITY + 1U];
    size_t accepted = 0U;
    int first_edge = -1;
    int second_edge = -1;
    mb_err_t momentary_result = MB_OK;
    size_t i;

    expect_true(mb_worker_test_queue_sequence(priorities, 4U, order, 4U,
                                               &accepted) == MB_OK &&
                accepted == 4U && order[0] == 1 && order[1] == 2 &&
                order[2] == 0 && order[3] == 3,
                "worker queue is stable FIFO within priority classes");
    expect_true(mb_worker_test_queue_sequence(fair_priorities, 11U, order, 11U,
                                               &accepted) == MB_OK &&
                accepted == 11U && order[0] == 1 && order[7] == 8 &&
                order[8] == 0 && order[9] == 9 && order[10] == 10,
                "normal request runs after bounded high-priority burst");
    memset(full_priorities, 0, sizeof(full_priorities));
    expect_true(mb_worker_test_queue_sequence(full_priorities,
                                               MB_WORKER_QUEUE_CAPACITY + 1U,
                                               order, MB_WORKER_QUEUE_CAPACITY + 1U,
                                               &accepted) == MB_ERR_QUEUE_FULL &&
                accepted == MB_WORKER_QUEUE_CAPACITY,
                "full worker queue rejects without overwriting requests");
    for(i = 0U; i < accepted; ++i) {
        if(order[i] != (int)i) {
            expect_true(0, "queue-full rejection preserved accepted FIFO order");
            return;
        }
    }
    expect_true(1, "queue-full rejection preserved accepted FIFO order");
    expect_true(mb_worker_test_release_reservation(
                    &accepted, &first_edge, &second_edge) == MB_OK &&
                accepted == MB_WORKER_QUEUE_CAPACITY - 2U &&
                first_edge == 1 && second_edge == 0,
                "point-bound momentary reservation preserves ON/OFF in a full queue");
    expect_true(mb_worker_test_momentary_result(
                    MB_ERR_TIMEOUT, MB_OK, &momentary_result) == MB_OK &&
                momentary_result == MB_ERR_TIMEOUT,
                "failed momentary ON is preserved through successful OFF");
    expect_true(mb_worker_test_momentary_result(
                    MB_OK, MB_ERR_IO, &momentary_result) == MB_OK &&
                momentary_result == MB_ERR_IO,
                "failed momentary OFF remains the final result");
}

static void test_worker_and_write_deny(void)
{
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_snapshot_t snap;
    int rc;
    int i;

    mb_worker_config_defaults(&config);
    config.reconnect_min_ms = 0U;
    expect_true(mb_worker_start(&worker, &config) == MB_ERR_INVALID_ARG && worker == NULL,
                "worker rejects invalid zero reconnect period");
    mb_worker_config_defaults(&config);
    config.fast_period_ms = 5000U;
    config.normal_period_ms = 5000U;
    config.slow_period_ms = 5000U;
    config.alarm_period_ms = 5000U;
    config.stale_after_ms = 10000U;
    rc = mb_worker_start(&worker, &config);
    expect_true(rc == MB_OK && worker != NULL, "worker start");

    {
        int point_id = mb_point_find(1, MB_AREA_HOLDING, 211);
        int16_t active_point = (int16_t)point_id;
        int16_t invalid_point = (int16_t)MB_POINT_COUNT;
        expect_true(point_id >= 0, "find page subscription point");
        expect_true(mb_worker_set_subscription(worker, &active_point, 1U, 0U) == MB_OK,
                    "set active page points");
        expect_true(mb_worker_set_subscription(worker, &invalid_point, 1U, 0U) == MB_ERR_INVALID_ARG,
                    "reject invalid active page point");
    }

    /* Allow mock to poll a few times. */
    for(i = 0; i < 40; ++i) {
        usleep(50 * 1000);
        mb_worker_get_snapshot(worker, &snap);
        if(snap.data_valid) {
            break;
        }
    }
    expect_true(snap.link == MB_LINK_ONLINE || snap.data_valid, "worker online or valid");
    {
        mb_snapshot_t idle_start;
        mb_snapshot_t idle_end;
        int16_t wake_point = (int16_t)MB_HR_257;
        int woke = 0;
        usleep(50 * 1000);
        (void)mb_worker_get_snapshot(worker, &idle_start);
        usleep(100 * 1000);
        (void)mb_worker_get_snapshot(worker, &idle_end);
        expect_true(idle_end.seq == idle_start.seq,
                    "worker sleeps until deadline instead of fixed 20ms churn");
        expect_true(mb_worker_set_subscription(worker, &wake_point, 1U, 0U) == MB_OK,
                    "subscription update accepted for wake test");
        for(i = 0; i < 10; ++i) {
            usleep(10 * 1000);
            (void)mb_worker_get_snapshot(worker, &idle_end);
            if(idle_end.seq != idle_start.seq) {
                woke = 1;
                break;
            }
        }
        expect_true(woke, "subscription condition signal wakes worker before deadline");
        snap = idle_end;
    }
    {
        int64_t value = -1;
        mb_quality_t quality = MB_QUALITY_BAD;
        expect_true(mb_snapshot_get_value(&snap, 1, MB_AREA_HOLDING, 211,
                                          &value, &quality) == MB_OK &&
                    quality == MB_QUALITY_GOOD && value == 12345,
                    "UInt32 4X211 combines two Modbus registers");
        expect_true(snap.point_updated_ms[MB_HR_211] > 0U,
                    "point snapshot records its own update time");
    }

    /* Capture plan should populate alarm 4X261 from mock injection. */
    {
        int act = mb_snapshot_alarm_active(&snap, 0);
        expect_true(act == 1, "alarm index0 (4X261) active from mock");
        expect_true(mb_snapshot_active_alarm_count(&snap) >= 1U, "active alarm count >= 1");
    }

    /* An acknowledged write is independent of subsequently observed state. */
    {
        static const struct {
            int point_id;
            int32_t value;
            uint8_t fc;
            int pdu;
            int count;
        } writes[] = {
            {MB_COIL_1, 1, 5U, 0, 1},
            {MB_HR_3, 1234, 6U, 2, 1},
            {MB_HR_21, 65538, 16U, 20, 2},
        };
        const int16_t feedback_points[] = {MB_COIL_201, MB_HR_221};
        mb_client_t *client = mb_worker_client(worker);
        mb_snapshot_t before;
        mb_snapshot_t after;
        mb_request_result_t result;
        mb_mock_transaction_t trace[8];
        size_t trace_count = 0U;
        uint64_t cursor = 0U;
        uint32_t reads_before;
        size_t w;

        mb_client_mock_set_bit(client, 200, 0);
        mb_client_mock_set_register(client, 220, 5U);
        mb_client_mock_set_register(client, 221, 1U);
        expect_true(mb_worker_set_subscription(worker, feedback_points, 2U, 0U) == MB_OK,
                    "subscribe to independent feedback before command test");
        for(i = 0; i < 100; ++i) {
            (void)mb_worker_get_snapshot(worker, &before);
            if(before.quality[MB_COIL_201] == MB_QUALITY_GOOD &&
               before.values[MB_COIL_201] == 0U &&
               before.quality[MB_HR_221] == MB_QUALITY_GOOD &&
               before.values[MB_HR_221] == 65541U) break;
            usleep(10000);
        }
        expect_true(i < 100, "polls publish deliberately mismatching feedback values");
        reads_before = mb_client_mock_read_call_count(client);
        (void)mb_client_mock_trace_cursor(client, &cursor);
        for(w = 0U; w < sizeof(writes) / sizeof(writes[0]); ++w) {
            uint64_t request_id = 0U;
            rc = mb_worker_request_write(worker, writes[w].point_id, writes[w].value,
                                         0, MB_ORIGIN_DIAGNOSTIC, &request_id);
            expect_true(rc == MB_OK && request_id != 0U,
                        "mapped coil or parameter write is accepted and receives an ID");
            expect_true(mb_worker_wait_idle(worker, 1000U) == MB_OK,
                        "write completes without waiting for feedback to match");
            memset(&result, 0, sizeof(result));
            (void)mb_worker_query_request(worker, request_id, NULL, &result);
            expect_true(result.state == MB_REQUEST_COMPLETED &&
                        result.audit.result == MB_OK &&
                        result.audit.new_value == writes[w].value,
                        "normal write response succeeds without claiming feedback confirmation");
        }
        (void)mb_worker_get_snapshot(worker, &after);
        expect_true(mb_client_mock_read_call_count(client) == reads_before,
                    "FC05, FC06 and FC16 add no command or feedback reads");
        for(w = 0U; w < sizeof(writes) / sizeof(writes[0]); ++w) {
            int point_id = writes[w].point_id;
            expect_true(after.values[point_id] == before.values[point_id] &&
                        after.quality[point_id] == before.quality[point_id] &&
                        after.point_updated_ms[point_id] == before.point_updated_ms[point_id],
                        "write acknowledgement cannot fabricate a command snapshot");
        }
        for(w = 0U; w < sizeof(feedback_points) / sizeof(feedback_points[0]); ++w) {
            int point_id = feedback_points[w];
            expect_true(after.values[point_id] == before.values[point_id] &&
                        after.quality[point_id] == before.quality[point_id] &&
                        after.point_updated_ms[point_id] == before.point_updated_ms[point_id],
                        "write acknowledgement preserves independently observed feedback");
        }
        expect_true(mb_client_mock_trace_copy_after(client, cursor, trace, 8U,
                                                    &trace_count) == MB_OK &&
                    trace_count == sizeof(writes) / sizeof(writes[0]),
                    "each accepted write produces exactly one wire transaction");
        for(w = 0U; w < trace_count && w < sizeof(writes) / sizeof(writes[0]); ++w) {
            expect_true(trace[w].fc == writes[w].fc &&
                        trace[w].pdu_addr == writes[w].pdu &&
                        trace[w].count == writes[w].count && trace[w].result == MB_OK,
                        "write trace preserves FC05, FC06 and FC16 addresses and quantities");
        }
    }
    {
        mb_client_t *client = mb_worker_client(worker);
        mb_write_audit_t before;
        mb_write_audit_t audit;
        mb_write_audit_t momentary_audit;
        mb_snapshot_t edge_before;
        mb_snapshot_t edge_snapshot;
        (void)mb_worker_get_snapshot(worker, &edge_before);
        uint32_t reads_before = mb_client_mock_read_call_count(client);
        (void)mb_worker_last_write_audit(worker, &before);
        expect_true(mb_worker_request_write_edge(
                        worker, MB_HR_21, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_ERR_NOT_SUPPORTED,
                    "momentary edge rejects non-Boolean register points");
        expect_true(mb_worker_request_write_edge(
                        worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                    mb_worker_request_write_edge(
                        worker, MB_COIL_65, 0, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK,
                    "momentary ON/OFF edges are queued");
        expect_true(mb_worker_wait_idle(worker, 1000U) == MB_OK,
                    "orderly shutdown wait drains accepted momentary edges");
        memset(&audit, 0, sizeof(audit));
        for(i = 0; i < 30; ++i) {
            usleep(10 * 1000);
            (void)mb_worker_last_write_audit(worker, &audit);
            if(audit.valid && audit.seq >= before.seq + 2U) break;
        }
        (void)mb_worker_get_snapshot(worker, &edge_snapshot);
        expect_true(audit.valid && audit.seq >= before.seq + 2U &&
                    audit.result == MB_OK && audit.is_momentary &&
                    audit.point_id == MB_COIL_65 &&
                    audit.new_value == 0,
                    "momentary release edge completes after press edge");
        expect_true(mb_client_mock_read_call_count(client) == reads_before,
                    "momentary edges add no FC01 command readback");
        expect_true(edge_snapshot.quality[MB_COIL_65] == edge_before.quality[MB_COIL_65] &&
                    edge_snapshot.values[MB_COIL_65] == edge_before.values[MB_COIL_65] &&
                    edge_snapshot.point_updated_ms[MB_COIL_65] ==
                        edge_before.point_updated_ms[MB_COIL_65],
                    "momentary acknowledgement does not fabricate a command snapshot");
        memset(&momentary_audit, 0, sizeof(momentary_audit));
        expect_true(mb_worker_last_momentary_audit(
                        worker, &momentary_audit) == MB_OK &&
                    momentary_audit.valid && momentary_audit.is_momentary &&
                    momentary_audit.new_value == 0,
                    "completed momentary audit is published separately");
        {
            uint32_t momentary_seq = momentary_audit.seq;
            expect_true(mb_worker_request_write(
                            worker, MB_COIL_1, 0, 0, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                        mb_worker_wait_idle(worker, 1000U) == MB_OK,
                        "unrelated write completes after momentary release");
            expect_true(mb_worker_last_momentary_audit(
                            worker, &momentary_audit) == MB_OK &&
                        momentary_audit.seq == momentary_seq &&
                        momentary_audit.point_id == MB_COIL_65,
                        "unrelated write cannot overwrite momentary result");
        }
    }
    /* Retryable read faults are retried exactly within the configured budget. */
    {
        mb_client_t *client = mb_worker_client(worker);
        int16_t retry_point = (int16_t)MB_HR_258;
        uint32_t calls_before = mb_client_mock_read_call_count(client);
        uint32_t failures_before = snap.failure_count;
        int recovered = 0;
        mb_client_mock_set_transient_read_failures(client, 2U, MB_ERR_TIMEOUT);
        (void)mb_worker_set_subscription(worker, &retry_point, 1U, 0U);
        for(i = 0; i < 20; ++i) {
            usleep(10 * 1000);
            (void)mb_worker_get_snapshot(worker, &snap);
            if(mb_client_mock_read_call_count(client) >= calls_before + 3U &&
               snap.data_valid) {
                recovered = 1;
                break;
            }
        }
        expect_true(recovered && snap.failure_count == failures_before,
                    "worker recovers from two transient reads within max_retries=2");
        expect_true(snap.quality[MB_HR_258] == MB_QUALITY_GOOD,
                    "a read that succeeds on retry leaves the point GOOD");

        calls_before = mb_client_mock_read_call_count(client);
        failures_before = snap.failure_count;
        {
            uint32_t reconnect_before = snap.reconnect_count;
            int16_t force_point = (int16_t)MB_HR_257;
            mb_client_mock_set_transient_read_failures(client, 3U, MB_ERR_TIMEOUT);
            (void)mb_worker_set_subscription(worker, &force_point, 1U, 0U);
            for(i = 0; i < 50; ++i) {
                usleep(10000);
                (void)mb_worker_get_snapshot(worker, &snap);
                if(snap.failure_count > failures_before) break;
            }
            expect_true(mb_client_mock_read_call_count(client) >= calls_before + 3U &&
                        snap.failure_count > failures_before &&
                        snap.reconnect_count == reconnect_before,
                        "three read failures do not close the UART");
            expect_true(snap.quality[MB_HR_257] == MB_QUALITY_BAD,
                        "a read that exhausts its retries marks the point BAD");
        }
    }

    rc = mb_worker_request_write(worker, -1, 0, 0, MB_ORIGIN_DIAGNOSTIC, NULL);
    expect_true(rc == MB_ERR_INVALID_ARG, "invalid point id");

    mb_worker_stop(worker);
}

/* Quiescent polling plus exact transaction barriers makes wire outcomes
 * deterministic without reading worker-private state or using synthetic counts. */
static void test_communication_health(void)
{
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_snapshot_t snap;
    mb_client_t *client;
    mb_mock_transaction_t tx;
    mb_write_audit_t audit;
    uint64_t barrier = 0U, cursor = 0U, cancelled_id = 0U;
    uint32_t reconnects;
    unsigned n;
    mb_worker_config_defaults(&config);
    config.fast_period_ms = config.normal_period_ms = 60000U;
    config.slow_period_ms = config.alarm_period_ms = 60000U;
    config.stale_after_ms = 60000U;
    expect_true(mb_worker_start(&worker, &config) == MB_OK, "health worker starts");
    if(worker == NULL) return;
    client = mb_worker_client(worker);
    expect_true(mb_client_mock_wait_transaction(client, 0U, 3U, 308, 3,
                                                1000U, &tx) == MB_OK,
                "health fixture finishes initial alarm polling");
    usleep(10000);
    (void)mb_worker_get_snapshot(worker, &snap);
    reconnects = snap.reconnect_count;
    expect_true(snap.link == MB_LINK_ONLINE && snap.consecutive_failures == 0U,
                "successful read establishes online state");

    /* Reserve OFF before faults; it must remain admissible while offline. */
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                mb_worker_wait_idle(worker, 1000U) == MB_OK, "reserve release before outage");
    mb_client_mock_set_timeout(client, 1);
    for(n = 1U; n <= 10U; ++n) {
        if(n == 10U) {
            (void)mb_client_mock_trace_cursor(client, &cursor);
            expect_true(mb_client_mock_block_next(client, cursor, 5U, 64, 1, &barrier) == MB_OK,
                        "block tenth failing write before it completes");
        }
        expect_true(mb_worker_request_write(worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK,
                    "write admitted before offline threshold");
        if(n == 10U) {
            expect_true(mb_client_mock_wait_blocked(client, barrier, 1000U) == MB_OK,
                        "tenth write is in flight");
            expect_true(mb_worker_request_write(worker, MB_COIL_64, 1, 1, MB_ORIGIN_DIAGNOSTIC, &cancelled_id) == MB_OK,
                        "queue ordinary command before outage");
            {
                int queued;
                do {
                    queued = mb_worker_request_write(worker, MB_COIL_64, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL);
                } while(queued == MB_OK);
                expect_true(queued == MB_ERR_QUEUE_FULL, "fill queue behind in-flight failure");
                uint64_t rejected_id = 123;
                expect_true(mb_worker_request_write(worker, MB_COIL_64, 1, 1, MB_ORIGIN_DIAGNOSTIC, &rejected_id) == MB_ERR_QUEUE_FULL && rejected_id == 0,
                            "queue rejection does not allocate an ID");
                expect_true(mb_worker_request_write(worker, MB_HR_261, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_ERR_DENIED,
                            "read-only point rejected locally");
                (void)mb_worker_get_snapshot(worker, &snap);
                expect_true(snap.consecutive_failures == 9U,
                            "queue-full and policy rejection do not count as attempts");
            }
            (void)mb_client_mock_release_blocked(client, barrier);
        }
        expect_true(mb_worker_wait_idle(worker, 1000U) == MB_OK, "failed writes complete");
        (void)mb_worker_get_snapshot(worker, &snap);
        expect_true(snap.consecutive_failures == n &&
                    snap.link == (n >= 10U ? MB_LINK_DISCONNECTED :
                                  n >= 3U ? MB_LINK_DEGRADED : MB_LINK_ONLINE),
                    "wire failures publish exact 3/10 thresholds");
        expect_true(snap.reconnect_count == reconnects, "timeout does not reopen UART");
    }
    mb_request_result_t cancelled;
    (void)mb_worker_query_request(worker, cancelled_id, NULL, &cancelled);
    expect_true(cancelled.state == MB_REQUEST_COMPLETED && cancelled.audit.cancelled &&
                cancelled.audit.result == MB_ERR_NO_CONN, "offline cancellation retained by ID");
    (void)mb_worker_last_write_audit(worker, &audit);
    expect_true(audit.point_id == MB_COIL_64 && audit.result == MB_ERR_NO_CONN,
                "queued ordinary command canceled at outage");
    expect_true(mb_worker_request_write(worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_ERR_NO_CONN,
                "offline rejects new ordinary commands");
    expect_true(mb_worker_request_write(worker, -1, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_ERR_INVALID_ARG,
                "invalid local request rejected");
    (void)mb_worker_get_snapshot(worker, &snap);
    expect_true(snap.consecutive_failures == 10U, "local rejection is not a wire failure");
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                mb_worker_wait_idle(worker, 1000U) == MB_OK, "offline still attempts reserved OFF");
    (void)mb_worker_get_snapshot(worker, &snap);
    expect_true(snap.consecutive_failures == 11U, "failed OFF counts as one wire attempt");
    (void)mb_worker_last_momentary_audit(worker, &audit);
    expect_true(audit.result == MB_ERR_TIMEOUT, "failed release remains visible");

    /* One probe, not a three-attempt burst, then recovery on one reply. */
    (void)mb_client_mock_trace_cursor(client, &cursor);
    expect_true(mb_client_mock_wait_transaction(client, cursor, 3U, 260, 16,
                                                1500U, &tx) == MB_OK,
                "offline probes the first existing alarm block");
    usleep(20000);
    (void)mb_worker_get_snapshot(worker, &snap);
    expect_true(snap.consecutive_failures == 12U, "offline probe has no additional retries");
    mb_client_mock_set_timeout(client, 0);
    for(n = 0U; n < 150U; ++n) {
        usleep(10000);
        (void)mb_worker_get_snapshot(worker, &snap);
        if(snap.link == MB_LINK_ONLINE && snap.consecutive_failures == 0U) break;
    }
    expect_true(snap.link == MB_LINK_ONLINE && snap.consecutive_failures == 0U,
                "one successful probe restores online state");
    expect_true(snap.quality[MB_COIL_65] != MB_QUALITY_GOOD,
                "recovery does not make an unread command value fresh");
    {
        mb_mock_transaction_t trace[64];
        size_t count = 0U, i;
        (void)mb_client_mock_trace_copy_after(client, cursor, trace, 64U, &count);
        for(i = 0U; i < count; ++i)
            expect_true(!(trace[i].fc == 5U && trace[i].pdu_addr == 63),
                        "canceled command is never replayed");
    }
    /* A legal exception is a reply, although the requested operation failed. */
    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_worker_request_write(worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                mb_worker_wait_idle(worker, 1000U) == MB_OK, "seed failure before exception");
    mb_client_mock_set_timeout(client, 0);
    mb_client_mock_set_exception(client, 2);
    expect_true(mb_worker_request_write(worker, MB_COIL_65, 1, 1, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                mb_worker_wait_idle(worker, 1000U) == MB_OK, "receive Modbus exception");
    (void)mb_worker_get_snapshot(worker, &snap);
    (void)mb_worker_last_write_audit(worker, &audit);
    expect_true(snap.link == MB_LINK_ONLINE && snap.consecutive_failures == 0U &&
                audit.result == MB_ERR_EXCEPTION, "exception clears communication streak only");
    mb_worker_stop(worker);
}

static void test_request_results(void)
{
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_client_t *client;
    mb_mock_transaction_t tx;
    uint64_t barrier, cursor = 0, blocker = 0, a = 0, b = 0, on = 0, off = 0, id = 0, first_history = 0;
    mb_request_result_t result;
    mb_request_origin_t diagnostic = MB_ORIGIN_DIAGNOSTIC;
    mb_request_origin_t other = MB_ORIGIN_UI;
    unsigned i;
    mb_worker_config_defaults(&config);
    config.fast_period_ms = config.normal_period_ms = 60000;
    config.slow_period_ms = config.alarm_period_ms = 60000;
    config.stale_after_ms = 60000;
    expect_true(mb_worker_start(&worker, &config) == MB_OK, "request worker starts");
    if(!worker) return;
    client = mb_worker_client(worker);
    (void)mb_client_mock_wait_transaction(client, 0, 3, 308, 3, 1000, &tx);
    (void)mb_client_mock_trace_cursor(client, &cursor);
    (void)mb_client_mock_block_next(client, cursor, 5, 64, 1, &barrier);
    expect_true(mb_worker_request_write(worker, MB_COIL_65, 1, 0, MB_ORIGIN_DIAGNOSTIC, &blocker) == MB_OK && blocker,
                "accepted request receives ID");
    expect_true(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK, "running request blocked");
    (void)mb_worker_query_request(worker, blocker, NULL, &result);
    expect_true(result.state == MB_REQUEST_RUNNING, "query running");
    expect_true(mb_worker_request_write(worker, MB_COIL_64, 1, 0, MB_ORIGIN_UI, &a) == MB_OK && a > blocker,
                "UI A receives distinct ID");
    expect_true(mb_worker_request_write(worker, MB_COIL_64, 0, 1, diagnostic, &b) == MB_OK && b > a,
                "diagnostic B receives distinct ID for same point");
    (void)mb_worker_query_request(worker, a, NULL, &result);
    expect_true(result.state == MB_REQUEST_QUEUED, "query queued");
    (void)mb_worker_query_request(worker, b, &other, &result);
    expect_true(result.state == MB_REQUEST_NOT_FOUND, "queued request ownership enforced");
    id = 999;
    expect_true(mb_worker_request_write(worker, -1, 0, 0, MB_ORIGIN_UI, &id) != MB_OK && id == 0,
                "immediate rejection clears ID");
    /* Hold B while A remains queued, then release all before a UI refresh. */
    (void)mb_client_mock_release_blocked(client, barrier);
    expect_true(mb_worker_wait_idle(worker, 1000) == MB_OK, "interleaved writes complete");
    (void)mb_worker_query_request(worker, b, &diagnostic, &result);
    expect_true(result.state == MB_REQUEST_COMPLETED && result.audit.new_value == 0,
                "diagnostic B result retained");
    (void)mb_worker_query_request(worker, a, NULL, &result);
    expect_true(result.state == MB_REQUEST_COMPLETED && result.audit.new_value == 1,
                "UI A result retained after several completions");

    (void)mb_client_mock_trace_cursor(client, &cursor);
    (void)mb_client_mock_block_next(client, cursor, 5, 64, 1, &barrier);
    expect_true(mb_worker_request_write(worker, MB_COIL_65, 1, 0, MB_ORIGIN_UI, &a) == MB_OK,
                "UI A accepted after completed diagnostic B");
    (void)mb_client_mock_wait_blocked(client, barrier, 1000);
    (void)mb_worker_query_request(worker, a, NULL, &result);
    expect_true(result.state != MB_REQUEST_COMPLETED,
                "unrelated completed B cannot complete in-flight A");
    (void)mb_client_mock_release_blocked(client, barrier);
    (void)mb_worker_wait_idle(worker, 1000);

    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &on) == MB_OK,
                "ON admitted");
    (void)mb_worker_wait_idle(worker, 1000);
    id = 123;
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &id) == MB_ERR_BUSY && !id,
                "second ON rejected until OFF finishes");
    mb_client_mock_set_timeout(client, 0);
    expect_true(mb_worker_request_write(worker, MB_COIL_64, 1, 1, diagnostic, &b) == MB_OK,
                "unrelated operation between ON and OFF");
    (void)mb_worker_wait_idle(worker, 1000);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &off) == MB_OK && off != on,
                "OFF gets distinct ID");
    (void)mb_worker_wait_idle(worker, 1000);
    (void)mb_worker_query_request(worker, off, NULL, &result);
    expect_true(result.audit.press_request_id == on && result.audit.result == MB_ERR_TIMEOUT,
                "OFF preserves failed ON despite unrelated successful write");
    expect_true(result.audit.is_momentary && result.audit.new_value == 0 &&
                result.audit.operation_outcome == MB_WRITE_UNCONFIRMED,
                "a confirmed OFF still carries its timed-out ON as pair evidence");

    for(i = 0; i < MB_WORKER_RESULT_CAPACITY + 1; ++i) {
        expect_true(mb_worker_request_write(worker, MB_COIL_64, i % 2, 0, MB_ORIGIN_UI, &id) == MB_OK,
                    "history wrap write admitted");
        (void)mb_worker_wait_idle(worker, 1000);
        if(i == 0) first_history = id;
        if(i == MB_WORKER_RESULT_CAPACITY - 1) {
            (void)mb_worker_query_request(worker, first_history, NULL, &result);
            expect_true(result.state == MB_REQUEST_COMPLETED, "64th completion retains first result");
        }
    }
    (void)mb_worker_query_request(worker, first_history, NULL, &result);
    expect_true(result.state == MB_REQUEST_EXPIRED, "65th completion evicts exactly oldest result");
    (void)mb_worker_query_request(worker, a, NULL, &result);
    expect_true(result.state == MB_REQUEST_EXPIRED, "evicted ID explicitly expires");
    (void)mb_worker_query_request(worker, UINT64_MAX, NULL, &result);
    expect_true(result.state == MB_REQUEST_NOT_FOUND, "unknown ID is not expired");
    (void)mb_worker_query_request(worker, id, NULL, &result);
    expect_true(result.state == MB_REQUEST_COMPLETED && result.audit.request_id == id,
                "ring wrap cannot substitute another result");
    mb_worker_stop(worker);
}

static const char *operation_log_field(const char *line, const char *key)
{
    char quoted[96];
    snprintf(quoted, sizeof(quoted), "\"%s\"", key);
    const char *value = strstr(line, quoted);
    if(value == NULL || (value = strchr(value, ':')) == NULL) return "";
    ++value;
    while(*value == ' ' || *value == '\t') ++value;
    return value;
}

static int operation_log_text(const char *line, const char *key, const char *text)
{
    const char *value = operation_log_field(line, key);
    size_t length = strlen(text);
    return *value == '"' && strncmp(value + 1, text, length) == 0 &&
           value[length + 1] == '"';
}

static void test_worker_operation_log(void)
{
    char directory[] = "/tmp/mcu-worker-log-XXXXXX";
    char path[256];
    char lock_path[272];
    mb_worker_t *worker = NULL;
    mb_worker_config_t config;
    mb_client_t *client;
    mb_mock_transaction_t tx;
    mb_request_result_t on_result, off_result, result;
    mb_request_origin_t group = MB_ORIGIN_UI;
    mb_request_origin_t query_owner = MB_ORIGIN_UI;
    uint64_t a = 0, b = 0, on = 0, off = 0;
    uint64_t exceptional = 0;
    uint64_t blocker = 0, cancelled[MB_WORKER_QUEUE_CAPACITY];
    uint64_t cursor = 0, barrier = 0, rejected = 99;
    unsigned i;
    expect_true(mkdtemp(directory) != NULL, "operation log uses an isolated directory");
    snprintf(path, sizeof(path), "%s/operations.jsonl", directory);
    snprintf(lock_path, sizeof(lock_path), "%s.lock", path);
    expect_true(wash_operation_log_start(path) == 0, "operation log starts");
    mb_worker_config_defaults(&config);
    config.fast_period_ms = config.normal_period_ms = 60000;
    config.slow_period_ms = config.alarm_period_ms = 60000;
    config.stale_after_ms = 60000;
    expect_true(mb_worker_start(&worker, &config) == MB_OK, "logged worker starts without a UI");
    if(worker == NULL) {
        (void)wash_operation_log_stop(1000);
        unlink(path);
        unlink(lock_path);
        rmdir(directory);
        return;
    }
    client = mb_worker_client(worker);
    expect_true(mb_client_mock_wait_transaction(client, 0, 3, 308, 3, 1000, &tx) == MB_OK,
                "logged worker startup polling finishes");

    group.operation_id = wash_operation_log_next_id();
    expect_true(mb_worker_request_write(worker, MB_COIL_51, 1, 0, group, &a) == MB_OK &&
                mb_worker_request_write(worker, MB_HR_18, 24, 0, group, &b) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK,
                "several commands accept one caller operation ID");
    query_owner.operation_id = wash_operation_log_next_id();
    expect_true(mb_worker_query_request(worker, a, &query_owner, &result) == MB_OK &&
                result.state == MB_REQUEST_COMPLETED && result.origin.operation_id == group.operation_id,
                "operation correlation does not change source-based result ownership");
    expect_true(mb_worker_request_write(worker, MB_COIL_251, 1, 0, MB_ORIGIN_UI, &rejected) == MB_ERR_DENIED &&
                rejected == 0,
                "rejected read-only write has no accepted request ID");
    mb_client_mock_set_exception(client, 5);
    expect_true(mb_worker_request_write(worker, MB_COIL_51, 1, 0, group, &exceptional) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "exception evidence is recorded in existing reason");
    mb_client_mock_set_exception(client, 0);

    mb_client_mock_set_timeout(client, 1);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &on) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK,
                "logged press receives its timeout result");
    (void)mb_worker_query_request(worker, on, NULL, &on_result);
    mb_client_mock_set_timeout(client, 0);
    expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &off) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK,
                "logged release still runs after failed press");
    (void)mb_worker_query_request(worker, off, NULL, &off_result);
    expect_true(on_result.origin.operation_id != 0 &&
                off_result.origin.operation_id == on_result.origin.operation_id &&
                off_result.audit.press_request_id == on && off_result.audit.sent &&
                off_result.audit.step_result == MB_OK && off_result.audit.result == MB_ERR_TIMEOUT,
                "release shares press operation ID and preserves separate step and pair results");

#ifdef WASH_OPERATION_LOG_TESTING
    {
        wash_operation_log_status_t status;
        wash_operation_event_t filler;
        uint64_t held_on = 0, held_off = 0;
        memset(&filler, 0, sizeof(filler));
        strcpy(filler.category, "fixture");
        strcpy(filler.name, "queue_pressure");
        for(i = 0; i < 400; ++i) {
            wash_operation_log_status(&status);
            if(status.queued == 0U) break;
            usleep(5000);
        }
        expect_true(status.queued == 0U, "earlier operation records drain before logger pressure test");
        wash_operation_log_test_block(1);
        expect_true(wash_operation_log_submit(&filler) == 0 &&
                    wash_operation_log_test_wait_blocked(2000), "logger is held in its disk-write path");
        for(i = 0; i < WASH_OPERATION_LOG_CAPACITY; ++i)
            if(wash_operation_log_submit(&filler) != 0) break;
        wash_operation_log_status(&status);
        uint64_t dropped_before = status.dropped;
        expect_true(status.queued == WASH_OPERATION_LOG_CAPACITY,
                    "operation-log queue is full while disk writes are blocked");
        expect_true(mb_worker_request_write_edge(worker, MB_COIL_65, 1, 1, MB_ORIGIN_UI, &held_on) == MB_OK &&
                    mb_worker_request_write_edge(worker, MB_COIL_65, 0, 1, MB_ORIGIN_UI, &held_off) == MB_OK &&
                    mb_worker_wait_idle(worker, 1000) == MB_OK,
                    "full blocked logger cannot delay accepted ON or reserved OFF");
        (void)mb_worker_query_request(worker, held_off, NULL, &result);
        expect_true(result.state == MB_REQUEST_COMPLETED && result.audit.sent &&
                    result.audit.step_result == MB_OK && result.audit.result == MB_OK &&
                    result.audit.press_request_id == held_on,
                    "OFF acknowledgement and pairing survive logger backpressure");
        wash_operation_log_status(&status);
        expect_true(status.dropped >= dropped_before + 2U,
                    "dropped edge logs are counted instead of blocking control");
        wash_operation_log_test_block(0);
        for(i = 0; i < 400; ++i) {
            wash_operation_log_status(&status);
            if(status.queued == 0U) break;
            usleep(5000);
        }
        expect_true(status.queued == 0U, "logger resumes after the blocked writer is released");
    }
#endif
    expect_true(mb_worker_request_write(worker, MB_COIL_51, 0, 0, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "reset failure streak before cancellation test");

    mb_client_mock_set_timeout(client, 1);
    for(i = 0; i < 9; ++i) {
        expect_true(mb_worker_request_write(worker, MB_COIL_51, 1, 0, MB_ORIGIN_DIAGNOSTIC, NULL) == MB_OK &&
                    mb_worker_wait_idle(worker, 1000) == MB_OK, "prepare exact outage threshold");
    }
    (void)mb_client_mock_trace_cursor(client, &cursor);
    expect_true(mb_client_mock_block_next(client, cursor, 5, 50, 1, &barrier) == MB_OK &&
                mb_worker_request_write(worker, MB_COIL_51, 1, 0, MB_ORIGIN_DIAGNOSTIC, &blocker) == MB_OK &&
                mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK,
                "hold final failing transaction while filling the queue");
    for(i = 0; i < MB_WORKER_QUEUE_CAPACITY; ++i) {
        cancelled[i] = 0;
        expect_true(mb_worker_request_write(worker, MB_COIL_64, 1, 0,
                        MB_ORIGIN_DIAGNOSTIC, &cancelled[i]) == MB_OK,
                    "queued request is accepted before the outage");
    }
    rejected = 99;
    expect_true(mb_worker_request_write(worker, MB_COIL_64, 1, 0, MB_ORIGIN_DIAGNOSTIC, &rejected) == MB_ERR_QUEUE_FULL &&
                rejected == 0, "queue-full rejection is distinct from a cancelled accepted request");
    expect_true(mb_client_mock_release_blocked(client, barrier) == MB_OK &&
                mb_worker_wait_idle(worker, 1000) == MB_OK, "outage drains accepted requests as cancellations");
    (void)mb_worker_query_request(worker, cancelled[0], NULL, &result);
    expect_true(result.audit.cancelled && !result.audit.sent && result.audit.step_result == MB_ERR_NO_CONN,
                "cancelled audit does not claim a wire attempt");
    mb_worker_stop(worker);
    expect_true(wash_operation_log_stop(2000) == 0, "operation log drains after the worker stops");

    FILE *file = fopen(path, "r");
    expect_true(file != NULL, "operation log exists without UI result polling");
    if(file != NULL) {
        char line[2048];
        unsigned grouped = 0, press = 0, release = 0;
        unsigned denied = 0, full = 0, cancellations = 0;
        unsigned exceptions = 0;
        while(fgets(line, sizeof(line), file) != NULL) {
            uint64_t id = strtoull(operation_log_field(line, "request_id"), NULL, 10);
            uint64_t operation = strtoull(operation_log_field(line, "operation_id"), NULL, 10);
            int error = (int)strtol(operation_log_field(line, "error"), NULL, 10);
            if(id == exceptional) {
                expect_true(error == MB_ERR_EXCEPTION && operation_log_text(line, "result", "failed") &&
                            operation_log_text(line, "reason", "exception outcome=unconfirmed exception=0x05"),
                            "exception code and uncertainty extend reason without changing error/result");
                ++exceptions;
            }
            if(id == a || id == b) {
                expect_true(operation == group.operation_id && operation_log_text(line, "result", "write_ack") &&
                            operation_log_text(line, "source", "ui") &&
                            strtol(operation_log_field(line, "has_operation_result"), NULL, 10) == 0 &&
                            strncmp(operation_log_field(line, "operation_error"), "null", 4) == 0,
                            "grouped ordinary ACK logs correlate without claiming whole-operation success");
                ++grouped;
            }
            if(id == on) {
                expect_true(operation_log_text(line, "phase", "press") &&
                            operation_log_text(line, "result", "failed") && error == MB_ERR_TIMEOUT &&
                            operation_log_text(line, "reason", "timeout outcome=unconfirmed"),
                            "press log records its own failed transaction");
                ++press;
            }
            if(id == off) {
                expect_true(operation == on_result.origin.operation_id &&
                            strtoull(operation_log_field(line, "parent_request_id"), NULL, 10) == on &&
                            operation_log_text(line, "phase", "release") &&
                            operation_log_text(line, "result", "write_ack") && error == MB_OK &&
                            operation_log_text(line, "reason", "pair:timeout outcome=confirmed") &&
                            strtol(operation_log_field(line, "operation_error"), NULL, 10) == MB_ERR_TIMEOUT,
                            "release log separates acknowledged OFF from failed ON/OFF operation");
                ++release;
            }
            if(id == 0 && operation_log_text(line, "result", "rejected")) {
                expect_true(operation != 0, "rejected attempts retain an operation ID");
                expect_true(strstr(operation_log_field(line, "reason"), "outcome=not_attempted") != NULL,
                            "local rejection records no transaction attempt");
                if(error == MB_ERR_DENIED) ++denied;
                if(error == MB_ERR_QUEUE_FULL) ++full;
            }
            for(i = 0; i < MB_WORKER_QUEUE_CAPACITY; ++i) if(id == cancelled[i]) {
                expect_true(operation_log_text(line, "result", "cancelled") && error == MB_ERR_NO_CONN,
                            "each accepted cancellation is logged with its request ID");
                ++cancellations;
            }
        }
        fclose(file);
        expect_true(grouped == 2 && press == 1 && release == 1 &&
                    denied == 1 && full == 1 && exceptions == 1 &&
                    cancellations == MB_WORKER_QUEUE_CAPACITY,
                    "completion, rejection, paired and cancelled logs are complete without duplicates");
    }
    unlink(path);
    unlink(lock_path);
    rmdir(directory);
}

int test_modbus_retry_release(void);

int main(void)
{
    test_points_table();
    test_addr_base();
    test_poll_plan();
    test_poll_plan_validation();
    test_effective_page_plans();
    test_mock_trace_barrier();
    test_mock_write_count_survives_polling();
    test_worker_startup_and_generation();
    test_runtime_config();
    test_alarm_quality();
    test_mock_client();
    test_write_outcome_evidence();
    test_worker_release_report();
    test_worker_queue_policy();
    failures += test_modbus_retry_release();
    test_worker_and_write_deny();
    test_communication_health();
    test_request_results();
    test_worker_operation_log();

    if(failures != 0) {
        fprintf(stderr, "%d test(s) failed\n", failures);
        return 1;
    }
    printf("all modbus unit tests passed\n");
    return 0;
}
