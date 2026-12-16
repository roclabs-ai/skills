/* The production business runtime, linked to a small test-only catalog.
 * These combinations replace synthetic UI widgets that ran a second engine. */
#include "business/wash_ops.h"
#include "business/wash_catalog_data.h"
#include "app/wash_local_state_internal.h"
#include "platform/wash_cond.h"
#include "storage/wash_operation_log.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>

#define BIT(op, point) {.argument="", .kind=WASH_CONTROL_ACTION_MODBUS_BIT, .operation=op, .point_id=point}
#define LOCAL(op, reg) {.argument="", .kind=WASH_CONTROL_ACTION_LOCAL_BIT, .operation=op, .point_id=-1, .register_id=reg, .address=777, .pulse_ms=20}
const wash_catalog_step_t wash_catalog_steps[] = {
    BIT(WASH_ACTION_OP_ON, MB_COIL_51), BIT(WASH_ACTION_OP_OFF, MB_COIL_51),
    BIT(WASH_ACTION_OP_TOGGLE, MB_COIL_51), BIT(WASH_ACTION_OP_RESET, MB_COIL_65),
    BIT(WASH_ACTION_OP_ON, MB_COIL_51), BIT(WASH_ACTION_OP_ON, MB_COIL_53),
    BIT(WASH_ACTION_OP_ON, MB_COIL_207), BIT(WASH_ACTION_OP_ON, MB_HR_57),
    BIT(WASH_ACTION_OP_ON_PULSE, MB_COIL_51),
    LOCAL(WASH_ACTION_OP_RESET, WASH_LOCAL_REGISTER_RW),
    LOCAL(WASH_ACTION_OP_ON_PULSE, WASH_LOCAL_REGISTER_RW),
    LOCAL(WASH_ACTION_OP_ON_PULSE, WASH_LOCAL_REGISTER_LW)
};
#define OP(name, start, count, read) {.id=name, .screen_uuid="fixture", .widget_uuid=name, .component_id=name, .interaction="click", .label_zh=name, .read_point_id=read, .write_point_id=-1, .supported=1, .widget_kind=WASH_WIDGET_BUTTON, .step_start=start, .step_count=count}
const wash_catalog_operation_t wash_catalog_operations[] = {
    OP("on", 0, 1, -1), OP("off", 1, 1, -1), OP("toggle", 2, 1, -1),
    OP("toggle-feedback", 2, 1, MB_COIL_207), OP("hold", 3, 1, -1),
    OP("pair", 4, 2, -1), OP("read-only", 6, 1, -1),
    OP("non-coil", 7, 1, -1), OP("device-pulse", 8, 1, -1),
    OP("local-hold", 9, 1, -1), OP("saved-pulse", 10, 1, -1),
    OP("temporary-pulse", 11, 1, -1)
};
const size_t wash_catalog_step_count = sizeof(wash_catalog_steps) / sizeof(wash_catalog_steps[0]);
const size_t wash_catalog_operation_count = sizeof(wash_catalog_operations) / sizeof(wash_catalog_operations[0]);
const wash_condition_t wash_catalog_conditions[] = {{0}};
const size_t wash_catalog_condition_count = 0;
const wash_catalog_alarm_t wash_catalog_alarms[] = {{0}};
const size_t wash_catalog_alarm_count = 0;

typedef struct {
    wash_ops_t *ops;
    wash_caller_t caller;
    mb_snapshot_t snapshot;
    int snapshot_error, snapshot_calls, reject_point, write_count, attempts, completed;
    struct { int point, value, edge, priority; mb_request_origin_t origin; } writes[16];
    int errors[16];
    uint8_t exceptions[16];
    wash_local_state_t local;
    wash_setting_t changes[WASH_SETTINGS_CAPACITY];
    size_t change_count;
    uint64_t ticket, next_ticket, save_operation;
    int pending, ready, external_busy, save_error, saves;
} fixture_t;

static int snapshot(void *ctx, mb_snapshot_t *out)
{
    fixture_t *f = ctx; ++f->snapshot_calls;
    if(f->snapshot_error) return f->snapshot_error;
    *out = f->snapshot; return MB_OK;
}
static int write_value(fixture_t *f, int point, int32_t value, int priority,
                       mb_request_origin_t origin, uint64_t *id, int edge)
{
    ++f->attempts; *id = 0;
    if(point == f->reject_point) return MB_ERR_QUEUE_FULL;
    assert(f->write_count < 16);
    int i = f->write_count++;
    f->writes[i].point = point; f->writes[i].value = value;
    f->writes[i].priority = priority; f->writes[i].origin = origin;
    f->writes[i].edge = edge; *id = (uint64_t)i + 1; return MB_OK;
}
static int write_request(void *ctx, int point, int32_t value, int priority,
                         mb_request_origin_t origin, uint64_t *id)
{ return write_value(ctx, point, value, priority, origin, id, 0); }
static int edge_request(void *ctx, int point, int32_t value, int priority,
                        mb_request_origin_t origin, uint64_t *id)
{ return write_value(ctx, point, value, priority, origin, id, 1); }
static int query(void *ctx, uint64_t id, const mb_request_origin_t *owner, mb_request_result_t *out)
{
    fixture_t *f = ctx; assert(id && id <= (uint64_t)f->write_count);
    int i = (int)id - 1;
    assert(owner->operation_id == f->writes[i].origin.operation_id);
    memset(out, 0, sizeof(*out)); out->state = f->completed ? MB_REQUEST_COMPLETED : MB_REQUEST_RUNNING;
    out->audit.sent = 1; out->audit.step_result = f->errors[i];
    out->audit.step_exception_code = f->exceptions[i]; return MB_OK;
}
static wash_local_state_t *local(void *ctx) { return &((fixture_t *)ctx)->local; }
static int busy(void *ctx)
{ fixture_t *f = ctx; return f->pending || f->ready || f->external_busy; }
static int save(void *ctx, const wash_setting_t *changes, size_t count,
                uint64_t operation, int remote, uint64_t *ticket)
{
    fixture_t *f = ctx; (void)remote;
    if(busy(f)) return EBUSY;
    assert(count <= WASH_SETTINGS_CAPACITY);
    memcpy(f->changes, changes, count * sizeof(*changes)); f->change_count = count;
    f->pending = 1; f->save_operation = operation; ++f->saves;
    f->ticket = ++f->next_ticket; *ticket = f->ticket; return 0;
}
static int take(void *ctx, uint64_t ticket, wash_app_save_result_t *out)
{
    fixture_t *f = ctx;
    if(ticket != f->ticket || !f->ready) return 0;
    memset(out, 0, sizeof(*out)); out->ticket = ticket; out->error = f->save_error;
    f->ready = 0; return 1;
}
static void complete_save(fixture_t *f, int error)
{
    assert(f->pending); f->pending = 0; f->ready = 1; f->save_error = error;
    if(!error) assert(!wash_local_state_restore(&f->local, f->changes, f->change_count));
}
static void start(fixture_t *f)
{
    memset(f, 0, sizeof(*f)); f->reject_point = -1;
    wash_setting_t initial = {777, 0}; assert(!wash_local_state_restore(&f->local, &initial, 1));
    f->caller.level = 4; f->caller.operation_scope_id = wash_operation_log_next_id();
    wash_ops_device_t device = {.snapshot=snapshot, .write=write_request, .edge=edge_request, .query=query, .ctx=f};
    wash_ops_store_t store = {.local=local, .submit_settings=save, .save_busy=busy, .take_save=take, .ctx=f};
    assert(!wash_ops_create_with(&f->ops, &device, &store));
}
static void poll(fixture_t *f) { wash_ops_poll(f->ops, (uint32_t)wash_monotonic_ms()); }
static wash_ops_receipt_t result(fixture_t *f, wash_ops_receipt_t receipt)
{
    wash_ops_receipt_t out; poll(f);
    int status = wash_ops_query_ref(f->ops, receipt.ref, 4, &out);
    assert(status == (int)out.status && !strcmp(receipt.ref, out.ref)); return out;
}
static uint32_t value(fixture_t *f, uint32_t reg)
{ uint32_t v = 0; assert(!wash_local_state_get(&f->local, reg, 777, &v)); return v; }

static void command_cases(void)
{
    fixture_t f; wash_ops_receipt_t r;
    const char *names[] = {"on", "off", "toggle", "toggle-feedback"};
    for(unsigned i = 0; i < 4; ++i) {
        start(&f); f.snapshot.quality[MB_COIL_51] = f.snapshot.quality[MB_COIL_207] = MB_QUALITY_GOOD;
        f.snapshot.values[MB_COIL_207] = 1;
        assert(wash_ops_submit(f.ops, &f.caller, names[i], 0, 0, &r) == WASH_OPS_OK);
        assert(f.write_count == 1 && f.writes[0].point == MB_COIL_51);
        assert(f.writes[0].value == (i == 0 || i == 2));
        assert(f.snapshot_calls == (i >= 2));
        f.completed = 1; assert(result(&f, r).terminal == 1); wash_ops_destroy(f.ops);
    }
    for(unsigned i = 0; i < 2; ++i) {
        start(&f); f.snapshot.quality[MB_COIL_51] = MB_QUALITY_STALE;
        f.snapshot_error = i ? MB_ERR_TIMEOUT : 0;
        assert(wash_ops_submit(f.ops, &f.caller, "toggle", 0, 0, &r) == WASH_OPS_OK);
        r = result(&f, r); assert(r.terminal == -1 && !f.write_count && r.steps[0].error == MB_ERR_STALE);
        wash_ops_destroy(f.ops);
    }
    start(&f); assert(wash_ops_submit(f.ops, &f.caller, "read-only", 0, 0, &r) == WASH_OPS_DENIED);
    assert(!f.attempts); wash_ops_destroy(f.ops);
    const char *unsupported[] = {"non-coil", "device-pulse", "hold"};
    for(unsigned i = 0; i < 3; ++i) {
        start(&f); assert(wash_ops_submit(f.ops, &f.caller, unsupported[i], 0, 0, &r) == WASH_OPS_OK);
        assert(result(&f, r).terminal == -1 && !f.attempts); wash_ops_destroy(f.ops);
    }
}

static void combined_results(void)
{
    for(int partial = 0; partial <= 1; ++partial) {
        fixture_t f; wash_ops_receipt_t r; start(&f);
        if(partial) f.reject_point = MB_COIL_53;
        assert(wash_ops_submit(f.ops, &f.caller, "pair", 0, 0, &r) == WASH_OPS_OK);
        assert(f.attempts == 2 && f.write_count == (partial ? 1 : 2));
        assert(result(&f, r).terminal == 0); /* Wait for every accepted request. */
        if(partial) f.errors[0] = MB_ERR_TIMEOUT;
        else { f.errors[1] = MB_ERR_EXCEPTION; f.exceptions[1] = 2; }
        f.completed = 1; r = result(&f, r);
        assert(r.terminal == (partial ? -2 : -1));
        assert(r.steps_not_submitted == partial);
        assert(r.steps_unconfirmed == partial && r.steps_rejected == !partial);
        assert(f.writes[0].origin.operation_id == f.caller.operation_scope_id);
        if(!partial) assert(f.writes[1].origin.operation_id == f.writes[0].origin.operation_id);
        wash_ops_destroy(f.ops);
    }
}

static void hold_cases(void)
{
    fixture_t f; wash_ops_receipt_t on, off; start(&f);
    assert(wash_ops_press(f.ops, &f.caller, "hold", &on) == WASH_OPS_OK);
    assert(wash_ops_release(f.ops, &f.caller, on.press_token, &off) == WASH_OPS_OK);
    assert(wash_ops_release(f.ops, &f.caller, on.press_token, &off) == WASH_OPS_OK);
    assert(f.write_count == 2 && f.writes[0].value == 1 && f.writes[1].value == 0);
    assert(f.writes[0].edge && f.writes[1].edge && f.writes[1].priority);
    assert(!f.snapshot_calls); f.completed = 1; poll(&f); wash_ops_destroy(f.ops);

    start(&f);
    assert(wash_ops_press(f.ops, &f.caller, "local-hold", &on) == WASH_OPS_OK && f.pending);
    uint64_t local_id = f.save_operation;
    assert(wash_ops_release(f.ops, &f.caller, on.press_token, &off) == WASH_OPS_BUSY);
    assert(f.saves == 1 && value(&f, WASH_LOCAL_REGISTER_RW) == 0);
    complete_save(&f, 0); poll(&f); assert(value(&f, WASH_LOCAL_REGISTER_RW) == 1);
    f.external_busy = 1; /* Another save, such as a native password editor. */
    f.caller.operation_scope_id = wash_operation_log_next_id();
    wash_ops_receipt_t device;
    assert(wash_ops_press(f.ops, &f.caller, "hold", &device) == WASH_OPS_OK);
    assert(wash_ops_release(f.ops, &f.caller, device.press_token, &off) == WASH_OPS_OK);
    assert(f.writes[1].value == 0 && f.writes[1].origin.operation_id == f.caller.operation_scope_id);
    assert(wash_ops_release(f.ops, &f.caller, on.press_token, &off) == WASH_OPS_BUSY && f.saves == 1);
    f.external_busy = 0;
    assert(wash_ops_release(f.ops, &f.caller, on.press_token, &off) == WASH_OPS_OK);
    assert(f.save_operation == local_id && f.saves == 2);
    complete_save(&f, 0); f.completed = 1; poll(&f);
    assert(value(&f, WASH_LOCAL_REGISTER_RW) == 0); wash_ops_destroy(f.ops);

    start(&f); assert(wash_ops_press(f.ops, &f.caller, "local-hold", &on) == WASH_OPS_OK);
    wash_ops_begin_shutdown(f.ops); assert(f.saves == 1); /* OFF waits for accepted ON. */
    complete_save(&f, 0); poll(&f);
    assert(f.saves == 2 && f.pending && f.changes[0].value == 0);
    complete_save(&f, EIO); poll(&f);
    assert(wash_ops_flush(f.ops, 1) != 0); wash_ops_destroy(f.ops);
}

static void pulse_cases(void)
{
    fixture_t f; wash_ops_receipt_t r;
    start(&f); assert(wash_ops_submit(f.ops, &f.caller, "temporary-pulse", 0, 0, &r) == WASH_OPS_OK);
    assert(value(&f, WASH_LOCAL_REGISTER_LW) == 1);
    wash_ops_poll(f.ops, (uint32_t)wash_monotonic_ms() + 100);
    assert(value(&f, WASH_LOCAL_REGISTER_LW) == 0); wash_ops_destroy(f.ops);
    start(&f); assert(wash_ops_submit(f.ops, &f.caller, "saved-pulse", 0, 0, &r) == WASH_OPS_OK);
    uint64_t origin = f.save_operation;
    wash_ops_poll(f.ops, (uint32_t)wash_monotonic_ms() + 100);
    assert(f.saves == 1 && value(&f, WASH_LOCAL_REGISTER_RW) == 0);
    complete_save(&f, 0); poll(&f);
    assert(value(&f, WASH_LOCAL_REGISTER_RW) == 1);
    wash_ops_poll(f.ops, (uint32_t)wash_monotonic_ms() + 100);
    assert(f.saves == 2 && f.pending && f.save_operation == origin);
    complete_save(&f, 0); poll(&f);
    assert(value(&f, WASH_LOCAL_REGISTER_RW) == 0); wash_ops_destroy(f.ops);
}

int main(void)
{
    command_cases(); combined_results(); hold_cases(); pulse_cases();
    puts("business actions: mapped writes, toggle, multi-step faults, paired releases, save handoff, pulses PASS");
    return 0;
}
