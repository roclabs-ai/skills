#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_test_api.h"
#include "ui/ui_operations.h"
#include "ui/ui_wifi.h"
#include "security/wash_crypto.h"
#include "app/wash_local_state_internal.h"
#include "platform/wash_cond.h"
#include "lvgl.h"
#include <stdlib.h>
#include <time.h>

static wash_app_t *test_app;
static wash_ops_t *test_ops;
static lv_timer_t *ops_timer;

/* Stands in for the main loop, which owns wash_ops_poll in the real program.
 * Tests may bind another wash_ops instance, so poll whichever one is bound. */
static void ops_timer_cb(lv_timer_t *timer)
{
    (void)timer;
    wash_ops_t *ops = ui_operations_runtime();
    if(ops != NULL) wash_ops_poll(ops, (uint32_t)wash_monotonic_ms());
}

int ui_test_driver_start(const char *serial_device, int modbus_ready)
{
    if(test_app != NULL) return -1;
    size_t count = ui_alarm_source_count();
    wash_app_alarm_source_t *sources = calloc(count, sizeof(*sources));
    if(!sources) return -1;
    int rc = ui_copy_alarm_sources(sources, count);
    if(!rc) rc = wash_app_start(&test_app, sources, count);
    free(sources);
    if(rc) return -1;
    if(wash_ops_create(&test_ops, test_app, NULL)) {
        wash_app_stop(test_app, 2000U); test_app = NULL; return -1;
    }
    ui_operations_bind_runtime(test_ops);
    ops_timer = lv_timer_create(ops_timer_cb, 10, NULL);
    if(ui_create_home(test_app, serial_device, modbus_ready) != 0) {
        (void)ui_wifi_shutdown();
        lv_timer_delete(ops_timer); ops_timer = NULL;
        ui_operations_bind_runtime(NULL);
        wash_ops_destroy(test_ops); test_ops = NULL;
        wash_app_stop(test_app, 2000U);
        test_app = NULL;
        return -1;
    }
    return 0;
}

void ui_test_driver_stop(void)
{
    if(test_app == NULL) return;
    if(ops_timer != NULL) { lv_timer_delete(ops_timer); ops_timer = NULL; }
    (void)wash_ops_flush(test_ops, 2000U);
    ui_flush_persistence();
    ui_operations_bind_runtime(NULL);
    wash_ops_destroy(test_ops); test_ops = NULL;
    wash_app_stop(test_app, 2000U);
    test_app = NULL;
}

wash_ops_t *ui_test_driver_ops(void) { return test_ops; }
wash_app_t *ui_test_driver_app(void) { return test_app; }
wash_storage_t *ui_test_driver_storage(void) { return wash_app_storage(test_app); }
int ui_test_driver_seed_settings(const wash_setting_t *data, size_t count)
{
    if(!test_app || wash_app_save_busy(test_app)) return -1;
    return wash_local_state_restore(wash_app_local_state(test_app), data, count);
}

void ui_test_driver_update_snapshot(const mb_snapshot_t *snapshot)
{
    (void)wash_app_update_alarms(test_app, snapshot, (int64_t)time(NULL));
    ui_update_from_snapshot(snapshot);
}

const wash_alarm_t *ui_test_driver_alarm_history(size_t *count)
{
    return wash_app_alarm_history(test_app, count, NULL);
}

int ui_test_driver_password_level(const char *password)
{
    wash_auth_credentials_t credentials;
    int level = 0;
    if(wash_app_credentials_snapshot(test_app, &credentials)) return 0;
    (void)wash_auth_check_password(&credentials, password, &level);
    ui_crypto_secure_zero(&credentials, sizeof(credentials));
    return level;
}
