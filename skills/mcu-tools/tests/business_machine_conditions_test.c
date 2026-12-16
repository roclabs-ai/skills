#include "business/wash_ops.h"
#include "business/wash_catalog.h"
#include "app/wash_local_state_internal.h"

#include <stdio.h>
#include <string.h>

#define MAIN_UUID "c5c9a9e2-f453-4568-b611-242d6f281ba4"
#define MAINTENANCE_UUID "f5bf1894-608d-4bc1-94a6-b539925f3a82"

typedef struct {
    wash_local_state_t local;
    int writes;
    int last_point;
    int32_t last_value;
    uint64_t next_request;
} fixture_t;

typedef struct {
    const char *id;
    int point;
    unsigned allowed_mask;
} guarded_operation_t;

static const guarded_operation_t guarded[] = {
    {MAIN_UUID "|a8ddd871-2221-4ede-b839-4eab251ae0df|click", MB_COIL_14, 0x3U},
    {MAIN_UUID "|1ccaf485-03b9-43cb-aed7-f80138cd17d4|click", MB_COIL_17, 0x1U},
    {MAIN_UUID "|0698d78b-9a3d-40be-82a2-fa71c414449c|click", MB_COIL_13, 0x3U},
    {"d2518794-d1a8-417e-93d8-196bba4995bf|d52b3e0b-ea54-42e0-810c-cd207ed123ba|click", MB_COIL_34, 0x1U},
    {"ec7a995e-7d3b-43bf-94a0-94216d91eb6c|d1ffe53a-8555-4ae7-a047-30591251153c|click", MB_COIL_82, 0x1U},
};

static const guarded_operation_t navigation[] = {
    {MAINTENANCE_UUID "|b23da698-53ed-4afa-bce5-f3019a539940|click", WASH_POINT_NONE, 0xcU},
    {MAINTENANCE_UUID "|363d3da7-f7a5-4fd8-b195-38b008dc6801|click", WASH_POINT_NONE, 0x4U},
    {MAINTENANCE_UUID "|d8dc8780-be67-468e-9d98-7251da5e7e98|click", WASH_POINT_NONE, 0x1U},
    {MAINTENANCE_UUID "|78950bd2-498f-468a-a528-6bd786d2ef0a|click", WASH_POINT_NONE, 0x3U},
    {MAINTENANCE_UUID "|1123b573-9a0c-47c3-90c0-38ebf573a861|click", WASH_POINT_NONE, 0x2U},
    {"7829bd7e-090e-44b6-acc4-034e9ec67f88|c0ebdecf-297b-4191-8aeb-b007a4bd43e3|click", MB_COIL_10, 0xdU},
};

static int failures;

static void expect(int truth, const char *what, unsigned category, int remote)
{
    if(truth) return;
    fprintf(stderr, "FAIL %s RW100=%u caller=%s\n", what, category,
            remote ? "remote" : "local");
    ++failures;
}

static wash_local_state_t *fixture_local(void *ctx)
{
    return &((fixture_t *)ctx)->local;
}

static int fixture_write(void *ctx, int point, int32_t value, int high_priority,
                         mb_request_origin_t origin, uint64_t *request_id)
{
    fixture_t *fixture = ctx;
    (void)high_priority;
    (void)origin;
    fixture->writes++;
    fixture->last_point = point;
    fixture->last_value = value;
    if(request_id != NULL) *request_id = ++fixture->next_request;
    return MB_OK;
}

static void check_category(unsigned category, int remote)
{
    fixture_t fixture;
    wash_ops_device_t device;
    wash_ops_store_t store;
    wash_ops_t *ops = NULL;
    wash_caller_t caller;
    wash_setting_t machine = {100U, category};
    const char *reason = NULL;
    uint64_t epoch = 0;
    size_t i;

    memset(&fixture, 0, sizeof(fixture));
    memset(&device, 0, sizeof(device));
    memset(&store, 0, sizeof(store));
    memset(&caller, 0, sizeof(caller));
    device.ctx = &fixture;
    device.write = fixture_write;
    store.ctx = &fixture;
    store.local = fixture_local;
    expect(wash_local_state_restore(&fixture.local, &machine, 1) == 0,
           "restore machine category", category, remote);
    if(wash_ops_create_with(&ops, &device, &store) != 0) {
        expect(0, "create business runtime", category, remote);
        return;
    }
    caller.level = 4;
    if(remote) {
        caller.remote = 1;
        caller.connection_id = 7;
        caller.request_seq = 1;
        caller.boot_id = wash_ops_boot_id(ops);
        expect(wash_ops_control_acquire(ops, &caller, &epoch, &reason) == WASH_OPS_OK,
               "acquire remote control", category, remote);
        caller.control_epoch = epoch;
    }
    for(i = 0; i < sizeof(guarded) / sizeof(guarded[0]); ++i) {
        const wash_catalog_operation_t *operation = wash_catalog_find(guarded[i].id);
        wash_ops_receipt_t receipt;
        int before = fixture.writes;
        int allowed = category > 0 && (guarded[i].allowed_mask & (1U << (category - 1U)));
        int result;
        expect(operation != NULL && operation->condition_count > 0,
               "guard exists in catalog", category, remote);
        if(operation == NULL) continue;
        result = wash_ops_submit(ops, &caller, operation->id, 0, 0, &receipt);
        if(allowed) {
            expect(result == WASH_OPS_OK, "supported machine accepts", category, remote);
            expect(fixture.writes == before + 1 && fixture.last_point == guarded[i].point &&
                   fixture.last_value == 1, "supported machine writes expected coil", category, remote);
        }
        else {
            expect(result == WASH_OPS_CONDITION &&
                   strcmp(receipt.reason, "condition_not_met") == 0,
                   "unsupported machine rejects", category, remote);
            expect(fixture.writes == before,
                   "unsupported machine writes nothing", category, remote);
        }
        caller.request_seq++;
    }
    for(i = 0; i < sizeof(navigation) / sizeof(navigation[0]); ++i) {
        int before = fixture.writes;
        int allowed = category > 0 && (navigation[i].allowed_mask & (1U << (category - 1U)));
        reason = NULL;
        int result = wash_ops_navigation_allowed(ops, navigation[i].id, 4, &reason);
        expect((result != 0) == (allowed != 0), "machine-specific page permission", category, remote);
        if(!allowed)
            expect(reason != NULL && strcmp(reason, "condition_not_met") == 0,
                   "unsupported page rejection reason", category, remote);
        expect(fixture.writes == before, "navigation query writes nothing", category, remote);
    }
    wash_ops_destroy(ops);
}

int main(void)
{
    unsigned category;
    int remote;
    for(category = 0; category <= 5; ++category)
        for(remote = 0; remote <= 1; ++remote)
            check_category(category, remote);
    if(failures) return 1;
    puts("ok: machine guards cover navigation and local/remote home, wheel-option and water operations");
    return 0;
}
