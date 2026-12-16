/* Exercise the real reply builders, failing exactly one allocation at a time.
 * Later allocations must succeed: otherwise a print failure can hide a missing
 * field. No listener, device, credentials or persistent files are needed. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <libwebsockets.h>
#include "cJSON.h"

static void *queue_alloc(size_t size);
static void tracked_free(void *ptr);
static int writable_requested(struct lws *wsi);
static int socket_write(struct lws *wsi, unsigned char *buf, size_t len,
                        enum lws_write_protocol protocol);
#define malloc queue_alloc
#define free tracked_free
#define lws_callback_on_writable writable_requested
#define lws_write socket_write
#include "net/wash_net.c"
#undef malloc
#undef free
#undef lws_callback_on_writable
#undef lws_write

static void *allocations[4096];
static size_t live_allocations, json_calls, fail_json_at;
static int fail_queue, writable_calls, write_calls, snapshot_unavailable;
static const char *case_name;
static const char *const *expected_writes;
static unsigned expected_write_count, observed_write_count;

static void check(int ok, const char *what)
{
    if(ok) return;
    fprintf(stderr, "FAIL %s (JSON allocation %zu): %s\n", case_name, fail_json_at, what);
    exit(1);
}

static void *tracked_alloc(size_t size)
{
    void *ptr = malloc(size);
    size_t i;
    assert(ptr != NULL);
    for(i = 0; i < sizeof(allocations) / sizeof(allocations[0]); ++i) {
        if(allocations[i] != NULL) continue;
        allocations[i] = ptr;
        ++live_allocations;
        return ptr;
    }
    abort();
}

static void tracked_free(void *ptr)
{
    size_t i;
    if(ptr == NULL) return;
    for(i = 0; i < sizeof(allocations) / sizeof(allocations[0]); ++i) {
        if(allocations[i] != ptr) continue;
        allocations[i] = NULL;
        --live_allocations;
        free(ptr);
        return;
    }
    check(0, "free of untracked or already freed allocation");
}

static void *json_alloc(size_t size)
{
    ++json_calls;
    if(json_calls == fail_json_at) return NULL;
    return tracked_alloc(size);
}

static void *queue_alloc(size_t size)
{
    if(fail_queue) { fail_queue = 0; return NULL; }
    return tracked_alloc(size);
}

static int writable_requested(struct lws *wsi)
{
    (void)wsi;
    ++writable_calls;
    return 0;
}

static int socket_write(struct lws *wsi, unsigned char *buf, size_t len,
                        enum lws_write_protocol protocol)
{
    (void)wsi; (void)protocol;
    if(expected_writes) {
        cJSON *root = cJSON_Parse((const char *)buf);
        const cJSON *type = cJSON_GetObjectItemCaseSensitive(root, "type");
        check(observed_write_count < expected_write_count && cJSON_IsString(type) &&
              strcmp(type->valuestring, expected_writes[observed_write_count]) == 0,
              "control priority preserves the expected response/event order");
        ++observed_write_count;
        cJSON_Delete(root);
    }
    ++write_calls;
    return (int)len;
}

static int device_snapshot(void *ctx, mb_snapshot_t *out)
{
    (void)ctx;
    if(snapshot_unavailable) return MB_ERR_NO_CONN;
    memset(out, 0, sizeof(*out));
    out->data_valid = 1;
    out->updated_ms = 123456;
    for(int i = 0; i < MB_POINT_COUNT; ++i) {
        out->values[i] = (uint32_t)(i * 11 + 1);
        out->quality[i] = 2;
        out->point_updated_ms[i] = (uint64_t)i * 1000 + 123;
    }
    return MB_OK;
}

typedef enum {
    CATALOG, CATALOG_INPUT, CATALOG_MACHINE, CATALOG_EMPTY, ALARMS, ALARMS_EMPTY, QUERY, QUERY_EMPTY,
    STATUS, STATUS_UNAVAILABLE, HELLO, BASIC, DEVICE_INFO, DEVICE_INFO_MISSING,
    ALARM_HISTORY_EMPTY, LOG_PAGE, PUBLIC_STATUS, ALARM_CHANGE, POINTS,
    SNAPSHOT, SNAPSHOT_EMPTY, SNAPSHOT_TIMEOUT
} reply_case_t;

static const char *const names[] = {
    "catalog", "input catalog", "machine catalog", "empty catalog", "alarms", "empty alarms", "query", "empty query",
    "status", "unavailable status", "hello", "basic reply", "device info", "missing device ID",
    "empty alarm history", "operation log", "public status", "alarm change", "48 points",
    "snapshot with 48 points", "snapshot without points", "snapshot timeout"
};
static const uint64_t sequence = UINT64_C(9007199254740991);

static int catalog_page(reply_case_t kind)
{
    const wash_catalog_operation_t *op;
    if(kind == CATALOG) return 0;
    if(kind == CATALOG_EMPTY) return (int)wash_catalog_operation_count;
    op = wash_catalog_find(kind == CATALOG_INPUT ?
        "0725834a-42aa-4eff-8902-05641955b448|6789d3cf-39be-4a63-a6b5-b3ec62dfc363|input" :
        "b26b4516-447c-4fb9-8e5e-31f4a189c5fa|681a726b-370b-42a0-b6c4-ef64ab2fdd76|input");
    check(op != NULL, "catalog fixture operation exists");
    return (int)(op - wash_catalog_operations) / 8;
}

static void init_session(wash_ws_t *ws, wash_net_t *net, reply_case_t kind)
{
    wash_caller_t caller = {.remote=1, .connection_id=UINT64_MAX, .level=2};
    assert(live_allocations == 0);
    memset(ws, 0, sizeof(*ws));
    ws->net = net;
    ws->connection_id = caller.connection_id;
    memset(&net->identity, 0, sizeof(net->identity));
    if(kind == DEVICE_INFO)
        assert(wash_device_identity_from_serial("00000000000000000000000000000033", &net->identity) == 0);
    if(kind == ALARM_CHANGE) {
        ws->alarm_states = tracked_alloc(wash_catalog_alarm_count);
        memset(ws->alarm_states, WASH_ALARM_UNKNOWN, wash_catalog_alarm_count);
        ws->alarm_states[0] = 0xff;
    }
    ws->sub_count = kind == POINTS || kind == SNAPSHOT || kind == SNAPSHOT_TIMEOUT ? WASH_OPS_SUB_POINTS : 0;
    for(size_t i = 0; i < ws->sub_count; ++i) {
        ws->sub_points[i] = (int16_t)((i * 7) % MB_POINT_COUNT);
        ws->sub_value[i] = 77;
        ws->sub_quality[i] = 1;
        ws->sub_updated[i] = 99;
    }
    net->clients = 1;
    remember_session(net, ws);
    check(wash_ops_control_acquire(net->ops, &caller, &ws->control_epoch, NULL) == WASH_OPS_OK,
          "new connection can acquire control after previous cleanup");
    json_calls = 0;
    fail_json_at = 0;
    fail_queue = 0;
    writable_calls = write_calls = 0;
    snapshot_unavailable = kind == STATUS_UNAVAILABLE || kind == SNAPSHOT_TIMEOUT;
}

static void send_case(wash_ws_t *ws, reply_case_t kind)
{
    wash_ops_receipt_t receipt = {.terminal=-2, .step_count=WASH_OPS_MAX_STEPS,
        .steps_confirmed=4, .steps_rejected=4, .steps_unconfirmed=4,
        .steps_not_submitted=4, .request_count=8};
    strcpy(receipt.ref, "12345678:18446744073709551615");
    for(int i = 0; i < WASH_OPS_MAX_STEPS; ++i) {
        receipt.steps[i] = (wash_ops_step_receipt_t){.index=i, .point_id=i,
            .value=-i, .request_id=UINT64_MAX, .state=1, .error=0, .exception_code=0};
    }
    switch(kind) {
    case CATALOG: case CATALOG_INPUT: case CATALOG_MACHINE: case CATALOG_EMPTY:
        send_catalog(ws, sequence, catalog_page(kind)); break;
    case ALARMS: send_alarms(ws, sequence, 0); break;
    case ALARMS_EMPTY: send_alarms(ws, sequence, (int)wash_catalog_alarm_count); break;
    case QUERY: send_query_result(ws, "query", sequence, WASH_OPS_OK, &receipt); break;
    case QUERY_EMPTY:
        memset(&receipt, 0, sizeof(receipt));
        send_query_result(ws, "query_request", sequence, WASH_OPS_NOT_FOUND, &receipt);
        break;
    case STATUS: case STATUS_UNAVAILABLE: send_status(ws, sequence); break;
    case HELLO: send_hello(ws); break;
    case BASIC: reply_status(ws, "heartbeat", "ok", "", sequence); break;
    case DEVICE_INFO: case DEVICE_INFO_MISSING: send_device_info(ws, sequence); break;
    case ALARM_HISTORY_EMPTY: send_alarm_history(ws, sequence, 0); break;
    case LOG_PAGE: {
        wash_operation_log_page_t page = {.total=1, .count=1};
        strcpy(page.rows[0], "{\"session\":\"test\",\"sequence\":18446744073709551615,"
               "\"operation_id\":18446744073709551615,\"request_id\":42,\"parent_request_id\":0,"
               "\"name\":\"Top brush\",\"source\":\"remote\",\"result\":\"write_ack\"}\n");
        send_operation_log(ws, sequence, &page);
        break;
    }
    case PUBLIC_STATUS: send_public_status(ws); break;
    case ALARM_CHANGE: send_alarm_changes(ws); break;
    case POINTS: send_points(ws); break;
    case SNAPSHOT: case SNAPSHOT_EMPTY: case SNAPSHOT_TIMEOUT: {
        wash_points_snapshot_t points;
        wash_public_status_t status;
        uint64_t updated;
        read_points(ws, &points);
        read_public_status(ws, &status, &updated);
        send_snapshot(ws, sequence, kind != SNAPSHOT_TIMEOUT, &status, updated, &points);
        break;
    }
    }
}

static cJSON *field(const cJSON *object, const char *name)
{
    cJSON *value = cJSON_GetObjectItemCaseSensitive(object, name);
    check(value != NULL, name);
    return value;
}

static void string_field(const cJSON *object, const char *name, const char *expected)
{
    cJSON *value = field(object, name);
    check(cJSON_IsString(value) && strcmp(value->valuestring, expected) == 0, name);
}

static void number_field(const cJSON *object, const char *name, double expected)
{
    cJSON *value = field(object, name);
    if(!cJSON_IsNumber(value) || value->valuedouble != expected)
        fprintf(stderr, "%s: got %.17g, expected %.17g\n", name, value->valuedouble, expected);
    check(cJSON_IsNumber(value) && value->valuedouble == expected, name);
}

static void verify_reply(wash_ws_t *ws, reply_case_t kind)
{
    cJSON *root, *items, *item;
    check(!ws->tx_failed && ws->tx_count == 1 && ws->tx_head == ws->tx_tail,
          "one complete reply queued");
    root = cJSON_Parse((const char *)ws->tx_head->data + LWS_PRE);
    check(cJSON_IsObject(root), "valid JSON object");
    if(kind != HELLO && kind != POINTS) {
        number_field(root, "request_seq", kind == PUBLIC_STATUS || kind == ALARM_CHANGE ? 0 : (double)sequence);
        string_field(root, "status", kind == QUERY_EMPTY ? "not_found" :
                     kind == SNAPSHOT_TIMEOUT ? "unavailable" : "ok");
        string_field(root, "reason", kind == SNAPSHOT_TIMEOUT ? "points_timeout" : "");
    }
    switch(kind) {
    case CATALOG: case CATALOG_INPUT: case CATALOG_MACHINE: case CATALOG_EMPTY:
        string_field(root, "type", "catalog");
        number_field(root, "total", (double)wash_catalog_operation_count);
        number_field(root, "page", catalog_page(kind));
        items = field(root, "operations");
        check(cJSON_IsArray(items) && cJSON_GetArraySize(items) == (kind == CATALOG_EMPTY ? 0 : 8), "catalog size");
        for(int i = 0; i < cJSON_GetArraySize(items); ++i) {
            const wash_catalog_operation_t *op = &wash_catalog_operations[catalog_page(kind) * 8 + i];
            const char *command = wash_catalog_remote_command(op);
            const mb_point_desc_t *point = mb_point_by_id(op->read_point_id);
            char label[128];
            item = cJSON_GetArrayItem(items, i);
            string_field(item, "id", op->id);
            string_field(item, "label_zh", catalog_label(op, label, sizeof(label)));
            string_field(item, "interaction", op->interaction);
            string_field(item, "component_id", op->component_id ? op->component_id : "");
            number_field(item, "supported", command != NULL);
            string_field(item, "command", command ? command : "");
            number_field(item, "read_point", point && point->access != MB_ACCESS_WRITE ? op->read_point_id : -1);
            check(cJSON_IsBool(field(item, "value_required")), "catalog value requirement present");
            check(cJSON_IsBool(field(item, "input_has_range")), "catalog range availability present");
            check(cJSON_IsNumber(field(item, "required_level")), "catalog permission present");
            if(strcmp(op->interaction, "input") == 0 && op->input_has_range) {
                number_field(item, "input_min", op->input_min);
                number_field(item, "input_max", op->input_max);
            }
            number_field(item, "write_point", op->write_point_id);
        }
        break;
    case ALARMS: case ALARMS_EMPTY:
        string_field(root, "type", "alarms");
        number_field(root, "total", (double)wash_catalog_alarm_count);
        number_field(root, "page", kind == ALARMS ? 0 : (double)wash_catalog_alarm_count);
        items = field(root, "alarms");
        check(cJSON_IsArray(items) && cJSON_GetArraySize(items) == (kind == ALARMS ? 16 : 0), "alarm size");
        for(int i = 0; i < cJSON_GetArraySize(items); ++i) {
            item = cJSON_GetArrayItem(items, i);
            string_field(item, "addr", wash_catalog_alarms[i].logical_addr);
            string_field(item, "state", "unknown");
        }
        break;
    case QUERY: case QUERY_EMPTY:
        string_field(root, "type", kind == QUERY ? "query" : "query_request");
        string_field(root, "ref", kind == QUERY ? "12345678:18446744073709551615" : "");
        number_field(root, "terminal", kind == QUERY ? -2 : 0);
        number_field(root, "step_count", kind == QUERY ? WASH_OPS_MAX_STEPS : 0);
        number_field(root, "steps_confirmed", kind == QUERY ? 4 : 0);
        number_field(root, "steps_rejected", kind == QUERY ? 4 : 0);
        number_field(root, "steps_unconfirmed", kind == QUERY ? 4 : 0);
        number_field(root, "steps_not_submitted", kind == QUERY ? 4 : 0);
        number_field(root, "request_count", kind == QUERY ? 8 : 0);
        items = field(root, "steps");
        check(cJSON_IsArray(items) && cJSON_GetArraySize(items) == (kind == QUERY ? WASH_OPS_MAX_STEPS : 0), "step count");
        for(int i = 0; i < cJSON_GetArraySize(items); ++i) {
            item = cJSON_GetArrayItem(items, i);
            number_field(item, "index", i);
            number_field(item, "point_id", i);
            number_field(item, "value", -i);
            string_field(item, "request_id", "18446744073709551615");
            number_field(item, "state", 1);
            number_field(item, "error", 0);
            number_field(item, "exception_code", 0);
        }
        break;
    case STATUS: case STATUS_UNAVAILABLE: case PUBLIC_STATUS:
        string_field(root, "type", kind == PUBLIC_STATUS ? "status_changed" : "status");
        check(cJSON_IsString(field(root, "boot_id")), "boot id string");
        string_field(root, "control_state", "remote");
        string_field(root, "control_connection", "18446744073709551615");
        check(cJSON_IsBool(field(root, "device_available")) &&
              cJSON_IsTrue(field(root, "device_available")) == (kind != STATUS_UNAVAILABLE), "device availability");
        check(cJSON_IsBool(field(root, "data_valid")) &&
              cJSON_IsTrue(field(root, "data_valid")) == (kind != STATUS_UNAVAILABLE), "data validity");
        string_field(root, "device_link", kind != STATUS_UNAVAILABLE ? mb_link_state_str(0) : "unavailable");
        number_field(root, "updated_ms", kind != STATUS_UNAVAILABLE ? 123456 : 0);
        if(kind == PUBLIC_STATUS) check(ws->public_sent, "public status cached after enqueue");
        break;
    case HELLO:
        string_field(root, "type", "hello");
        check(cJSON_IsString(field(root, "boot_id")), "boot id string");
        string_field(root, "connection_id", "18446744073709551615");
        break;
    case BASIC: string_field(root, "type", "heartbeat"); break;
    case DEVICE_INFO: case DEVICE_INFO_MISSING:
        string_field(root, "type", "device_info");
        string_field(root, "program_name", "wash-panel");
        string_field(root, "device_name", WASH_DEVICE_NAME);
        string_field(root, "program_version", WASH_PROGRAM_VERSION);
        string_field(root, "protocol_version", "1");
        check(cJSON_IsTrue(field(root, "device_id_available")) == (kind == DEVICE_INFO), "ID availability");
        if(kind == DEVICE_INFO) string_field(root, "device_id", "002430905484");
        else check(cJSON_IsNull(field(root, "device_id")), "unavailable ID remains null");
        check(cJSON_GetObjectItemCaseSensitive(root, "chip_serial") == NULL, "internal full serial stays private");
        break;
    case ALARM_HISTORY_EMPTY:
        string_field(root, "type", "alarm_history");
        number_field(root, "total", 0);
        number_field(root, "page_size", 16);
        string_field(root, "version", "0");
        check(cJSON_GetArraySize(field(root, "records")) == 0, "empty history");
        break;
    case LOG_PAGE:
        string_field(root, "type", "operation_log");
        number_field(root, "page_size", WASH_OPERATION_LOG_PAGE_SIZE);
        number_field(root, "total", 1);
        item = cJSON_GetArrayItem(field(root, "records"), 0);
        string_field(item, "sequence", "18446744073709551615");
        string_field(item, "operation_id", "18446744073709551615");
        string_field(item, "request_id", "42");
        string_field(item, "parent_request_id", "0");
        string_field(item, "name", "Top brush");
        break;
    case ALARM_CHANGE:
        string_field(root, "type", "alarms_changed");
        items = field(root, "alarms");
        check(cJSON_GetArraySize(items) == 1, "only changed alarm sent");
        item = cJSON_GetArrayItem(items, 0);
        number_field(item, "index", 0);
        string_field(item, "state", "unknown");
        string_field(item, "label_zh", wash_catalog_alarms[0].text_zh);
        string_field(item, "label_en", wash_catalog_alarms[0].text_en);
        string_field(item, "label_es", wash_catalog_alarms[0].text_es);
        check(ws->alarm_states[0] == WASH_ALARM_UNKNOWN, "alarm cached after enqueue");
        break;
    case POINTS:
        string_field(root, "type", "points");
        items = field(root, "points");
        check(cJSON_IsArray(items) && cJSON_GetArraySize(items) == WASH_OPS_SUB_POINTS, "points count");
        check(ws->sub_sent, "point cache updated after successful enqueue");
        for(int i = 0; i < WASH_OPS_SUB_POINTS; ++i) {
            int point = ws->sub_points[i];
            item = cJSON_GetArrayItem(items, i);
            number_field(item, "id", point);
            number_field(item, "value", point * 11 + 1);
            number_field(item, "quality", 2);
            number_field(item, "updated_ms", point * 1000 + 123);
        }
        break;
    case SNAPSHOT: case SNAPSHOT_EMPTY: case SNAPSHOT_TIMEOUT: {
        string_field(root, "type", "snapshot");
        cJSON *data = field(root, "data"), *page = field(root, "points");
        string_field(data, "type", "status");
        string_field(data, "status", "ok");
        number_field(data, "updated_ms", kind == SNAPSHOT_TIMEOUT ? 0 : 123456);
        string_field(data, "control_state", "remote");
        string_field(page, "type", "subscribe");
        string_field(page, "status", "ok");
        items = field(page, "points");
        check(cJSON_IsArray(items) && cJSON_GetArraySize(items) == (int)ws->sub_count,
              "snapshot point count");
        check(ws->sub_sent, "snapshot points cached after enqueue");
        for(size_t i = 0; i < ws->sub_count; ++i) {
            item = cJSON_GetArrayItem(items, (int)i);
            number_field(item, "id", ws->sub_points[i]);
            number_field(item, "value", kind == SNAPSHOT_TIMEOUT ? 0 : ws->sub_points[i] * 11 + 1);
            number_field(item, "quality", kind == SNAPSHOT_TIMEOUT ? 0 : 2);
            number_field(item, "updated_ms", kind == SNAPSHOT_TIMEOUT ? 0 : ws->sub_points[i] * 1000 + 123);
        }
        number_field(root, "alarm_total", wash_catalog_alarm_count);
        items = field(root, "alarms");
        check(cJSON_IsArray(items) && cJSON_GetArraySize(items) == (int)wash_catalog_alarm_count,
              "all current alarms included");
        for(size_t i = 0; i < wash_catalog_alarm_count; ++i) {
            item = cJSON_GetArrayItem(items, (int)i);
            number_field(item, "index", i);
            string_field(item, "addr", wash_catalog_alarms[i].logical_addr);
            string_field(item, "label_zh", wash_catalog_alarms[i].text_zh);
            string_field(item, "label_en", wash_catalog_alarms[i].text_en);
            string_field(item, "label_es", wash_catalog_alarms[i].text_es);
            string_field(item, "state", "unknown");
        }
        break;
    }
    }
    cJSON_Delete(root);
}

static void close_session(wash_ws_t *ws)
{
    check(callback_wash(NULL, LWS_CALLBACK_CLOSED, ws, NULL, 0) == 0, "close callback");
    check(!ws->tx_head && !ws->tx_tail && !ws->tx_count && !ws->tx_bytes, "queue cleared");
    check(!ws->net->clients && !ws->net->sessions[0], "session removed");
    check(wash_ops_control_state(ws->net->ops) == WASH_CONTROL_AVAILABLE &&
          wash_ops_control_connection(ws->net->ops) == 0, "remote control released");
    check(live_allocations == 0, "all JSON and queue allocations freed");
}

static void verify_failure(wash_ws_t *ws, unsigned queued)
{
    check(ws->tx_failed && writable_calls > 0, "failure schedules connection closure");
    check(ws->tx_count == queued, "no partial reply queued");
    check(!ws->sub_sent, "failed points not marked as sent");
    check(!ws->public_sent, "failed public status not marked as sent");
    if(ws->alarm_states) check(ws->alarm_states[0] == 0xff, "failed alarm not marked as sent");
    for(size_t i = 0; i < ws->sub_count; ++i)
        check(ws->sub_value[i] == 77 && ws->sub_quality[i] == 1 && ws->sub_updated[i] == 99,
              "failed points preserve previous cache");
    check(live_allocations == queued + (ws->alarm_states != NULL), "no unfinished JSON allocation retained");
    check(callback_wash(NULL, LWS_CALLBACK_SERVER_WRITEABLE, ws, NULL, 0) == -1 && !write_calls,
          "failed connection sends nothing, including earlier queued replies");
    close_session(ws);
}

int main(void)
{
    wash_ops_device_t device = {.snapshot=device_snapshot};
    wash_net_t net = {0};
    wash_ws_t ws;
    cJSON_Hooks hooks = {.malloc_fn=json_alloc, .free_fn=tracked_free};
    size_t total_failures = 0;
    assert(strcmp(machine_category_label(1), "370 / 390") == 0);
    assert(strcmp(machine_category_label(2), "360 / 380") == 0);
    assert(strcmp(machine_category_label(3), "340") == 0);
    assert(machine_category_label(4) == NULL);
    assert(wash_ops_create_with(&net.ops, &device, NULL) == 0);
    cJSON_InitHooks(&hooks);
    for(reply_case_t kind = CATALOG; kind <= SNAPSHOT_TIMEOUT; ++kind) {
        size_t count;
        case_name = names[kind];
        init_session(&ws, &net, kind);
        send_case(&ws, kind);
        count = json_calls;
        verify_reply(&ws, kind);
        close_session(&ws);
        for(size_t nth = 1; nth <= count; ++nth) {
            init_session(&ws, &net, kind);
            fail_json_at = nth;
            send_case(&ws, kind);
            verify_failure(&ws, 0);
            ++total_failures;
        }
        init_session(&ws, &net, kind);
        fail_queue = 1;
        send_case(&ws, kind);
        verify_failure(&ws, 0);
        /* The next connection still produces a complete reply. */
        init_session(&ws, &net, kind);
        send_case(&ws, kind);
        verify_reply(&ws, kind);
        close_session(&ws);
        printf("network replies: %s: %zu JSON failures + queue failure PASS\n", case_name, count);
    }
    case_name = "control confirmation before initial snapshot backlog";
    init_session(&ws, &net, ALARM_CHANGE);
    reply_status(&ws, "login", "ok", "", 1);
    send_public_status(&ws);
    send_alarm_changes(&ws);
    reply_status(&ws, "control_acquire", "ok", "", 2);
    reply_status(&ws, "heartbeat", "ok", "", 3);
    const char *const order[] = {"login", "control_acquire", "heartbeat", "status_changed", "alarms_changed"};
    expected_writes = order;
    expected_write_count = sizeof(order) / sizeof(order[0]);
    observed_write_count = 0;
    while(ws.tx_head)
        check(callback_wash(NULL, LWS_CALLBACK_SERVER_WRITEABLE, &ws, NULL, 0) == 0, "send queued reply");
    check(observed_write_count == expected_write_count && !ws.tx_bytes && !ws.tx_count && !ws.tx_tail,
          "all replies and public events delivered exactly once");
    expected_writes = NULL;
    close_session(&ws);
    case_name = "subscription and logout ordering barriers";
    init_session(&ws, &net, ALARM_CHANGE);
    ws.sub_count = 1;
    ws.sub_points[0] = 0;
    send_points(&ws);
    send_public_status(&ws);
    send_alarm_changes(&ws);
    reply_status(&ws, "subscribe", "ok", "", 1);
    reply_status(&ws, "status_changed", "ok", "", 0);
    reply_status(&ws, "control_acquire", "ok", "", 2);
    reply_status(&ws, "logout", "ok", "", 3);
    reply_status(&ws, "heartbeat", "denied", "login_required", 4);
    const char *const barriers[] = {"points", "status_changed", "alarms_changed", "subscribe",
                                   "control_acquire", "status_changed", "logout", "heartbeat"};
    expected_writes = barriers;
    expected_write_count = sizeof(barriers) / sizeof(barriers[0]);
    observed_write_count = 0;
    while(ws.tx_head)
        check(callback_wash(NULL, LWS_CALLBACK_SERVER_WRITEABLE, &ws, NULL, 0) == 0, "send through ordering barriers");
    check(observed_write_count == expected_write_count, "subscription and logout retained every preceding event");
    expected_writes = NULL;
    close_session(&ws);
    case_name = "queued reply before allocation failure";
    init_session(&ws, &net, STATUS);
    check(queue_text(&ws, "{\"type\":\"earlier\"}", 0, 0) == 0, "seed earlier reply");
    fail_json_at = 1;
    send_status(&ws, sequence);
    verify_failure(&ws, 1);
    case_name = "public transitions behind pending replies";
    init_session(&ws, &net, ALARM_CHANGE);
    memset(ws.alarm_states, WASH_ALARM_UNKNOWN, wash_catalog_alarm_count);
    ws.logged_in = 1;
    ws.expires_ms = net_now_ms() + 10000U;
    send_public_status(&ws);
    clear_tx(&ws);
    check(queue_text(&ws, "{\"type\":\"earlier\"}", 0, 0) == 0, "pending reply queued");
    snapshot_unavailable = 1;
    poll_sessions(&net);
    snapshot_unavailable = 0;
    poll_sessions(&net);
    check(ws.tx_count == 3, "both public transitions retained behind the earlier reply");
    cJSON *lost = cJSON_Parse((const char *)ws.tx_head->next->data + LWS_PRE);
    cJSON *restored = cJSON_Parse((const char *)ws.tx_tail->data + LWS_PRE);
    string_field(lost, "type", "status_changed");
    check(cJSON_IsFalse(field(lost, "data_valid")) && cJSON_IsTrue(field(restored, "data_valid")),
          "queued loss and recovery preserve their order");
    cJSON_Delete(lost); cJSON_Delete(restored);
    close_session(&ws);
    case_name = "remote idle session";
    init_session(&ws, &net, STATUS);
    ws.logged_in = 1;
    ws.level = 1;
    ws.expires_ms = net_now_ms() + 10000U;
    uint32_t before = ws.expires_ms;
    const char *status_request = "{\"type\":\"status\",\"request_seq\":1}";
    handle_message(&ws, status_request, strlen(status_request));
    check(ws.expires_ms == before, "background status does not renew login");
    const char *heartbeat_request = "{\"type\":\"heartbeat\",\"request_seq\":2}";
    handle_message(&ws, heartbeat_request, strlen(heartbeat_request));
    check(ws.expires_ms == before, "control heartbeat does not renew login");
    const char *snapshot_request = "{\"type\":\"snapshot\",\"request_seq\":3,\"points\":[],\"wait_ms\":0}";
    handle_message(&ws, snapshot_request, strlen(snapshot_request));
    check(ws.expires_ms == before, "background snapshot does not renew login");
    uint32_t sent_at = net_now_ms();
    const char *activity_request = "{\"type\":\"activity\",\"request_seq\":4}";
    handle_message(&ws, activity_request, strlen(activity_request));
    check((int32_t)(ws.expires_ms - sent_at) >= (int32_t)WASH_REMOTE_IDLE_MS,
          "explicit activity renews the full idle interval");
    uint32_t deadline = ws.expires_ms;
    ws.snapshot_seq = 5;
    ws.snapshot_deadline = deadline + 10000U;
    check(session_current(&ws, deadline - 1U), "session remains valid before deadline");
    check(!session_current(&ws, deadline), "session expires exactly at deadline");
    poll_snapshot(&ws);
    cJSON *expired_snapshot = cJSON_Parse((const char *)ws.tx_tail->data + LWS_PRE);
    string_field(expired_snapshot, "type", "snapshot");
    string_field(expired_snapshot, "reason", "session_expired");
    check(ws.snapshot_seq == 0 && cJSON_GetObjectItemCaseSensitive(expired_snapshot, "data") == NULL,
          "expired pending snapshot returns no private data");
    cJSON_Delete(expired_snapshot);
    const char *late_activity = "{\"type\":\"activity\",\"request_seq\":6}";
    handle_message(&ws, late_activity, strlen(late_activity));
    cJSON *denied = cJSON_Parse((const char *)ws.tx_tail->data + LWS_PRE);
    string_field(denied, "reason", "session_expired");
    cJSON_Delete(denied);
    close_session(&ws);
    printf("network replies: idle activity, background polling and expiry PASS\n");

    case_name = "device network disconnect";
    char carrier_path[] = "/tmp/wash-carrier-test-XXXXXX";
    int carrier_fd = mkstemp(carrier_path);
    FILE *carrier = carrier_fd >= 0 ? fdopen(carrier_fd, "w+") : NULL;
    check(carrier != NULL, "create isolated carrier state");
    check(configure_remote_network(&net, "wlan0") == 0 &&
          strcmp(net.network_carrier_path, "/sys/class/net/wlan0/carrier") == 0,
          "configure the selected interface");
    check(configure_remote_network(&net, "../bad") != 0 &&
          configure_remote_network(&net, "interface-name-too-long") != 0,
          "reject invalid interface names");
    snprintf(net.network_carrier_path, sizeof(net.network_carrier_path), "%s", carrier_path);
    check(fputs("1\n", carrier) >= 0 && fflush(carrier) == 0, "set carrier online");
    init_session(&ws, &net, STATUS);
    ws.logged_in = 1;
    ws.level = 1;
    ws.expires_ms = net_now_ms() + 10000U;
    check(queue_text(&ws, "{\"type\":\"pending\"}", 0, 0) == 0, "queue a private reply");
    ws.pending_login = 1;  /* Reauthentication on the admitted connection. */
    net.clients = 1;
    net.auth.generation = 5;
    poll_remote_network(&net, 1000, 1);
    check(net.network_online && ws.logged_in && ws.pending_login,
          "online carrier preserves current and pending logins");
    rewind(carrier);
    check(fputs("0\n", carrier) >= 0 && fflush(carrier) == 0, "set carrier offline");
    poll_remote_network(&net, 1001, 1);
    check(!net.network_online && !ws.logged_in && ws.tx_failed && !ws.pending_login,
          "offline carrier revokes the admitted session and pending login");
    check(net.auth.generation == 6 && !ws.tx_head && !ws.control_epoch &&
          wash_ops_control_state(net.ops) == WASH_CONTROL_AVAILABLE,
          "disconnect cancels pending authentication, clears replies and releases control");
    poll_remote_network(&net, 1002, 1);
    check(net.auth.generation == 6, "an already closed session is not cancelled twice");
    rewind(carrier);
    check(fputs("1\n", carrier) >= 0 && fflush(carrier) == 0, "restore carrier");
    poll_remote_network(&net, 1003, 1);
    check(net.network_online && !ws.logged_in && ws.tx_failed,
          "restored carrier does not restore old sessions");
    close_session(&ws);
    check(fclose(carrier) == 0 && unlink(carrier_path) == 0, "remove isolated carrier state");
    poll_remote_network(&net, 1004, 1);
    check(!net.network_online, "unreadable carrier fails closed");
    net.network_carrier_path[0] = '\0';
    printf("network replies: carrier loss revokes sessions and control PASS\n");
    cJSON_InitHooks(NULL);
    wash_ops_destroy(net.ops);
    printf("network replies: %zu individual JSON failures; cleanup, cache and recovery PASS\n", total_failures);
    return 0;
}
