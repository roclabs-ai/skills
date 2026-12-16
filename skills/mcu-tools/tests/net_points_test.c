/* Exercise the actual subscription reader without opening a listening socket. */
#include "net/wash_net.c"
#include <assert.h>

typedef struct { int copies, fail; } changing_device_t;
static int changing_snapshot(void *ctx, mb_snapshot_t *out)
{
    changing_device_t *device = ctx;
    int generation = ++device->copies;
    if(device->fail) return MB_ERR_NO_CONN;
    memset(out, 0, sizeof(*out));
    for(int i = 0; i < MB_POINT_COUNT; ++i) {
        out->values[i] = (uint32_t)(i * 11 + generation);
        out->quality[i] = (uint8_t)(i % 3);
        out->point_updated_ms[i] = (uint64_t)i * 1000 + (unsigned)generation;
    }
    return MB_OK;
}

int main(void)
{
    changing_device_t device = {0};
    wash_ops_device_t port = {.ctx=&device, .snapshot=changing_snapshot};
    wash_ops_t *ops = NULL;
    assert(!wash_ops_create_with(&ops, &port, NULL));
    wash_net_t net = {.ops=ops};
    wash_ws_t ws = {.net=&net, .sub_count=48};
    wash_points_snapshot_t points;
    for(int i = 0; i < 48; ++i) ws.sub_points[i] = (int16_t)((i * 7) % MB_POINT_COUNT);
    read_points(&ws, &points);
    assert(device.copies == 1);
    for(int i = 0; i < 48; ++i) {
        int point = ws.sub_points[i];
        assert(points.value[i] == (uint32_t)(point * 11 + 1));
        assert(points.quality[i] == point % 3);
        assert(points.updated[i] == (uint64_t)point * 1000 + 1);
    }
    device.fail = 1;
    read_points(&ws, &points); assert(device.copies == 2);
    for(int i = 0; i < 48; ++i) assert(!points.value[i] && !points.quality[i] && !points.updated[i]);
    ws.net = NULL; read_points(&ws, &points); assert(device.copies == 2);
    ws.net = &net; ws.sub_count = 0; read_points(&ws, &points); assert(device.copies == 2);
    wash_ops_destroy(ops);
    puts("network subscriptions: 48 values from one coherent snapshot; unavailable/empty reads PASS");
    return 0;
}
