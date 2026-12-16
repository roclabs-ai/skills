#include "business/wash_ops.h"
#include "business/wash_catalog.h"
#include "business/wash_catalog_data.h"
#include "app/wash_local_state_internal.h"
#include "storage/wash_operation_log.h"
#include <errno.h>

#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <unistd.h>

static int failures;

static void expect(int cond, const char *name)
{
    if(cond) return;
    fprintf(stderr, "FAIL %s\n", name);
    ++failures;
}

typedef struct {
    int writes, edges, edge_attempts;
    int last_point;
    int32_t last_value;
    uint64_t next_id;
    int fail_edge;
    mb_write_outcome_t outcome;
    int completed;
    int expire;
    uint64_t override_request_id;
    mb_request_result_t override_result;
    uint64_t seen_ids[16];
    int seen_count;
    mb_request_origin_t last_origin;
    int subscription_calls, fail_subscription;
    uint32_t subscribed_mask;
    int16_t subscribed[MB_POINT_COUNT];
    size_t subscribed_count;
    mb_snapshot_t snapshot;
} fake_device_t;

typedef struct {
    wash_local_state_t local;
    int submits;
    int pending;
    int error;
    uint64_t ticket;
    uint64_t operation_id;
    int remote;
    uint32_t last_address, last_value;
    int auto_complete;
} fake_store_t;

static int dev_snapshot(void *ctx, mb_snapshot_t *out)
{
    *out = ((fake_device_t *)ctx)->snapshot;
    return MB_OK;
}

static int dev_write(void *ctx, int point_id, int32_t value, int high_priority,
                     mb_request_origin_t origin, uint64_t *request_id)
{
    fake_device_t *device = ctx;
    (void)high_priority;
    device->last_origin = origin;
    device->writes++;
    device->last_point = point_id;
    device->last_value = value;
    if(request_id) *request_id = ++device->next_id;
    if(device->seen_count < 16) device->seen_ids[device->seen_count++] = device->next_id;
    return MB_OK;
}

static int dev_edge(void *ctx, int point_id, int32_t value, int high_priority,
                    mb_request_origin_t origin, uint64_t *request_id)
{
    fake_device_t *device = ctx;
    device->edge_attempts++;
    if(device->fail_edge) {
        device->fail_edge = 0;
        if(request_id) *request_id = 0;
        return MB_ERR_QUEUE_FULL;
    }
    device->edges++;
    return dev_write(ctx, point_id, value, high_priority, origin, request_id);
}

static int dev_query(void *ctx, uint64_t request_id, const mb_request_origin_t *owner,
                     mb_request_result_t *out)
{
    fake_device_t *device = ctx;
    (void)owner;
    if(device->override_request_id != 0 && request_id == device->override_request_id) {
        *out = device->override_result;
        return MB_OK;
    }
    memset(out, 0, sizeof(*out));
    if(device->expire) {
        out->state = MB_REQUEST_EXPIRED;
        return MB_OK;
    }
    if(!device->completed) {
        out->state = MB_REQUEST_QUEUED;
        return MB_OK;
    }
    out->state = MB_REQUEST_COMPLETED;
    out->audit.sent = 1;
    out->audit.request_id = request_id;
    out->audit.step_result = device->outcome == MB_WRITE_CONFIRMED ? MB_OK : MB_ERR_TIMEOUT;
    out->audit.step_exception_code = 0;
    return MB_OK;
}

static int dev_sub(void *ctx, const int16_t *points, size_t count, uint32_t fixed_mask)
{
    fake_device_t *device = ctx;
    device->subscription_calls++;
    if(device->fail_subscription) return MB_ERR_INTERNAL;
    device->subscribed_mask = fixed_mask;
    device->subscribed_count = count;
    if(count > 0) memcpy(device->subscribed, points, count * sizeof(points[0]));
    return MB_OK;
}

static wash_local_state_t *store_local(void *ctx) { return &((fake_store_t *)ctx)->local; }
static int store_busy(void *ctx) { return ((fake_store_t *)ctx)->pending; }
static void store_poll(void *ctx)
{
    fake_store_t *store = ctx;
    if(store->auto_complete && store->pending) store->pending = 0;
}
static int store_submit(void *ctx, const wash_setting_t *changes, size_t count,
                        uint64_t operation_id, int remote, uint64_t *ticket)
{
    fake_store_t *store = ctx;
    store->operation_id = operation_id;
    store->remote = remote;
    if(store->pending) return EBUSY;
    store->submits++;
    store->pending = 1;
    store->ticket++;
    if(count > 0) {
        store->last_address = changes[0].address;
        store->last_value = changes[0].value;
    }
    if(ticket) *ticket = store->ticket;
    if(store->auto_complete) store->pending = 0;
    return 0;
}
static int store_take(void *ctx, uint64_t ticket, wash_app_save_result_t *out)
{
    fake_store_t *store = ctx;
    if(store->pending || ticket != store->ticket) return 0;
    memset(out, 0, sizeof(*out));
    out->ticket = ticket;
    out->error = store->error;
    store->ticket = 0;
    return 1;
}

static const wash_catalog_operation_t *find_reset(void)
{
    size_t i;
    for(i = 0; i < wash_catalog_operation_count; ++i) {
        const wash_catalog_operation_t *op = &wash_catalog_operations[i];
        const wash_catalog_step_t *steps = wash_catalog_operation_steps(op);
        size_t s;
        if(!op->supported) continue;
        for(s = 0; s < op->step_count; ++s)
            if(steps[s].operation == WASH_ACTION_OP_RESET && steps[s].kind == WASH_CONTROL_ACTION_MODBUS_BIT &&
               steps[s].point_id >= 0)
                return op;
    }
    return NULL;
}

static const wash_catalog_operation_t *find_click_write(void)
{
    size_t i;
    for(i = 0; i < wash_catalog_operation_count; ++i) {
        const wash_catalog_operation_t *op = &wash_catalog_operations[i];
        const wash_catalog_step_t *steps;
        if(!op->supported || strcmp(op->interaction, "click") != 0) continue;
        if(op->machine_restricted) continue;
        steps = wash_catalog_operation_steps(op);
        if(op->step_count == 1 && steps[0].kind == WASH_CONTROL_ACTION_MODBUS_BIT &&
           steps[0].operation == WASH_ACTION_OP_ON)
            return op;
    }
    return NULL;
}

static const wash_catalog_operation_t *coil19_button(void)
{
    size_t i;
    for(i = 0; i < wash_catalog_operation_count; ++i) {
        const wash_catalog_operation_t *op = &wash_catalog_operations[i];
        if(op->machine_restricted && op->write_point_id == MB_COIL_19 &&
           op->widget_kind == WASH_WIDGET_BUTTON)
            return op;
    }
    return NULL;
}

static void make_ops(wash_ops_t **ops, fake_device_t *device, fake_store_t *store)
{
    wash_ops_device_t port;
    wash_ops_store_t saved;
    memset(device, 0, sizeof(*device));
    memset(store, 0, sizeof(*store));
    device->outcome = MB_WRITE_CONFIRMED;
    device->completed = 1;
    device->snapshot.quality[0] = MB_QUALITY_GOOD;
    memset(&port, 0, sizeof(port));
    memset(&saved, 0, sizeof(saved));
    port.snapshot = dev_snapshot;
    port.write = dev_write;
    port.edge = dev_edge;
    port.query = dev_query;
    port.set_subscription = dev_sub;
    port.ctx = device;
    saved.local = store_local;
    saved.submit_settings = store_submit;
    saved.save_busy = store_busy;
    saved.poll_app = store_poll;
    saved.take_save = store_take;
    saved.ctx = store;
    expect(wash_ops_create_with(ops, &port, &saved) == 0, "create");
}

static wash_caller_t remote_caller(const wash_ops_t *ops, uint64_t seq)
{
    wash_caller_t caller;
    memset(&caller, 0, sizeof(caller));
    caller.remote = 1;
    caller.connection_id = 7;
    caller.level = 4;
    caller.request_seq = seq;
    caller.boot_id = wash_ops_boot_id(ops);
    caller.control_epoch = wash_ops_control_epoch(ops);
    return caller;
}

static const char rw_input[] =
    "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|681a726b-370b-42a0-b6c4-ef64ab2fdd76|input";
static const char password_input[] =
    "7829bd7e-090e-44b6-acc4-034e9ec67f88|4419f72f-373e-4be1-a101-249b18c999f4|input";

static void check_input_admission(void)
{
    wash_ops_t *ops = NULL;
    fake_device_t device;
    fake_store_t store;
    wash_caller_t caller = {0};
    wash_ops_receipt_t receipt;
    uint32_t value = 0;
    uint64_t epoch = 0;
    const char *reason = NULL;
    char log_path[] = "/tmp/wash-business-input-XXXXXX";
    int fd = mkstemp(log_path);
    FILE *stream;
    char line[4096] = {0};
    make_ops(&ops, &device, &store);
    caller.level = 4;
    wash_setting_t initial = {100, 3};
    expect(wash_local_state_restore(&store.local, &initial, 1) == 0,
           "seed RW input before missing value");
    expect(wash_ops_submit(ops, &caller, rw_input, 0, 0, &receipt) == WASH_OPS_DENIED &&
           strcmp(receipt.reason, "value_required") == 0 && receipt.ref[0] == 0,
           "local input requires a value before retaining a result");
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
           "acquire for input validation");
    caller.control_epoch = epoch;
    expect(wash_ops_submit(ops, &caller, rw_input, 0, 0, &receipt) == WASH_OPS_DENIED &&
           strcmp(receipt.reason, "value_required") == 0,
           "remote input requires a value");
    expect(!store.submits && !device.writes &&
           wash_local_state_get(&store.local, WASH_LOCAL_REGISTER_RW, 100, &value) == 0 && value == 3,
           "missing input changes no local value and submits no save or write");
    expect(fd >= 0, "create isolated rejection log");
    if(fd >= 0) close(fd);
    expect(wash_operation_log_start(log_path) == 0, "start password rejection log");
    expect(wash_local_state_set(&store.local, WASH_LOCAL_REGISTER_SRW, 10110, 77) == 0,
           "seed password scratch value");
    caller.request_seq++;
    expect(wash_ops_submit(ops, &caller, password_input, 1, 82736491, &receipt) == WASH_OPS_UNSUPPORTED &&
           strcmp(receipt.reason, "unsupported") == 0 && receipt.ref[0] == 0,
           "generic password input is unsupported");
    expect(!store.submits && !device.writes &&
           wash_local_state_get(&store.local, WASH_LOCAL_REGISTER_SRW, 10110, &value) == 0 && value == 77,
           "generic password input never changes the scratch value or saves");
    expect(wash_operation_log_stop(2000) == 0, "flush password rejection log");
    stream = fopen(log_path, "r");
    expect(stream != NULL, "open password rejection log");
    if(stream != NULL) {
        expect(fgets(line, sizeof(line), stream) != NULL, "password rejection was logged");
        expect(strstr(line, "\"has_value\":0,\"value\":null") != NULL &&
               strstr(line, "82736491") == NULL && strstr(line, "unsupported") != NULL &&
               strstr(line, "\"source\":\"remote\"") != NULL,
               "password rejection log is remote and contains no supplied secret");
        fclose(stream);
    }
    unlink(log_path);
    wash_ops_destroy(ops);
}

static void check_operation_origins(void)
{
    wash_ops_t *ops = NULL;
    fake_device_t device;
    fake_store_t store;
    const wash_catalog_operation_t *click = find_click_write(), *reset = find_reset();
    wash_caller_t caller = {0};
    wash_ops_receipt_t first, next;
    uint64_t scope = wash_operation_log_next_id(), epoch = 0;
    const char *reason = NULL;
    make_ops(&ops, &device, &store);
    caller.level = 4;
    caller.operation_scope_id = scope;
    if(click != NULL) {
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &first) == WASH_OPS_OK &&
               first.internal_id > scope && device.last_origin.operation_id == scope &&
               device.last_origin.source == MB_SOURCE_UI,
               "local scope is preserved while result id uses the shared allocator");
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &next) == WASH_OPS_OK &&
               next.internal_id > first.internal_id && strcmp(first.ref, next.ref) != 0 &&
               device.last_origin.operation_id == scope,
               "two results in one UI scope retain distinct query refs");
        wash_ops_poll(ops, 20);
    }
    if(reset != NULL) {
        expect(wash_ops_press(ops, &caller, reset->id, &first) == WASH_OPS_OK,
               "local press with scope");
        caller.operation_scope_id = wash_operation_log_next_id();
        expect(wash_ops_release(ops, &caller, first.press_token, &next) == WASH_OPS_OK &&
               next.internal_id != first.internal_id && device.last_origin.operation_id == scope &&
               device.last_origin.source == MB_SOURCE_UI,
               "OFF retains the original ON operation and its own query ref");
        wash_ops_poll(ops, 30);
    }
    caller = remote_caller(ops, 1);
    caller.operation_scope_id = scope;
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
           "acquire for remote origin");
    caller.control_epoch = epoch;
    if(click != NULL) {
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &first) == WASH_OPS_OK &&
               device.last_origin.operation_id == first.internal_id && first.internal_id != scope &&
               device.last_origin.source == MB_SOURCE_REMOTE,
               "remote caller cannot select a UI operation id");
        wash_ops_poll(ops, 40);
    }
    caller.request_seq++;
    expect(wash_ops_submit(ops, &caller, rw_input, 1, 3, &first) == WASH_OPS_OK &&
           store.operation_id == first.internal_id && store.remote == 1,
           "remote save receives its immutable origin");
    store.pending = 0;
    wash_ops_connection_lost(ops, caller.connection_id, 50);
    wash_ops_poll(ops, 60);
    expect(wash_ops_query_ref(ops, first.ref, 4, &next) == WASH_OPS_OK && next.terminal == 1 &&
           store.operation_id == first.internal_id && store.remote == 1,
           "disconnect does not replace the accepted save origin");
    caller = (wash_caller_t){0};
    caller.level = 4;
    caller.operation_scope_id = wash_operation_log_next_id();
    expect(wash_ops_submit(ops, &caller, rw_input, 1, 4, &first) == WASH_OPS_OK &&
           store.operation_id == caller.operation_scope_id && store.remote == 0,
           "local save receives its UI scope and source");
    wash_ops_destroy(ops);
}

static void bind_new_worker(void *ctx, mb_worker_t *worker)
{
    fake_device_t *device = ctx;
    (void)worker;
    device->subscribed_count = 0;
}

static void check_subscription_publication(void)
{
    wash_ops_t *ops = NULL;
    fake_device_t device;
    fake_store_t store;
    int16_t local[3], remote[3], changed[1];
    int16_t merged[MB_POINT_COUNT], many[96], batch[48], readable[MB_POINT_COUNT];
    int16_t unreadable[] = {199, MB_COIL_11}, invalid[] = {MB_POINT_COUNT};
    size_t i, offset, count, readable_count = 0;
    int calls;
    for(i = 0; i < MB_POINT_COUNT; ++i)
        if(mb_points[i].read_fc && mb_points[i].access != MB_ACCESS_WRITE)
            readable[readable_count++] = (int16_t)i;
    expect(readable_count >= 144, "fixture has enough readable points for three full clients");
    if(readable_count < 144) return;
    local[0] = local[1] = readable[0]; local[2] = readable[1];
    remote[0] = readable[1]; remote[1] = remote[2] = readable[2];
    changed[0] = readable[3];
    make_ops(&ops, &device, &store);
    expect(wash_ops_set_local_subscription(ops, local, 3, 1) == 0 && device.subscribed_count == 2,
           "local subscription deduplicates itself");
    expect(wash_ops_set_remote_subscription(ops, 7, remote, 3) == 0 && device.subscribed_count == 3,
           "remote subscription deduplicates itself and the local union");
    calls = device.subscription_calls;
    expect(wash_ops_set_remote_subscription(ops, 7, unreadable, 2) == WASH_OPS_SUB_NOT_READABLE &&
           wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == 3 &&
           merged[2] == readable[2] && device.subscription_calls == calls,
           "mixed write-only replacement is rejected without changing or publishing the old subscription");
    expect(wash_ops_set_remote_subscription(ops, 7, invalid, 1) == WASH_OPS_SUB_INVALID &&
           wash_ops_set_remote_subscription(ops, 7, NULL, 1) == WASH_OPS_SUB_INVALID &&
           wash_ops_set_remote_subscription(ops, 7, batch, 49) == WASH_OPS_SUB_INVALID &&
           wash_ops_set_remote_subscription(ops, 0, changed, 1) == WASH_OPS_SUB_INVALID &&
           device.subscription_calls == calls,
           "invalid point lists and owners are distinct from capacity and never reach the device");
    device.fail_subscription = 1;
    expect(wash_ops_set_local_subscription(ops, changed, 1, 2) != 0 &&
           wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == 3 && merged[0] == readable[0] &&
           device.subscribed_mask == 1,
           "failed local publication retains the previous local points and mask");
    expect(wash_ops_set_remote_subscription(ops, 7, changed, 1) == WASH_OPS_SUB_UNAVAILABLE &&
           wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == 3 && merged[2] == readable[2],
           "backend failure has its own result and retains the previous remote points");
    calls = device.subscription_calls;
    device.fail_subscription = 0;
    wash_ops_poll(ops, 10);
    expect(device.subscription_calls == calls, "rejected additions are not later applied by polling");
    device.fail_subscription = 1;
    wash_ops_clear_remote_subscription(ops, 7);
    expect(wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == 2 &&
           device.subscribed_count == 3,
           "failed disconnect removal keeps only local desired points");
    calls = device.subscription_calls;
    wash_ops_poll(ops, 20);
    expect(device.subscription_calls == calls + 1 && device.subscribed_count == 3,
           "failed removal remains pending through another failed poll");
    device.fail_subscription = 0;
    wash_ops_poll(ops, 30);
    expect(device.subscribed_count == 2 && device.subscribed[0] == readable[0] &&
           device.subscribed[1] == readable[1],
           "poll retries the desired removal successfully");
    calls = device.subscription_calls;
    wash_ops_poll(ops, 40);
    expect(device.subscription_calls == calls, "successful removal stops retrying");
    for(i = 0; i < 96; ++i) many[i] = readable[i];
    expect(wash_ops_set_local_subscription(ops, many, 96, 3) == 0,
           "accept maximum local page subscription");
    for(offset = 96; offset < readable_count; offset += count) {
        count = readable_count - offset;
        if(count > 48) count = 48;
        for(i = 0; i < count; ++i) batch[i] = readable[offset + i];
        expect(wash_ops_set_remote_subscription(ops, offset, batch, count) == 0,
               "accept independent remote point batch");
    }
    expect(device.subscribed_count == readable_count &&
           wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == readable_count,
           "all readable points reach the worker without a 128-point cutoff");
    for(i = 0; i < readable_count; ++i)
        expect(device.subscribed[i] == readable[i] && merged[i] == readable[i],
               "each distinct subscribed point is present exactly once");
    wash_ops_set_owner(ops, &device, NULL, bind_new_worker);
    calls = device.subscription_calls;
    device.fail_subscription = 1;
    wash_ops_set_worker(ops, (mb_worker_t *)&device);
    expect(device.subscription_calls == calls + 1 && device.subscribed_count == 0,
           "worker binding replays the current desired subscription");
    device.fail_subscription = 0;
    wash_ops_poll(ops, 50);
    expect(device.subscribed_count == readable_count && device.subscribed_mask == 3,
           "failed worker replay is retried with every point and fixed mask");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    expect(wash_ops_set_local_subscription(ops, local, 3, 1) == 0, "seed local page beside three clients");
    for(offset = 0; offset < 3; ++offset) {
        for(i = 0; i < 48; ++i) batch[i] = readable[offset * 48 + i];
        expect(wash_ops_set_remote_subscription(ops, offset + 1, batch, 48) == 0,
               "three clients each subscribe to 48 distinct points");
    }
    expect(device.subscribed_count == 144 &&
           wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == 144,
           "three remote clients retain all 144 points");
    wash_ops_clear_remote_subscription(ops, 1);
    expect(device.subscribed_count == 98 && device.subscribed[0] == readable[0] &&
           device.subscribed[1] == readable[1],
           "removing one client preserves the local page and the other two clients");
    for(i = 0; i < 96; ++i)
        expect(device.subscribed[i + 2] == readable[i + 48],
               "both remaining clients keep every subscribed point");
    for(i = 0; i < 8; ++i)
        expect(wash_ops_set_remote_subscription(ops, i + 1, changed, 1) == 0,
               "fill remote subscription slots");
    expect(wash_ops_set_remote_subscription(ops, 9, changed, 1) == WASH_OPS_SUB_FULL,
           "full remote table rejects a new owner");
    device.fail_subscription = 1;
    expect(wash_ops_set_remote_subscription(ops, 1, NULL, 0) == 0,
           "empty remote subscription removes its owner even if publication must retry");
    device.fail_subscription = 0;
    expect(wash_ops_set_remote_subscription(ops, 9, changed, 1) == 0,
           "empty remote subscription frees its slot for another connection");
    calls = device.subscription_calls;
    wash_ops_poll(ops, 60);
    expect(device.subscription_calls == calls,
           "new successful publication also completes the pending removal");
    wash_ops_destroy(ops);

    expect(wash_ops_create_with(&ops, NULL, NULL) == 0, "create subscription validation without a device");
    expect(wash_ops_set_remote_subscription(ops, 1, unreadable, 2) == WASH_OPS_SUB_NOT_READABLE &&
           wash_ops_copy_subscription(ops, merged, MB_POINT_COUNT) == 0,
           "write-only points are rejected even without a device backend");
    wash_ops_destroy(ops);
}

static void override_request(fake_device_t *device, uint64_t request_id,
                              mb_request_state_t state, int error, uint8_t exception)
{
    device->override_request_id = request_id;
    device->override_result = (mb_request_result_t){0};
    device->override_result.state = state;
    device->override_result.audit.request_id = request_id;
    device->override_result.audit.sent = 1;
    device->override_result.audit.step_result = error;
    device->override_result.audit.step_exception_code = exception;
}

static void check_direct_shutdown(void)
{
    const wash_catalog_operation_t *reset = find_reset();
    wash_ops_t *ops = NULL;
    fake_device_t device;
    fake_store_t store;
    wash_caller_t caller;
    wash_ops_receipt_t pressed, receipt;
    mb_request_origin_t on_origin;
    uint64_t off_id;
    int initial_failures = failures;
    int remote;
    expect(reset != NULL, "shutdown fixture has a real catalog reset operation");
    if(reset == NULL) return;

    for(remote = 0; remote <= 1; ++remote) {
        make_ops(&ops, &device, &store);
        caller = (wash_caller_t){0};
        caller.level = 4;
        caller.operation_scope_id = wash_operation_log_next_id();
        if(remote) {
            uint64_t epoch = 0;
            const char *reason = NULL;
            caller = remote_caller(ops, 1);
            expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
                   "remote shutdown fixture acquires control");
            caller.control_epoch = epoch;
        }
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
               remote ? "remote press before direct shutdown" : "local press before direct shutdown");
        on_origin = device.last_origin;
        wash_ops_poll(ops, 10);
        expect(wash_ops_flush(ops, 20) == 0 && device.edges == 2 && device.last_value == 0 &&
               wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE,
               remote ? "remote business flush submits and confirms its OFF" :
                        "local business flush submits and confirms its OFF without UI");
        expect(device.last_origin.operation_id == on_origin.operation_id &&
               device.last_origin.source == on_origin.source,
               "shutdown OFF retains the accepted press origin");
        caller.request_seq++;
        expect(wash_ops_press(ops, &caller, reset->id, &receipt) == WASH_OPS_SHUTDOWN && device.edges == 2,
               "shutdown refuses new presses after its release completes");
        expect(wash_ops_flush(ops, 0) == 0 && device.edges == 2,
               "completed shutdown can be flushed again without another OFF");
        wash_ops_destroy(ops);
    }

    make_ops(&ops, &device, &store);
    caller = (wash_caller_t){0};
    caller.level = 4;
    expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
           "local press before shutdown with UI compatibility call");
    wash_ops_begin_shutdown(ops);
    expect(device.edges == 2 && device.last_value == 0,
           "begin shutdown already submits the local OFF");
    expect(wash_ops_release(ops, &caller, pressed.press_token, &receipt) == WASH_OPS_OK &&
           strcmp(receipt.reason, "release_already_accepted") == 0 && device.edges == 2,
           "following UI release recognizes the accepted OFF without another write");
    expect(wash_ops_flush(ops, 20) == 0 && wash_ops_flush(ops, 0) == 0 && device.edges == 2,
           "UI compatibility release and repeated flush keep exactly one OFF");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
           "local press before pending shutdown release");
    off_id = device.next_id + 1;
    override_request(&device, off_id, MB_REQUEST_QUEUED, MB_OK, 0);
    expect(wash_ops_flush(ops, 5) != 0 && device.edges == 2 &&
           wash_ops_control_state(ops) == WASH_CONTROL_WINDING,
           "pending OFF exhausts the flush budget without reporting success");
    expect(wash_ops_flush(ops, 0) != 0 && device.edges == 2,
           "pending OFF is still awaited rather than sent again");
    override_request(&device, off_id, MB_REQUEST_COMPLETED, MB_OK, 0);
    expect(wash_ops_flush(ops, 20) == 0 && device.edges == 2 &&
           wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE,
           "later OFF confirmation completes the same shutdown release");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
           "local press before rejected shutdown release");
    override_request(&device, device.next_id + 1, MB_REQUEST_COMPLETED, MB_ERR_EXCEPTION, 2);
    expect(wash_ops_flush(ops, 20) != 0 && device.edges == 2 &&
           wash_ops_control_state(ops) == WASH_CONTROL_FAULT &&
           strcmp(wash_ops_fault_reason(ops), "release_rejected") == 0,
           "rejected shutdown OFF fails with the release rejection reason");
    expect(wash_ops_flush(ops, 0) != 0 && device.edges == 2,
           "rejected shutdown OFF is not automatically resent");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
           "local press before shutdown OFF enqueue failure");
    device.fail_edge = 1;
    expect(wash_ops_flush(ops, 20) != 0 && device.edges == 1 && device.edge_attempts == 2 &&
           wash_ops_control_state(ops) == WASH_CONTROL_FAULT &&
           strcmp(wash_ops_fault_reason(ops), "release_not_submitted") == 0,
           "shutdown OFF enqueue failure does not report success");
    expect(wash_ops_flush(ops, 0) != 0 && device.edge_attempts == 2 && device.edges == 1,
           "failed shutdown OFF submission is not retried silently");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
           "local press before missing shutdown OFF receipt");
    override_request(&device, device.next_id + 1, MB_REQUEST_NOT_FOUND, MB_OK, 0);
    expect(wash_ops_flush(ops, 20) != 0 && device.edges == 2 &&
           wash_ops_control_state(ops) == WASH_CONTROL_FAULT &&
           strcmp(wash_ops_fault_reason(ops), "release_unconfirmed") == 0,
           "missing shutdown OFF receipt remains unconfirmed");
    expect(wash_ops_flush(ops, 0) != 0 && device.edges == 2,
           "missing OFF receipt does not cause another OFF write");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
           "local press before mixed shutdown outcomes");
    override_request(&device, pressed.request_ids[0], MB_REQUEST_COMPLETED, MB_ERR_EXCEPTION, 2);
    expect(wash_ops_flush(ops, 20) == 0 && device.edges == 2 && device.last_value == 0 &&
           wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE,
           "confirmed OFF permits shutdown even when the ON was rejected");
    expect(wash_ops_query_ref(ops, pressed.ref, caller.level, &receipt) == WASH_OPS_DENIED &&
           receipt.terminal == -1,
           "successful shutdown retains the separate rejected ON result");
    wash_ops_destroy(ops);
    if(failures == initial_failures)
        puts("ok: direct local/remote shutdown, one OFF with UI followup, pending/failed receipts and mixed ON/OFF outcomes");
}

static void check_alarm_points(void)
{
    size_t i;
    expect(wash_catalog_alarm_count > 0, "catalog has alarms");
    for(i = 0; i < wash_catalog_alarm_count; ++i) {
        const wash_catalog_alarm_t *alarm = &wash_catalog_alarms[i];
        int point = wash_catalog_alarm_point(i);
        expect(point == mb_point_find(alarm->station, (mb_area_t)alarm->area, alarm->main_addr),
               "alarm point uses the UI station/area/address lookup");
        expect(point >= 0, "current catalog alarms resolve to points");
    }
    expect(wash_catalog_alarm_point(wash_catalog_alarm_count) == -1,
           "out-of-range alarm index is unresolved");
}

static int tracked_submit(wash_ops_t *ops, const wash_catalog_operation_t *click,
                          wash_ops_tracker_t *tracker, wash_ops_receipt_t *receipt)
{
    wash_caller_t local;
    memset(&local, 0, sizeof(local));
    local.level = 4;
    if(wash_ops_submit(ops, &local, click->id, 0, 0, receipt) != WASH_OPS_OK) return 0;
    return wash_ops_tracker_add(tracker, receipt->ref, local.level);
}

/* Combined outcome of a local command, formerly tracked by request id in the UI. */
static void check_tracker(void)
{
    const wash_catalog_operation_t *click = find_click_write();
    wash_ops_t *ops;
    fake_device_t device;
    fake_store_t store;
    wash_ops_tracker_t tracker;
    wash_ops_receipt_t a, b;
    char lost[WASH_OPS_REF_MAX];
    size_t i;
    expect(click != NULL, "tracker test has a click write");
    if(click == NULL) return;
    make_ops(&ops, &device, &store);

    wash_ops_tracker_reset(&tracker);
    for(i = 0; i < WASH_OPS_TRACK_MAX; ++i)
        expect(wash_ops_tracker_add(&tracker, "ref", 4) == 1, "tracker accepts refs up to capacity");
    expect(wash_ops_tracker_add(&tracker, "ref", 4) == 0 && tracker.count == WASH_OPS_TRACK_MAX,
           "tracker rejects overflow without changing the group");

    device.completed = 0;
    wash_ops_tracker_reset(&tracker);
    expect(tracked_submit(ops, click, &tracker, &a), "track queued command");
    wash_ops_poll(ops, 10);
    expect(wash_ops_tracker_poll(ops, &tracker) == 0, "queued request keeps the command pending");
    device.completed = 1;
    wash_ops_poll(ops, 11);
    tracker.held = 1;
    expect(wash_ops_tracker_poll(ops, &tracker) == 0, "a held control keeps a confirmed command pending");
    tracker.held = 0;
    expect(wash_ops_tracker_poll(ops, &tracker) == 1, "confirmed command succeeds once released");

    wash_ops_tracker_reset(&tracker);
    override_request(&device, device.next_id + 1, MB_REQUEST_COMPLETED, MB_ERR_EXCEPTION, 2);
    expect(tracked_submit(ops, click, &tracker, &a), "track rejected command");
    device.outcome = MB_WRITE_UNCONFIRMED;
    expect(tracked_submit(ops, click, &tracker, &b), "track timed-out command");
    wash_ops_poll(ops, 12);
    expect(wash_ops_tracker_poll(ops, &tracker) == -2 && tracker.cause.terminal == -2 &&
           tracker.cause.steps_unconfirmed == 1, "unknown outranks an earlier rejection as the cause");
    device.outcome = MB_WRITE_CONFIRMED;

    wash_ops_tracker_reset(&tracker);
    override_request(&device, device.next_id + 1, MB_REQUEST_COMPLETED, MB_ERR_EXCEPTION, 2);
    expect(tracked_submit(ops, click, &tracker, &a), "track rejection alone");
    wash_ops_poll(ops, 13);
    expect(wash_ops_tracker_poll(ops, &tracker) == -1 && tracker.cause.steps_rejected == 1 &&
           tracker.cause.steps[0].exception_code == 2, "rejection keeps its exception code");
    expect(wash_ops_tracker_poll(ops, &tracker) == -1, "consumed results keep their outcome");

    wash_ops_tracker_reset(&tracker);
    snprintf(lost, sizeof(lost), "%08x:999999", wash_ops_boot_id(ops));
    (void)wash_ops_tracker_add(&tracker, lost, 4);
    expect(wash_ops_tracker_poll(ops, &tracker) == -2 && tracker.cause_lost,
           "a result that is no longer retained is unknown, never success");

    wash_ops_destroy(ops);
}

static void check_recovery(void)
{
    const wash_catalog_operation_t *reset = find_reset();
    {
        for(int failure = 0; failure < 3; ++failure) {
            wash_ops_t *ops;
            fake_device_t device;
            fake_store_t store;
            wash_ops_receipt_t pressed, receipt;
            const char *reason = NULL;
            uint64_t epoch = 0;
            make_ops(&ops, &device, &store);
            wash_caller_t caller = remote_caller(ops, 1);
            {
                expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "recovery control");
                caller.control_epoch = epoch;
                expect(wash_ops_control_recover(ops, &reason) == WASH_OPS_BUSY && device.edges == 0,
                       "recovery cannot interrupt a healthy remote controller");
            }
            expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "recovery press");
            wash_ops_poll(ops, 10);
            if(failure == 0) device.fail_edge = 1;
            else override_request(&device, device.next_id + 1, MB_REQUEST_COMPLETED,
                                  failure == 1 ? MB_ERR_TIMEOUT : MB_ERR_EXCEPTION, failure == 2 ? 2 : 0);
            caller.request_seq++;
            (void)wash_ops_release(ops, &caller, pressed.press_token, &receipt);
            wash_ops_connection_lost(ops, caller.connection_id, 20);
            wash_ops_poll(ops, 20);
            expect(wash_ops_control_state(ops) == WASH_CONTROL_FAULT, "failed disconnect release locks");
            int attempts = device.edge_attempts;
            for(int i = 0; i < 5; ++i) wash_ops_poll(ops, 21 + i);
            expect(device.edge_attempts == attempts, "fault is not automatically retried");
            device.completed = 0;
            device.override_request_id = 0;
            expect(wash_ops_control_recover(ops, &reason) == WASH_OPS_OK, "explicit retry accepted");
            expect(device.edge_attempts == attempts + 1 && device.last_value == 0,
                   "recovery sends exactly one OFF, never ON");
            expect(wash_ops_control_state(ops) == WASH_CONTROL_WINDING && !wash_ops_local_admitted(ops, NULL),
                   "pending recovery cannot unlock local UI");
            expect(wash_ops_control_recover(ops, &reason) == WASH_OPS_BUSY && device.edge_attempts == attempts + 1,
                   "second click while pending cannot duplicate OFF");
            wash_caller_t observer = remote_caller(ops, 99);
            expect(wash_ops_control_acquire(ops, &observer, &epoch, &reason) == WASH_OPS_BUSY,
                   "pending recovery cannot grant remote control");
            device.completed = 1;
            device.outcome = MB_WRITE_UNCONFIRMED;
            wash_ops_poll(ops, 40);
            expect(wash_ops_control_state(ops) == WASH_CONTROL_FAULT, "failed retry remains locked");
            expect(wash_ops_control_recover(ops, &reason) == WASH_OPS_OK, "retry after repair");
            device.outcome = MB_WRITE_CONFIRMED;
            wash_ops_poll(ops, 50);
            expect(wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE &&
                   wash_ops_control_connection(ops) == 0 && wash_ops_local_admitted(ops, NULL),
                   "confirmed recovery restores local control without restoring old remote owner");
            attempts = device.edge_attempts;
            expect(wash_ops_control_recover(ops, &reason) == WASH_OPS_OK &&
                   strcmp(reason, "recovered") == 0 && device.edge_attempts == attempts,
                   "already recovered makes no writes");
            expect(wash_ops_control_acquire(ops, &observer, &epoch, &reason) == WASH_OPS_OK,
                   "new controller may acquire after recovery");
            wash_ops_begin_shutdown(ops);
            expect(wash_ops_control_recover(ops, &reason) == WASH_OPS_SHUTDOWN && device.edge_attempts == attempts,
                   "recovery cannot reopen a closing application");
            wash_ops_destroy(ops);
        }
    }
    puts("ok: manual recovery after enqueue failure, timeout and rejection; pending/repeated clicks stay safe");
}

int main(void)
{
    wash_ops_t *ops = NULL;
    fake_device_t device;
    fake_store_t store;
    const wash_catalog_operation_t *restricted, *reset, *click;
    const wash_catalog_operation_t *pair[4];
    wash_ops_receipt_t receipt, again;
    wash_caller_t caller;
    const char *reason = NULL;
    uint64_t epoch = 0;
    size_t found;
    int16_t merged[8];

    restricted = coil19_button();
    expect(restricted != NULL, "catalog has machine-restricted coil 19");
    found = wash_catalog_find_component("0b6751cd-6d4a-4b0e-9c3a-7e0a6b1d2f10", "2", pair, 4);
    /* The short id collision is on the top-brush page. Locate it by label if the uuid drifted. */
    if(found < 2) {
        size_t i, n = 0;
        const char *screen = NULL;
        for(i = 0; i < wash_catalog_operation_count; ++i) {
            const wash_catalog_operation_t *op = &wash_catalog_operations[i];
            if(strcmp(op->component_id, "2") != 0) continue;
            if(screen == NULL) screen = op->screen_uuid;
            if(strcmp(op->screen_uuid, screen) == 0 && n < 4) pair[n++] = op;
        }
        /* Prefer the page that actually has two different write points for component 2. */
        for(i = 0; i < wash_catalog_operation_count && found < 2; ++i) {
            size_t j, hits = 0;
            const wash_catalog_operation_t *hits_op[4];
            for(j = 0; j < wash_catalog_operation_count && hits < 4; ++j) {
                const wash_catalog_operation_t *op = &wash_catalog_operations[j];
                if(strcmp(op->screen_uuid, wash_catalog_operations[i].screen_uuid) == 0 &&
                   strcmp(op->component_id, "2") == 0)
                    hits_op[hits++] = op;
            }
            if(hits >= 2 && hits_op[0]->write_point_id != hits_op[1]->write_point_id) {
                pair[0] = hits_op[0];
                pair[1] = hits_op[1];
                found = hits;
                break;
            }
        }
    }
    expect(found >= 2, "component 2 collides on one page");
    if(found >= 2) expect(pair[0]->write_point_id != pair[1]->write_point_id, "short id 2 addresses differ");
    expect(strcmp(pair[0]->id, pair[1]->id) != 0, "operation ids stay unique");

    make_ops(&ops, &device, &store);
    {
        wash_setting_t machine = {100U, 3U};
        expect(wash_local_state_restore(&store.local, &machine, 1) == 0, "set RW100");
    }
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire");
    caller.control_epoch = epoch;
    expect(wash_ops_submit(ops, &caller, restricted->id, 0, 0, &receipt) == WASH_OPS_MACHINE, "network omits coil 19");
    expect(device.writes == 0 && device.edges == 0, "omitted operation writes nothing");
    expect(wash_ops_local_admitted(ops, &reason) == 0, "local locked during remote control");
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire click");
    caller.control_epoch = epoch;
    click = find_click_write();
    expect(click != NULL, "simple click write exists");
    if(click != NULL) {
        int before;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt) == WASH_OPS_OK, "submit click");
        expect(receipt.step_count == 1 && receipt.steps[0].state == 0 &&
               receipt.steps[0].point_id == click->write_point_id &&
               receipt.steps[0].request_id != 0, "accepted click exposes pending device step");
        wash_ops_poll(ops, 20);
        expect(wash_ops_query_ref(ops, receipt.ref, 4, &again) == WASH_OPS_OK &&
               again.terminal == 1 && again.steps[0].state == 1 &&
               again.steps[0].error == MB_OK, "query exposes confirmed step result");
        before = device.writes;
        caller.request_seq = 1;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &again) == WASH_OPS_OK, "replay same request");
        expect(strcmp(receipt.ref, again.ref) == 0, "replay returns the same operation");
        expect(device.writes == before, "replay does not write again");
        caller.request_seq = 1;
        expect(wash_ops_submit(ops, &caller, click->id, 1, 9, &again) == WASH_OPS_CONFLICT, "same seq different content");
        expect(device.writes == before, "conflict does not write");
        caller.request_seq = 4;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &again) == WASH_OPS_OK, "later request");
        before = device.writes;
        caller.request_seq = 2;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &again) == WASH_OPS_DENIED &&
               strcmp(again.reason, "stale_request") == 0, "stale seq is denied as stale_request");
        expect(device.writes == before, "stale seq writes nothing");
        {
            wash_ops_receipt_t queried;
            uint32_t other_boot = wash_ops_boot_id(ops) ^ 0x11111111U;
            expect(wash_ops_query_request(ops, other_boot, caller.connection_id, 1, 4, &queried) == WASH_OPS_BOOT_MISMATCH,
                   "old boot does not see a new operation");
            expect(wash_ops_query_request(ops, wash_ops_boot_id(ops), caller.connection_id, 1, 4, &queried) == WASH_OPS_OK,
                   "original request is still queryable");
            expect(device.writes == before, "query does not write");
        }
    }
    wash_ops_destroy(ops);

    reset = find_reset();
    expect(reset != NULL, "reset operation exists for enqueue failure");
    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
           "acquire before failed presses");
    caller.control_epoch = epoch;
    if(reset != NULL) {
        wash_ops_receipt_t pressed;
        int attempt;
        for(attempt = 0; attempt < 9; ++attempt) {
            caller.request_seq = (uint64_t)attempt + 2;
            device.fail_edge = 1;
            expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_BUSY &&
                   pressed.status == WASH_OPS_BUSY &&
                   strcmp(pressed.reason, "press_not_submitted") == 0 &&
                   pressed.press_token == 0 && pressed.terminal == -1 &&
                   pressed.step_count == 1 && pressed.steps[0].state == -3 &&
                   pressed.steps[0].error == MB_ERR_QUEUE_FULL &&
                   pressed.request_count == 0,
                   "failed ON has no held token and keeps the enqueue error");
            if(attempt == 0) {
                expect(wash_ops_query_request(ops, pressed.boot_id, caller.connection_id,
                       caller.request_seq, caller.level, &again) == WASH_OPS_BUSY &&
                       strcmp(again.ref, pressed.ref) == 0 && again.press_token == 0,
                       "failed ON remains queryable by request");
                expect(wash_ops_press(ops, &caller, reset->id, &again) == WASH_OPS_BUSY &&
                       strcmp(again.ref, pressed.ref) == 0 && again.press_token == 0,
                       "failed ON replay does not submit another edge");
            }
        }
        expect(device.edges == 0, "nine rejected ON edges write nothing");
        expect(wash_ops_control_release(ops, &caller) == WASH_OPS_OK &&
               wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE && device.edges == 0,
               "failed ON does not trigger an OFF during control release");
        caller.request_seq = 11;
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
               "control reacquires after failed presses");
        caller.control_epoch = epoch;
        caller.request_seq = 12;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK &&
               pressed.press_token != 0 && device.edges == 1,
               "press slot is reusable after nine enqueue failures");
        caller.request_seq = 13;
        expect(wash_ops_release(ops, &caller, pressed.press_token, &receipt) == WASH_OPS_OK &&
               device.edges == 2 && device.last_value == 0,
               "accepted ON still gets one OFF");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
           "acquire before session expiry");
    caller.control_epoch = epoch;
    click = find_click_write();
    if(click != NULL) {
        int writes;
        caller.request_seq = 2;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt) == WASH_OPS_OK,
               "submit before session expiry");
        wash_ops_poll(ops, 20);
        wash_ops_session_lost(ops, caller.connection_id, 30);
        wash_ops_poll(ops, 40);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
               "same socket reacquires after login");
        caller.control_epoch = epoch;
        writes = device.writes;
        caller.request_seq = 1;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &again) == WASH_OPS_DENIED &&
               strcmp(again.reason, "stale_request") == 0,
               "session expiry keeps the socket sequence floor");
        expect(device.writes == writes, "old sequence after relogin writes nothing");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    {
        static const char rw_input[] =
            "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|681a726b-370b-42a0-b6c4-ef64ab2fdd76|input";
        wash_caller_t local = {0};
        local.level = 4;
        local.boot_id = wash_ops_boot_id(ops);
        store.auto_complete = 1;
        store.error = EIO;
        expect(wash_ops_submit(ops, &local, rw_input, 1, 3, &receipt) == WASH_OPS_OK,
               "save failure fixture accepted");
        wash_ops_poll(ops, 20);
        expect(wash_ops_query_ref(ops, receipt.ref, local.level, &again) == WASH_OPS_DENIED &&
               again.terminal == -1 && again.step_count == 1 &&
               again.steps[0].state == -1 && again.steps[0].error == EIO,
               "failed save keeps one rejected step and its error");
    }
    wash_ops_destroy(ops);

    reset = find_reset();
    expect(reset != NULL, "reset operation exists");
    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire press");
    caller.control_epoch = epoch;
    if(reset != NULL) {
        wash_ops_receipt_t pressed, released;
        uint64_t token;
        int edges;
        caller.request_seq = 2;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "press");
        token = pressed.press_token;
        expect(token != 0 && device.edges == 1 && device.last_value == 1, "press sends one ON");
        wash_ops_poll(ops, 1000);
        caller.request_seq = 3;
        expect(wash_ops_release(ops, &caller, token, &released) == WASH_OPS_OK, "release");
        edges = device.edges;
        expect(device.edges == 2 && device.last_value == 0, "release sends one OFF");
        expect(wash_ops_release(ops, &caller, token, &released) == WASH_OPS_OK, "duplicate release");
        expect(device.edges == edges, "duplicate release does not write");
        /* New control epoch must ignore the old release token. */
        expect(wash_ops_control_release(ops, &caller) == WASH_OPS_OK, "release control");
        wash_ops_poll(ops, 1000);
        caller.request_seq = 4;
        caller.control_epoch = 0;
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "second acquire");
        caller.control_epoch = epoch;
        caller.request_seq = 5;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "second press");
        edges = device.edges;
        caller.request_seq = 6;
        caller.control_epoch = epoch;
        expect(wash_ops_release(ops, &caller, token, &released) == WASH_OPS_MISMATCH, "old release does not match new press");
        expect(device.edges == edges, "old release writes nothing");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
           "acquire before rejected release");
    caller.control_epoch = epoch;
    reset = find_reset();
    if(reset != NULL) {
        wash_ops_receipt_t pressed;
        int edges;
        caller.request_seq = 2;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK,
               "press before rejected release");
        device.fail_edge = 1;
        caller.request_seq = 3;
        edges = device.edges;
        expect(wash_ops_release(ops, &caller, pressed.press_token, &receipt) == WASH_OPS_BUSY &&
               strcmp(receipt.reason, "release_not_submitted") == 0,
               "failed release reports not submitted");
        expect(wash_ops_release(ops, &caller, pressed.press_token, &again) == WASH_OPS_FAULT &&
               strcmp(again.reason, "release_not_submitted") == 0,
               "failed release cannot masquerade as accepted on retry");
        expect(device.edges == edges, "failed release is not resent");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire disconnect");
    caller.control_epoch = epoch;
    if(reset != NULL) {
        wash_ops_receipt_t pressed;
        int edges;
        caller.request_seq = 8;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "press before drop");
        edges = device.edges;
        wash_ops_connection_lost(ops, caller.connection_id, 50);
        expect(device.edges == edges + 1 && device.last_value == 0, "disconnect submits one release");
        edges = device.edges;
        wash_ops_connection_lost(ops, caller.connection_id, 80);
        expect(device.edges == edges, "second disconnect does not release again");
    }
    wash_ops_destroy(ops);

    /* Press classified rejected, release confirmed: acquire must look at the release edge. */
    make_ops(&ops, &device, &store);
    device.completed = 0;
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire mixed outcome");
    caller.control_epoch = epoch;
    if(reset != NULL) {
        wash_ops_receipt_t pressed;
        caller.request_seq = 9;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "press pending");
        device.outcome = MB_WRITE_REJECTED;
        device.completed = 1;
        wash_ops_poll(ops, 10);
        device.outcome = MB_WRITE_CONFIRMED;
        caller.request_seq = 10;
        expect(wash_ops_release(ops, &caller, pressed.press_token, &receipt) == WASH_OPS_OK, "release after rejected press");
        wash_ops_poll(ops, 20);
        expect(wash_ops_control_release(ops, &caller) == WASH_OPS_OK, "end mixed control");
        wash_ops_poll(ops, 30);
        expect(wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE, "confirmed release clears a rejected press");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    {
        int16_t local_points[] = {199, 201};
        int16_t remote_points[] = {201, 202};
        expect(wash_ops_set_local_subscription(ops, local_points, 2, 0) == 0, "local sub");
        expect(wash_ops_set_remote_subscription(ops, 4, remote_points, 2) == 0, "remote sub");
        expect(wash_ops_copy_subscription(ops, merged, 8) == 3, "merged count");
        wash_ops_set_local_subscription(ops, local_points, 1, 0);
        expect(wash_ops_copy_subscription(ops, merged, 8) == 3, "page change keeps remote points");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    click = find_click_write();
    if(click) {
        wash_caller_t local = {0};
        int local_writes, remote_point, remote_value;
        local.level = 4;
        local.boot_id = wash_ops_boot_id(ops);
        expect(wash_ops_submit(ops, &local, click->id, 0, 0, &receipt) == WASH_OPS_OK, "local entry accepts the operation");
        wash_ops_poll(ops, 50);
        local_writes = device.writes;
        remote_point = device.last_point;
        remote_value = device.last_value;
        wash_ops_destroy(ops);
        make_ops(&ops, &device, &store);
        caller = remote_caller(ops, 1);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "remote entry acquires");
        caller.control_epoch = epoch;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt) == WASH_OPS_OK, "remote entry accepts the same operation");
        wash_ops_poll(ops, 50);
        expect(device.writes == local_writes && device.last_point == remote_point &&
               device.last_value == remote_value, "local and network produce the same write");
        wash_ops_destroy(ops);
    }

    make_ops(&ops, &device, &store);
    click = find_click_write();
    if(click != NULL) {
        wash_caller_t local = {0};
        device.completed = 0;
        local.level = 4;
        local.boot_id = wash_ops_boot_id(ops);
        expect(wash_ops_submit(ops, &local, click->id, 0, 0, &receipt) == WASH_OPS_OK,
               "local request accepted before handover");
        caller = remote_caller(ops, 1);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_BUSY &&
               strcmp(reason, "operation_pending") == 0,
               "unfinished local write blocks remote handover");
        device.completed = 1;
        wash_ops_poll(ops, 50);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
               "confirmed local write permits handover");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire for local denial");
    click = find_click_write();
    if(click != NULL) {
        wash_caller_t local = {0};
        int writes;
        local.level = 4;
        local.boot_id = wash_ops_boot_id(ops);
        writes = device.writes;
        expect(wash_ops_submit(ops, &local, click->id, 0, 0, &receipt) == WASH_OPS_LOCKED,
               "local direct call is rejected during remote control");
        expect(device.writes == writes, "rejected local call writes nothing");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire heartbeat");
    caller.control_epoch = epoch;
    wash_ops_poll(ops, 1000);
    expect(wash_ops_control_state(ops) == WASH_CONTROL_REMOTE, "first poll starts the miss budget");
    wash_ops_control_heartbeat(ops, &caller, 2000);
    wash_ops_poll(ops, 4999);
    expect(wash_ops_control_state(ops) == WASH_CONTROL_REMOTE, "heartbeat within 3s keeps control");
    wash_ops_poll(ops, 5000);
    expect(wash_ops_control_state(ops) != WASH_CONTROL_REMOTE, "3s without heartbeat starts winding");
    wash_ops_destroy(ops);

    reset = find_reset();
    make_ops(&ops, &device, &store);
    device.completed = 0;
    if(reset != NULL) {
        wash_ops_receipt_t pressed;
        wash_caller_t local = {0};
        int edges;
        local.level = 4;
        local.boot_id = wash_ops_boot_id(ops);
        local.request_seq = 2;
        expect(wash_ops_press(ops, &local, reset->id, &pressed) == WASH_OPS_OK, "local press before handover");
        local.request_seq = 3;
        expect(wash_ops_release(ops, &local, pressed.press_token, &receipt) == WASH_OPS_OK, "local release submitted");
        edges = device.edges;
        caller = remote_caller(ops, 1);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_BUSY,
               "pending release blocks acquire after the button is up");
        device.expire = 1;
        wash_ops_poll(ops, 100);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_BUSY,
               "unconfirmed local release still blocks acquire");
        expect(device.edges == edges, "rejected acquire does not write");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    device.completed = 0;
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire drop unconfirmed");
    caller.control_epoch = epoch;
    if(reset != NULL) {
        wash_ops_receipt_t pressed;
        int edges;
        wash_caller_t other;
        caller.request_seq = 2;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "press before unconfirmed drop");
        other = caller;
        other.connection_id = 9;
        other.request_seq = 3;
        edges = device.edges;
        expect(wash_ops_release(ops, &other, pressed.press_token, &receipt) == WASH_OPS_MISMATCH,
               "another client cannot release");
        expect(device.edges == edges, "foreign release writes nothing");
        wash_ops_connection_lost(ops, caller.connection_id, 50);
        edges = device.edges;
        device.expire = 1;
        wash_ops_poll(ops, 80);
        expect(wash_ops_control_state(ops) == WASH_CONTROL_FAULT, "unconfirmed release fault-locks");
        expect(device.edges == edges, "classifying unconfirmed does not resend");
        wash_ops_connection_lost(ops, caller.connection_id, 90);
        wash_ops_poll(ops, 100);
        expect(device.edges == edges, "fault lock does not resend the release");
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_FAULT,
               "fault lock has no network unlock");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    device.completed = 0;
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire full table");
    caller.control_epoch = epoch;
    click = find_click_write();
    if(reset != NULL && click != NULL) {
        wash_ops_receipt_t pressed;
        int edges, n;
        caller.request_seq = 2;
        expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "press before filling results");
        for(n = 0; n < 40; ++n) {
            caller.request_seq = (uint64_t)(10 + n);
            if(wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt) == WASH_OPS_BUSY) break;
        }
        expect(n < 40, "result table eventually refuses a new copy");
        edges = device.edges;
        caller.request_seq = 80;
        expect(wash_ops_release(ops, &caller, pressed.press_token, &receipt) == WASH_OPS_OK,
               "release is accepted when the result table is full");
        expect(device.edges == edges + 1 && device.last_value == 0, "full table does not drop the OFF");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    caller = remote_caller(ops, 1);
    expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire expiry");
    caller.control_epoch = epoch;
    click = find_click_write();
    if(click != NULL) {
        wash_ops_receipt_t first, queried;
        int writes, n;
        caller.request_seq = 2;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &first) == WASH_OPS_OK, "operation that will expire");
        wash_ops_poll(ops, 10);
        for(n = 0; n < 40; ++n) {
            caller.request_seq = (uint64_t)(3 + n);
            (void)wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt);
            wash_ops_poll(ops, (uint32_t)(20 + n));
        }
        writes = device.writes;
        expect(wash_ops_query_ref(ops, first.ref, 4, &queried) == WASH_OPS_UNAVAILABLE,
               "expired record cannot be confirmed");
        expect(device.writes == writes, "expired query writes nothing");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    reset = find_reset();
    if(reset != NULL) {
        int n, edges;
        caller = remote_caller(ops, 1);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire press reuse");
        caller.control_epoch = epoch;
        for(n = 0; n < 9; ++n) {
            wash_ops_receipt_t pressed;
            caller.request_seq = (uint64_t)(2 + n * 2);
            expect(wash_ops_press(ops, &caller, reset->id, &pressed) == WASH_OPS_OK, "press slot is reused after release");
            wash_ops_poll(ops, (uint32_t)(10 + n));
            caller.request_seq++;
            expect(wash_ops_release(ops, &caller, pressed.press_token, &receipt) == WASH_OPS_OK, "release confirms");
            wash_ops_poll(ops, (uint32_t)(20 + n));
        }
        edges = device.edges;
        caller.request_seq = 0;
        expect(wash_ops_press(ops, &caller, reset->id, &receipt) == WASH_OPS_DENIED, "remote sequence 0 is rejected");
        expect(device.edges == edges, "rejected sequence writes nothing");
    }
    wash_ops_destroy(ops);

    make_ops(&ops, &device, &store);
    click = find_click_write();
    if(click != NULL) {
        int n, writes;
        for(n = 0; n < 32; ++n) {
            caller = remote_caller(ops, 1);
            caller.connection_id = (uint64_t)(100 + n);
            expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire to fill registry");
            caller.control_epoch = epoch;
            caller.request_seq = 2;
            expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt) == WASH_OPS_OK, "register a live sequence");
            wash_ops_poll(ops, (uint32_t)(10 + n));
            expect(wash_ops_control_release(ops, &caller) == WASH_OPS_OK, "release control before next client");
            wash_ops_poll(ops, (uint32_t)(40 + n));
        }
        caller = remote_caller(ops, 1);
        caller.connection_id = 200;
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK, "acquire with a full registry");
        caller.control_epoch = epoch;
        caller.request_seq = 2;
        writes = device.writes;
        expect(wash_ops_submit(ops, &caller, click->id, 0, 0, &receipt) == WASH_OPS_BUSY, "full registry refuses the operation");
        expect(strcmp(receipt.reason, "registry_full") == 0, "full registry names the reason");
        expect(device.writes == writes, "unregistered operation writes nothing");
    }
    wash_ops_destroy(ops);

    check_input_admission();
    check_operation_origins();
    check_subscription_publication();
    check_direct_shutdown();
    check_recovery();
    check_alarm_points();
    check_tracker();
    if(failures) {
        fprintf(stderr, "%d business checks failed\n", failures);
        return 1;
    }
    printf("business ops checks passed\n");
    return 0;
}
