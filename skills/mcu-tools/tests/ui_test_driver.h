#ifndef MCU_UI_TEST_DRIVER_H
#define MCU_UI_TEST_DRIVER_H

#include "app/wash_app.h"
#include "business/wash_ops.h"

enum {
    UI_TEST_LANGUAGE_EN = 0,
    UI_TEST_LANGUAGE_ZH,
    UI_TEST_LANGUAGE_ES
};

/* The fixture configures isolated environment paths and initializes LVGL first.
 * This driver owns the application services; tests retain any mock Modbus worker. */
int ui_test_driver_start(const char *serial_device, int modbus_ready);
void ui_test_driver_stop(void);
wash_app_t *ui_test_driver_app(void);
wash_ops_t *ui_test_driver_ops(void);
wash_storage_t *ui_test_driver_storage(void);
/* Isolated fixture seeding only; production publishes RW through app saves. */
int ui_test_driver_seed_settings(const wash_setting_t *, size_t count);
void ui_test_driver_update_snapshot(const mb_snapshot_t *snapshot);
const wash_alarm_t *ui_test_driver_alarm_history(size_t *count);
int ui_test_driver_password_level(const char *password);

#endif
