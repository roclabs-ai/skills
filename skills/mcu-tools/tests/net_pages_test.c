/* New page replies: complete-or-fail construction, rollback and local reads. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libwebsockets.h>
#include "cJSON.h"

static int writable(struct lws *wsi) { (void)wsi; return 0; }
static void *queue_alloc(size_t size);
#define lws_callback_on_writable writable
#define malloc queue_alloc
#include "net/wash_net.c"
#undef malloc
#undef lws_callback_on_writable

static size_t allocation_count, allocation_fail, json_live;
static int queue_fail, subscription_fail;
static void *json_alloc(size_t size)
{
    if(++allocation_count == allocation_fail) return NULL;
    void *value = malloc(size);
    if(value) ++json_live;
    return value;
}
static void json_free(void *value)
{
    if(value) { assert(json_live > 0); --json_live; free(value); }
}
static void *queue_alloc(size_t size)
{
    if(queue_fail) { queue_fail = 0; return NULL; }
    return malloc(size);
}
static int snapshot(void *ctx, mb_snapshot_t *out)
{
    (void)ctx;
    memset(out, 0, sizeof(*out));
    for(size_t i = 0; i < MB_POINT_COUNT; ++i) {
        out->quality[i] = MB_QUALITY_GOOD;
        out->point_updated_ms[i] = 1234;
    }
    return MB_OK;
}
static int subscribe(void *ctx, const int16_t *points, size_t count, uint32_t mask)
{
    (void)ctx; (void)points; (void)count; (void)mask;
    return subscription_fail ? MB_ERR_BUSY : MB_OK;
}
static void prepare(wash_ws_t *ws, wash_net_t *net, const wash_catalog_screen_t *target)
{
    assert(!json_live);
    memset(ws, 0, sizeof(*ws));
    ws->net = net; ws->connection_id = 7; ws->logged_in = 1; ws->level = 4;
    ws->expires_ms = net_now_ms() + 10000;
    ws->page = wash_page_find(WASH_PAGE_FACTORY);
    ws->page_revision = 10;
    ws->page_target = target;
    ws->page_target_level = 4;
    ws->page_target_parent = wash_page_find(WASH_CATALOG_PARAMETER_SETTINGS_UUID);
    allocation_count = allocation_fail = 0;
    queue_fail = subscription_fail = 0;
}
static void close_page(wash_ws_t *ws)
{
    clear_tx(ws);
    wash_ops_clear_remote_subscription(ws->net->ops, ws->connection_id);
    assert(!json_live);
}
static const char *string(const cJSON *object, const char *key)
{
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(object, key);
    assert(cJSON_IsString(item));
    return item->valuestring;
}
static cJSON *reply(const wash_ws_t *ws)
{
    assert(ws->tx_count == 1 && ws->tx_head);
    cJSON *result = cJSON_Parse((const char *)ws->tx_head->data + LWS_PRE);
    assert(result);
    return result;
}
static void unchanged(const wash_ws_t *ws)
{
    assert(ws->page == wash_page_find(WASH_PAGE_FACTORY));
    assert(ws->page_revision == 10 && !ws->sub_count);
    if(ws->tx_failed) assert(!ws->tx_count);
    else {
        cJSON *root = reply(ws);
        assert(strcmp(string(root, "status"), "ok"));
        cJSON_Delete(root);
    }
}

int main(void)
{
    wash_net_t net = {0};
    wash_ws_t ws;
    wash_ops_device_t device = {.snapshot=snapshot, .set_subscription=subscribe};
    cJSON_Hooks hooks = {.malloc_fn=json_alloc, .free_fn=json_free};
    assert(wash_ops_create_with(&net.ops, &device, NULL) == 0);
    cJSON_InitHooks(&hooks);
    size_t count = 0, maximum = 0;
    int16_t local = MB_HR_257;
    assert(wash_ops_set_local_subscription(net.ops, &local, 1, 0) == MB_OK);
    for(size_t i = 0; i < wash_catalog_screen_count; ++i) {
        const wash_catalog_screen_t *page = &wash_catalog_screens[i];
        if(!wash_page_find(page->uuid)) continue;
        assert(page->read_count <= WASH_OPS_SUB_POINTS);
        /* None of these pages has hidden enter/quit business actions. */
        for(size_t j = 0; j < wash_catalog_operation_count; ++j) {
            const wash_catalog_operation_t *op = &wash_catalog_operations[j];
            if(strcmp(op->screen_uuid, page->uuid)) continue;
            assert(strcmp(op->interaction, "screen_enter") && strcmp(op->interaction, "screen_quit"));
        }
        prepare(&ws, &net, page);
        commit_page(&ws, 11);
        assert(!ws.tx_failed && ws.page == page);
        cJSON *root = reply(&ws);
        assert(!strcmp(string(root, "status"), "ok"));
        assert(!strcmp(string(cJSON_GetObjectItemCaseSensitive(root, "page"), "id"), page->uuid));
        assert(cJSON_GetArraySize(cJSON_GetObjectItemCaseSensitive(cJSON_GetObjectItemCaseSensitive(root, "points"), "points")) == page->read_count);
        assert(cJSON_GetArraySize(cJSON_GetObjectItemCaseSensitive(root, "alarms")) == (int)wash_catalog_alarm_count);
        assert(cJSON_IsArray(cJSON_GetObjectItemCaseSensitive(root, "operations")));
        assert(cJSON_IsArray(cJSON_GetObjectItemCaseSensitive(root, "links")));
        if(ws.tx_bytes > maximum) maximum = ws.tx_bytes;
        assert(ws.tx_bytes < WASH_NET_TX_MAX_BYTES);
        cJSON_Delete(root);
        int16_t combined[128];
        size_t combined_count = wash_ops_copy_subscription(net.ops, combined, 128), local_found = 0;
        for(size_t j = 0; j < combined_count; ++j) if(combined[j] == local) local_found = 1;
        assert(local_found);
        for(size_t j = 0; j < ws.sub_count; ++j) {
            size_t found = 0;
            for(size_t k = 0; k < combined_count; ++k) if(combined[k] == ws.sub_points[j]) found = 1;
            assert(found);
        }
        close_page(&ws);
        ++count;
    }
    assert(count == 24);
    const wash_catalog_screen_t *target = wash_page_find(WASH_PAGE_HOME);
    prepare(&ws, &net, target);
    commit_page(&ws, 11);
    size_t calls = allocation_count;
    close_page(&ws);
    for(size_t i = 1; i <= calls; ++i) {
        prepare(&ws, &net, target);
        allocation_fail = i;
        commit_page(&ws, 11);
        allocation_fail = 0;
        unchanged(&ws);
        close_page(&ws);
    }
    prepare(&ws, &net, target);
    subscription_fail = 1;
    commit_page(&ws, 11);
    unchanged(&ws);
    subscription_fail = 0;
    close_page(&ws);
    prepare(&ws, &net, target);
    queue_fail = 1;
    commit_page(&ws, 11);
    /* Selection was committed, but delivery failed: fail the connection;
     * never claim the old page survived the failed network delivery. */
    assert(ws.tx_failed && !ws.tx_count && ws.page == target && ws.page_revision == 11);
    close_page(&ws);
    cJSON_InitHooks(NULL);
    wash_ops_destroy(net.ops);
    printf("remote pages: %zu complete pages, max %zu bytes; %zu allocation failures, subscription rollback, send failure and local read union PASS\n", count, maximum, calls);
    return 0;
}
