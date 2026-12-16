#include "alarm/wash_alarm.h"
#include <assert.h>
#include <stdio.h>
#include <stdint.h>

static void immediate_and_recovery(void)
{
    wash_alarm_engine_t *e = wash_alarm_create(2, NULL, 0);
    wash_alarm_raw_t raw[] = {WASH_ALARM_RAW_TRIGGERED, WASH_ALARM_RAW_NORMAL};
    size_t n;
    assert(e && wash_alarm_state(e, 0) == WASH_ALARM_UNKNOWN);
    assert(wash_alarm_update(e, raw, 2, 100) == 1);
    assert(wash_alarm_state(e, 0) == WASH_ALARM_ACTIVE);
    const wash_alarm_t *h = wash_alarm_history(e, &n);
    assert(n == 1 && h[0].occurred_at == 100);
    assert(wash_alarm_update(e, raw, 2, 101) == 0);
    raw[0] = WASH_ALARM_RAW_NORMAL;
    assert(wash_alarm_update(e, raw, 2, 102) == 1);
    assert(!h[0].active && h[0].restored_at == 102);
    raw[0] = raw[1] = WASH_ALARM_RAW_TRIGGERED;
    assert(wash_alarm_update(e, raw, 2, 103) == 1);
    h = wash_alarm_history(e, &n);
    assert(n == 3 && h[0].id == 3 && h[1].id == 2);
    raw[0] = WASH_ALARM_RAW_UNKNOWN;
    assert(wash_alarm_update(e, raw, 2, 104) == 0);
    assert(wash_alarm_state(e, 0) == WASH_ALARM_UNKNOWN && h[1].active);
    raw[0] = WASH_ALARM_RAW_TRIGGERED;
    assert(wash_alarm_update(e, raw, 2, 99) == 0); /* clock adjustment */
    assert(wash_alarm_state(e, 0) == WASH_ALARM_ACTIVE);
    raw[0] = WASH_ALARM_RAW_UNKNOWN;
    assert(wash_alarm_update(e, raw, 2, 0) == 0);
    raw[0] = WASH_ALARM_RAW_NORMAL;
    assert(wash_alarm_update(e, raw, 2, 0) == 1);
    assert(!h[1].active && h[1].restored_at == 0);
    wash_alarm_destroy(e);
}

static void startup_history(void)
{
    wash_alarm_t saved[] = {{42, 0, 1, 123, 0}, {41, 1, 1, 122, 0}};
    wash_alarm_raw_t raw[] = {WASH_ALARM_RAW_UNKNOWN, WASH_ALARM_RAW_UNKNOWN};
    wash_alarm_engine_t *e = wash_alarm_create(2, saved, 2);
    assert(e && wash_alarm_update(e, raw, 2, 200) == 0);
    assert(wash_alarm_state(e, 0) == WASH_ALARM_UNKNOWN);
    raw[0] = WASH_ALARM_RAW_TRIGGERED; raw[1] = WASH_ALARM_RAW_NORMAL;
    assert(wash_alarm_update(e, raw, 2, 201) == 1);
    assert(wash_alarm_state(e, 0) == WASH_ALARM_ACTIVE);
    size_t n;
    const wash_alarm_t *h = wash_alarm_history(e, &n);
    assert(n == 2 && h[0].id == 42 && h[0].occurred_at == 123);
    assert(!h[1].active && h[1].restored_at == 201);
    raw[1] = WASH_ALARM_RAW_TRIGGERED;
    assert(wash_alarm_update(e, raw, 2, 202) == 1);
    h = wash_alarm_history(e, &n);
    assert(n == 3 && h[0].id == 43);
    wash_alarm_destroy(e);
}

static void capacity_and_validation(void)
{
    wash_alarm_raw_t raw[] = {WASH_ALARM_RAW_TRIGGERED, WASH_ALARM_RAW_TRIGGERED};
    wash_alarm_engine_t *e = wash_alarm_create(2, NULL, 0);
    assert(e);
    raw[1] = (wash_alarm_raw_t)2;
    assert(wash_alarm_update(e, raw, 2, 0) == -1);
    assert(wash_alarm_state(e, 0) == WASH_ALARM_UNKNOWN);
    raw[1] = WASH_ALARM_RAW_TRIGGERED;
    for(unsigned i = 0; i < 501; ++i) {
        raw[0] = raw[1] = WASH_ALARM_RAW_TRIGGERED;
        assert(wash_alarm_update(e, raw, 2, i) == 1);
        raw[0] = raw[1] = WASH_ALARM_RAW_NORMAL;
        assert(wash_alarm_update(e, raw, 2, i + 1) == 1);
    }
    size_t n;
    const wash_alarm_t *h = wash_alarm_history(e, &n);
    assert(n == 1000 && h[0].id == 1002 && h[999].id == 3);
    for(size_t i = 0; i < n; ++i) assert(!h[i].active);
    wash_alarm_destroy(e);
}

int main(void)
{
    immediate_and_recovery();
    startup_history();
    capacity_and_validation();
    puts("Alarm tests passed");
    return 0;
}
