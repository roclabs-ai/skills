/* Exercise real LVGL input/actions with independent mock command/state data. */
#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_test_api.h"
#include "ui/ui_operations.h"
#include "ui/ui_feedback.h"
#include "ui/ui_navigation.h"
#include "ui/ui_render_internal.h"
#include "business/wash_catalog.h"
#include "ui/ui_local_state.h"
#include "ui/ui_input_view.h"
#include "ui/fstudio_assets.h"
#include "storage/wash_operation_log.h"
#include "business/wash_ops.h"
#include "protocol/modbus_mock.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
#ifndef ARRAY_SIZE
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#endif

#include <assert.h>

extern char **environ;
static char operation_log_path[256];
static lv_indev_t *test_pointer;
static lv_point_t pointer_position;
static lv_indev_state_t pointer_state = LV_INDEV_STATE_RELEASED;
static void pump(unsigned milliseconds);

static void pointer_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = pointer_position;
    data->state = pointer_state;
}

static void pointer_press(lv_obj_t *object)
{
    lv_area_t area;
    assert(pointer_state == LV_INDEV_STATE_RELEASED);
    /* LVGL intentionally ignores physical input until screen animation ends. */
    pump(ui_test_screen_load_time_ms() + 20U);
    assert(object != NULL && lv_obj_is_visible(object));
    lv_obj_update_layout(object);
    lv_obj_get_coords(object, &area);
    pointer_position.x = (area.x1 + area.x2) / 2;
    pointer_position.y = (area.y1 + area.y2) / 2;
    pointer_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(test_pointer);
}

static void pointer_release(void)
{
    pointer_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(test_pointer);
}

static void wait_log(void)
{
    wash_operation_log_status_t status = {0};
    for(unsigned i = 0; i < 400; ++i) {
        wash_operation_log_status(&status);
        if(status.accepted == status.written && status.queued == 0) break;
        struct timespec delay = {0, 5000000L};
        nanosleep(&delay, NULL);
    }
    assert(status.accepted == status.written && status.queued == 0 && !status.error && !status.dropped);
}

static unsigned logged_event(uint64_t operation_id, uint64_t request_id,
                              const char *result, const char *target, const char *phase)
{
    char line[4096], op[80], request[80], outcome[80], destination[128], stage[80];
    unsigned count = 0;
    wait_log();
    snprintf(op, sizeof(op), "\"operation_id\":%llu,", (unsigned long long)operation_id);
    snprintf(request, sizeof(request), "\"request_id\":%llu,", (unsigned long long)request_id);
    snprintf(outcome, sizeof(outcome), "\"result\":\"%s\"", result);
    snprintf(destination, sizeof(destination), "\"target\":\"%s\"", target);
    snprintf(stage, sizeof(stage), "\"phase\":\"%s\"", phase);
    FILE *file = fopen(operation_log_path, "r");
    assert(file != NULL);
    while(fgets(line, sizeof(line), file)) {
        if(strstr(line, op) && strstr(line, request) && strstr(line, outcome) &&
           strstr(line, destination) && strstr(line, stage)) {
            /* A step in a multi-command interaction must not claim overall success. */
            assert(strstr(line, "\"has_operation_result\":0") != NULL);
            ++count;
        }
    }
    fclose(file);
    return count;
}

static uint32_t test_ticks(void)
{
    struct timespec now;
    assert(clock_gettime(CLOCK_MONOTONIC, &now) == 0);
    return (uint32_t)((uint64_t)now.tv_sec * 1000U + now.tv_nsec / 1000000U);
}

/* The UI tracks business refs; tests that watch the wire need the request id. */
static uint64_t pending_request_id(void)
{
    wash_ops_receipt_t receipt;
    const wash_ops_tracker_t tracker = ui_test_operations_state().pending_requests;
    if(tracker.count == 0) return 0;
    (void)wash_ops_query_ref(ui_operations_runtime(), tracker.refs[0], 4, &receipt);
    return receipt.request_count > 0 ? receipt.request_ids[0] : 0;
}

static void pump(unsigned milliseconds)
{
    uint32_t start = test_ticks();
    do {
        mb_snapshot_t snapshot;
        if(ui_test_operations_state().worker != NULL) {
            assert(mb_worker_get_snapshot(ui_test_operations_state().worker, &snapshot) == MB_OK);
            ui_test_driver_update_snapshot(&snapshot);
        }
        lv_timer_handler();
        struct timespec delay = {0, 5000000L};
        nanosleep(&delay, NULL);
    } while(test_ticks() - start < milliseconds);
}

static int point_has_value(int id, int64_t expected)
{
    mb_snapshot_t snapshot;
    const mb_point_desc_t *point = mb_point_by_id(id);
    int64_t value = 0;
    mb_quality_t quality = MB_QUALITY_BAD;
    assert(point != NULL);
    assert(mb_worker_get_snapshot(ui_test_operations_state().worker, &snapshot) == MB_OK);
    return mb_snapshot_get_value(&snapshot, point->station, point->area,
                                  point->main_addr, &value, &quality) == MB_OK &&
           quality == MB_QUALITY_GOOD && value == expected;
}

static void wait_point(int id, int64_t expected)
{
    for(unsigned i = 0; i < 400 && !point_has_value(id, expected); ++i) pump(5);
    assert(point_has_value(id, expected));
    pump(5);
}

static lv_obj_t *visible_label(lv_obj_t *root, const char *text)
{
    if(lv_obj_check_type(root, &lv_label_class) && lv_obj_is_visible(root) &&
       strcmp(lv_label_get_text(root), text) == 0) return root;
    for(uint32_t i = 0; i < lv_obj_get_child_count(root); ++i) {
        lv_obj_t *found = visible_label(lv_obj_get_child(root, i), text);
        if(found != NULL) return found;
    }
    if(root == lv_screen_active()) return visible_label(lv_layer_top(), text);
    return NULL;
}

static lv_obj_t *visible_control(lv_obj_t *root,
                                 const ui_generated_widget_t *widget)
{
    if(!lv_obj_is_visible(root)) return NULL;
    for(uint32_t i = 0; i < lv_obj_get_event_count(root); ++i)
        if(lv_event_dsc_get_user_data(lv_obj_get_event_dsc(root, i)) == widget)
            return root;
    for(uint32_t i = 0; i < lv_obj_get_child_count(root); ++i) {
        lv_obj_t *found = visible_control(lv_obj_get_child(root, i), widget);
        if(found != NULL) return found;
    }
    return NULL;
}

static lv_obj_t *visible_binding(int point_id, int kind)
{
    for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
        ui_test_snapshot_binding_t binding;
        assert(ui_test_snapshot_at(i, &binding) == 0);
        if(binding.point_id == point_id && (int)binding.kind == kind &&
           lv_obj_is_valid(binding.object) && lv_obj_is_visible(binding.object))
            return binding.object;
    }
    assert(!"expected a visible snapshot binding");
    return NULL;
}

static const ui_generated_widget_t *widget_for_write(
    const ui_generated_screen_t *model, int point_id)
{
    for(size_t i = 0; i < model->widget_count; ++i)
        if(model->widgets[i].write_point_id == point_id) return &model->widgets[i];
    assert(!"expected generated write widget");
    return NULL;
}

static const ui_generated_screen_t *numeric_model(void)
{
    for(size_t i = 0; i < ui_generated_screen_count; ++i) {
        const ui_generated_screen_t *model = &ui_generated_screens[i];
        for(size_t j = 0; j < model->widget_count; ++j)
            if(model->widgets[j].write_point_id == MB_HR_57 &&
               model->widgets[j].input_kind == UI_INPUT_NUMERIC) return model;
    }
    assert(!"expected real signed numeric input");
    return NULL;
}

static void screenshot_root(lv_obj_t *root, const char *language, const char *phase)
{
    char path[256];
    lv_refr_now(NULL);
    lv_draw_buf_t *image = lv_snapshot_take(root, LV_COLOR_FORMAT_RGB888);
    assert(image && image->header.w == 1024 && image->header.h == 600);
    snprintf(path, sizeof(path), "build/ui-write-results/%s-%s.ppm", language, phase);
    FILE *file = fopen(path, "wb");
    assert(file != NULL);
    assert(fprintf(file, "P6\n1024 600\n255\n") > 0);
    for(unsigned y = 0; y < 600; ++y) {
        for(unsigned x = 0; x < 1024; ++x) {
            const uint8_t *pixel = image->data + y * image->header.stride + x * 3;
            const unsigned char rgb[] = {pixel[2], pixel[1], pixel[0]};
            assert(fwrite(rgb, 1, sizeof(rgb), file) == sizeof(rgb));
        }
    }
    assert(fclose(file) == 0);
    lv_draw_buf_destroy(image);
}

static void screenshot(const char *language, const char *phase)
{
    pump(120); /* Finish the normal LVGL enabled/disabled style transition. */
    screenshot_root(lv_screen_active(), language, phase);
}

static uint64_t arm_write(mb_client_t *client, int point_id)
{
    const mb_point_desc_t *point = mb_point_by_id(point_id);
    uint64_t cursor = 0, barrier = 0;
    assert(point != NULL);
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    assert(mb_client_mock_block_next(client, cursor, point->write_fc,
                                    point->pdu_offset, 1, &barrier) == MB_OK);
    assert(barrier != 0);
    return barrier;
}

static unsigned traced_writes(mb_client_t *client, uint64_t cursor, int point_id)
{
    mb_mock_transaction_t transactions[1024];
    size_t count = 0;
    unsigned writes = 0;
    const mb_point_desc_t *point = mb_point_by_id(point_id);
    assert(point != NULL);
    assert(mb_client_mock_trace_copy_after(client, cursor, transactions,
             sizeof(transactions) / sizeof(transactions[0]), &count) == MB_OK);
    assert(count < sizeof(transactions) / sizeof(transactions[0]));
    for(size_t i = 0; i < count; ++i)
        if(transactions[i].fc == point->write_fc &&
           transactions[i].pdu_addr == point->pdu_offset) ++writes;
    return writes;
}

static mb_request_result_t wait_request(uint64_t id)
{
    mb_request_result_t result = {0};
    for(unsigned i = 0; i < 400; ++i) {
        assert(mb_worker_query_request(ui_test_operations_state().worker, id, NULL, &result) == MB_OK);
        if(result.state == MB_REQUEST_COMPLETED) return result;
        pump(5);
    }
    assert(!"request did not complete");
    return result;
}

static void assert_momentary_log(const mb_request_result_t *on,
                                  const mb_request_result_t *off)
{
    char line[4096], operation[80], press[80], release[80], parent[80];
    unsigned press_count = 0, release_count = 0;
    wait_log();
    snprintf(operation, sizeof(operation), "\"operation_id\":%llu,",
             (unsigned long long)on->origin.operation_id);
    snprintf(press, sizeof(press), "\"request_id\":%llu,",
             (unsigned long long)on->audit.request_id);
    snprintf(release, sizeof(release), "\"request_id\":%llu,",
             (unsigned long long)off->audit.request_id);
    snprintf(parent, sizeof(parent), "\"parent_request_id\":%llu,",
             (unsigned long long)on->audit.request_id);
    FILE *file = fopen(operation_log_path, "r");
    assert(file != NULL);
    while(fgets(line, sizeof(line), file)) {
        if(!strstr(line, operation) || !strstr(line, "\"category\":\"modbus\"")) continue;
        assert(strstr(line, "\"target\":\"0X65\"") != NULL);
        assert(strstr(line, "\"result\":\"write_ack\"") != NULL);
        if(strstr(line, press)) {
            assert(strstr(line, "\"phase\":\"press\"") != NULL);
            assert(strstr(line, "\"value\":1,") != NULL);
            assert(strstr(line, "\"has_operation_result\":0") != NULL);
            ++press_count;
        }
        else {
            assert(strstr(line, release) && strstr(line, parent));
            assert(strstr(line, "\"phase\":\"release\"") != NULL);
            assert(strstr(line, "\"value\":0,") != NULL);
            assert(strstr(line, "\"has_operation_result\":1") != NULL);
            assert(strstr(line, "\"operation_error\":0") != NULL);
            ++release_count;
        }
    }
    fclose(file);
    assert(press_count == 1 && release_count == 1);
}

static uint64_t assert_pending(mb_client_t *client, uint64_t barrier,
                               int previous_outcome, const char *success_text);

static void momentary_pointer_case(mb_client_t *client, unsigned transition)
{
    const ui_generated_screen_t *model = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *widget = widget_for_write(model, MB_COIL_65);
    assert(generated_widget_reset_action(widget) != NULL);
    assert(ui_show_screen(model->uuid) == 0);
    pump(30);
    uint64_t cursor = 0;
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    uint64_t barrier = arm_write(client, MB_COIL_65);
    pointer_press(bound_object_for_widget(widget));
    assert(ui_test_operations_state().active_reset_widget == widget && ui_test_operations_state().pending_requests.held);
    uint64_t on_id = assert_pending(client, barrier, ui_test_operations_state().last_request_outcome,
                                    "Operación correcta");
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    mb_request_result_t on = wait_request(on_id);
    assert(on.audit.result == MB_OK && on.audit.new_value == 1);
    pump(20);
    /* A successful ON alone cannot finish a held interaction. */
    assert(ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.held && ui_test_operations_state().active_reset_widget == widget);
    assert(traced_writes(client, cursor, MB_COIL_65) == 1);

    barrier = arm_write(client, MB_COIL_65);
    if(transition == 1) {
        assert(ui_show_screen(numeric_model()->uuid) == 0);
        assert(ui_test_operations_state().active_reset_action == NULL); /* Page navigation already queued OFF. */
    }
    else if(transition == 2) {
        assert(ui_set_language("zh") == 0);
        pump(15);
    }
    pointer_release();
    assert(ui_test_operations_state().active_reset_action == NULL && !ui_test_operations_state().pending_requests.held);
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    assert(ui_test_operations_state().write_pending);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 400 && ui_test_operations_state().write_pending; ++i) pump(5);
    assert(!ui_test_operations_state().write_pending && ui_test_operations_state().last_request_outcome == 1);
    mb_write_audit_t audit;
    assert(mb_worker_last_momentary_audit(ui_test_operations_state().worker, &audit) == MB_OK);
    assert(audit.point_id == MB_COIL_65 && audit.new_value == 0 &&
           audit.press_request_id == on_id && audit.result == MB_OK);
    mb_request_result_t off = wait_request(audit.request_id);
    assert(off.origin.operation_id == on.origin.operation_id);
    pump(20);
    assert(traced_writes(client, cursor, MB_COIL_65) == 2);
    assert(visible_label(lv_screen_active(), "操作成功") == NULL);
    assert(visible_label(lv_screen_active(), "Operation succeeded") == NULL);
    assert(visible_label(lv_screen_active(), "Operación correcta") == NULL);
    assert_momentary_log(&on, &off);
    printf("momentary pointer: %s; one ON/OFF pair and one log per edge passed\n",
           transition == 1 ? "page change while held" :
           transition == 2 ? "language change while held" : "normal release");
}

static void deleted_held_view_case(mb_client_t *client)
{
    const ui_generated_screen_t *model = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *widget = widget_for_write(model, MB_COIL_65);
    assert(!ui_show_screen(model->uuid)); pump(150);
    uint64_t cursor = 0;
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    lv_obj_t *object = lv_obj_create(lv_screen_active());
    uint64_t barrier = arm_write(client, MB_COIL_65);
    assert(press_generated_reset(object, widget) == 1);
    uint64_t on_id = assert_pending(client, barrier,
        ui_test_operations_state().last_request_outcome, "Operation succeeded");
    assert(ui_test_operations_state().active_reset_object == object);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    mb_request_result_t on = wait_request(on_id);
    assert(on.audit.result == MB_OK);
    lv_obj_delete(object);
    /* Destruction clears a borrowed handle, not the accepted release duty. */
    assert(!ui_test_operations_state().active_reset_object);
    assert(ui_test_operations_state().active_reset_widget == widget);
    assert(ui_test_operations_state().pending_requests.held);
    barrier = arm_write(client, MB_COIL_65);
    assert(release_active_reset() == MB_OK);
    assert(release_active_reset() == MB_OK); /* No duplicate OFF. */
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 400 && ui_test_operations_state().write_pending; ++i) pump(5);
    assert(!ui_test_operations_state().write_pending && ui_test_operations_state().last_request_outcome == 1);
    mb_write_audit_t audit;
    assert(mb_worker_last_momentary_audit(ui_test_operations_state().worker, &audit) == MB_OK);
    mb_request_result_t off = wait_request(audit.request_id);
    assert(off.origin.operation_id == on.origin.operation_id);
    assert(audit.press_request_id == on_id && audit.new_value == 0);
    assert(traced_writes(client, cursor, MB_COIL_65) == 2);
    assert_momentary_log(&on, &off);
    puts("deleted held view: borrowed reference cleared; one required OFF retains the ON identity");
}

static uint64_t assert_pending(mb_client_t *client, uint64_t barrier,
                               int previous_outcome, const char *success_text)
{
    mb_request_result_t result;
    assert(ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 1);
    uint64_t id = pending_request_id();
    assert(id != 0);
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    pump(50);
    assert(mb_worker_query_request(ui_test_operations_state().worker, id, NULL, &result) == MB_OK);
    assert(result.state == MB_REQUEST_RUNNING);
    assert(ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 1 && pending_request_id() == id);
    assert(ui_test_operations_state().last_request_outcome == previous_outcome);
    assert(visible_label(lv_screen_active(), success_text) == NULL);
    return id;
}

static void finish_write(mb_client_t *client, uint64_t barrier, uint64_t id,
                          const char *success_text)
{
    mb_request_result_t result;
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 400 && ui_test_operations_state().write_pending; ++i) pump(5);
    assert(!ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 0 && ui_test_operations_state().last_request_outcome == 1);
    assert(mb_worker_query_request(ui_test_operations_state().worker, id, NULL, &result) == MB_OK);
    assert(result.state == MB_REQUEST_COMPLETED && result.audit.result == MB_OK);
    assert(result.audit.request_id == id);
    assert(result.origin.operation_id != 0);
    assert(logged_event(result.origin.operation_id, id, "write_ack",
                        mb_point_by_id(result.audit.point_id)->logical_addr, "write") == 1);
    lv_refr_now(NULL);
    assert(visible_label(lv_screen_active(), success_text) == NULL);
}

static uint64_t numeric_case(mb_client_t *client, const char *language,
                              const char *success_text)
{
    const ui_generated_screen_t *model = numeric_model();
    const ui_generated_widget_t *widget = widget_for_write(model, MB_HR_57);
    assert(widget->read_point_id == MB_HR_257);
    mb_client_mock_set_register(client, mb_point_by_id(MB_HR_257)->pdu_offset,
                                (uint16_t)(int16_t)-3);
    assert(ui_show_screen(model->uuid) == 0);
    wait_point(MB_HR_257, -3);
    lv_obj_t *label = visible_binding(MB_HR_257, UI_TEST_BIND_VALUE);
    assert(strcmp(lv_label_get_text(label), "-3") == 0);

    lv_obj_t *object = bound_object_for_widget(widget);
    assert(object != NULL && lv_obj_is_visible(object));
    assert(lv_obj_send_event(object, LV_EVENT_CLICKED, NULL) == LV_RESULT_OK);
    assert(ui_test_operations_state().input_overlay && ui_test_operations_state().input_textarea);
    assert(strcmp(lv_textarea_get_text(ui_test_operations_state().input_textarea), "-3") == 0);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-4");
    int previous_outcome = ui_test_operations_state().last_request_outcome;
    uint64_t barrier = arm_write(client, MB_HR_57);
    assert(lv_obj_send_event(ui_test_operations_state().input_textarea, LV_EVENT_READY, NULL) == LV_RESULT_OK);
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    assert(ui_test_operations_state().input_overlay && ui_operations_pending());
    assert(ui_test_operations_state().last_request_outcome == previous_outcome);
    assert(strcmp(lv_label_get_text(label), "-3") == 0);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 400 && ui_operations_pending(); ++i) pump(5);
    assert(!ui_operations_pending() && !ui_test_operations_state().input_overlay);
    mb_write_audit_t audit;
    assert(mb_worker_last_write_audit(ui_test_operations_state().worker, &audit) == MB_OK);
    uint64_t id = audit.request_id;
    mb_request_result_t result = wait_request(id);
    assert(result.state == MB_REQUEST_COMPLETED && result.audit.step_result == MB_OK);
    assert(logged_event(result.origin.operation_id, id, "write_ack", "4X57", "write") == 1);
    assert(visible_label(lv_screen_active(), success_text) == NULL);
    assert(point_has_value(MB_HR_257, -3));
    assert(strcmp(lv_label_get_text(label), "-3") == 0);
    screenshot(language, "numeric-ack-old");

    /* ACK completion must stay quiet while polling still shows the old value. */
    pump(120);
    assert(point_has_value(MB_HR_257, -3));
    assert(strcmp(lv_label_get_text(label), "-3") == 0);
    screenshot(language, "numeric-old-visible");
    mb_client_mock_set_register(client, mb_point_by_id(MB_HR_257)->pdu_offset,
                                (uint16_t)(int16_t)-4);
    wait_point(MB_HR_257, -4);
    assert(strcmp(lv_label_get_text(label), "-4") == 0);
    screenshot(language, "numeric-read-new");
    return id;
}

static uint32_t local_setting_value(uint32_t address)
{
    uint32_t value = UINT32_MAX;
    assert(wash_local_state_get(wash_app_local_state(ui_test_driver_app()),
           WASH_LOCAL_REGISTER_RW, address, &value) == 0);
    return value;
}

static void wait_runtime_save(void)
{
    for(unsigned i = 0; i < 400 &&
        (wash_app_save_busy(ui_test_driver_app()) || ui_operations_pending()); ++i) pump(5);
    assert(!wash_app_save_busy(ui_test_driver_app()) && !ui_operations_pending());
}

static void click_input_widget(const ui_generated_widget_t *widget)
{
    lv_obj_t *object = visible_control(lv_screen_active(), widget);
    assert(object != NULL);
    pointer_press(object);
    pointer_release();
    assert(ui_test_operations_state().input_overlay != NULL);
    assert(ui_test_operations_state().input_textarea != NULL);
}

static void click_input_button(int confirm)
{
    ui_view_objects_t view = ui_input_view_objects(ui_test_operations_state().input_view_id);
    lv_obj_t *button = confirm ? view.submit : view.cancel;
    assert(button != NULL);
    pointer_press(button);
    pointer_release();
}

static void runtime_input_click_case(mb_client_t *client, mb_worker_t *worker)
{
    const char *languages[] = {"zh", "en", "es"};
    const char *passwords[] = {"80765431", "80765432", "80765433"};
    const ui_generated_screen_t *factory = ui_navigation_find("Factory Setup");
    const ui_generated_screen_t *parameters = ui_navigation_find("Parameter Settings");
    const ui_generated_screen_t *numeric = numeric_model();
    const ui_generated_widget_t *local = NULL, *password = NULL;
    const ui_generated_widget_t *number = widget_for_write(numeric, MB_HR_57);
    wash_app_t *app = ui_test_driver_app();
    wash_storage_t *storage = ui_test_driver_storage();
    wash_ops_t *ops = NULL;
    for(size_t i = 0; i < factory->widget_count; ++i)
        if(factory->widgets[i].input_kind == UI_INPUT_NUMERIC &&
           factory->widgets[i].input_register_id == UI_LOCAL_REGISTER_RW &&
           factory->widgets[i].input_address == 100) local = &factory->widgets[i];
    for(size_t i = 0; i < parameters->widget_count; ++i)
        if(parameters->widgets[i].input_kind == UI_INPUT_LOCK_PASSWORD)
            password = &parameters->widgets[i];
    assert(local && password && number);
    assert(wash_ops_create(&ops, app, worker) == 0);
    ui_operations_bind_runtime(ops);

    for(unsigned language = 0; language < ARRAY_SIZE(languages); ++language) {
        wash_setting_t initial = {100, 1};
        assert(ui_test_driver_seed_settings(&initial, 1) == 0);
        assert(ui_set_language(languages[language]) == 0);
        assert(ui_set_access_level(4) == 0);
        assert(ui_show_screen(factory->uuid) == 0);
        uint64_t version = wash_app_settings_version(app);
        click_input_widget(local);
        assert(!wash_app_save_busy(app) && wash_app_settings_version(app) == version);
        lv_textarea_set_text(ui_test_operations_state().input_textarea, "2");
        screenshot(languages[language], "runtime-local-input");
        click_input_button(0);
        assert(!ui_test_operations_state().input_overlay && local_setting_value(100) == 1);
        assert(!wash_app_save_busy(app) && wash_app_settings_version(app) == version);
        click_input_widget(local);
        lv_textarea_set_text(ui_test_operations_state().input_textarea, "2");
        wash_storage_test_block(storage, 1);
        click_input_button(1);
        assert(wash_storage_test_wait_blocked(storage, 500));
        assert(ui_test_operations_state().input_overlay && local_setting_value(100) == 1);
        wash_storage_test_block(storage, 0);
        wait_runtime_save();
        assert(!ui_test_operations_state().input_overlay && local_setting_value(100) == 2);
        assert(wash_app_settings_version(app) == version + 1);

        assert(ui_show_screen(numeric->uuid) == 0);
        uint64_t cursor = 0;
        assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
        click_input_widget(number);
        lv_textarea_set_text(ui_test_operations_state().input_textarea, "-9");
        screenshot(languages[language], "runtime-device-input");
        assert(traced_writes(client, cursor, MB_HR_57) == 0);
        click_input_button(0);
        assert(!ui_test_operations_state().input_overlay && traced_writes(client, cursor, MB_HR_57) == 0);
        click_input_widget(number);
        lv_textarea_set_text(ui_test_operations_state().input_textarea, "-9");
        uint64_t barrier = arm_write(client, MB_HR_57);
        click_input_button(1);
        assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
        assert(ui_test_operations_state().input_overlay && ui_operations_pending());
        assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
        wait_runtime_save();
        assert(!ui_test_operations_state().input_overlay && traced_writes(client, cursor, MB_HR_57) == 1);
        mb_write_audit_t audit;
        mb_request_result_t completed;
        ui_feedback_state_t feedback;
        assert(mb_worker_last_write_audit(worker, &audit) == MB_OK);
        assert(mb_worker_query_request(worker, audit.request_id, NULL, &completed) == MB_OK);
        ui_feedback_get_state(&feedback);
        assert(feedback.operation_id == completed.origin.operation_id);

        assert(ui_set_access_level(4) == 0);
        assert(ui_show_screen(parameters->uuid) == 0);
        assert(ui_test_driver_password_level(passwords[language]) == 0);
        click_input_widget(password);
        assert(lv_textarea_get_password_mode(ui_test_operations_state().input_textarea));
        assert(!*lv_textarea_get_text(ui_test_operations_state().input_textarea));
        lv_textarea_set_text(ui_test_operations_state().input_textarea, passwords[language]);
        screenshot(languages[language], "runtime-password-input");
        click_input_button(0);
        assert(!ui_test_operations_state().input_overlay && !wash_app_save_busy(app));
        assert(ui_test_driver_password_level(passwords[language]) == 0);
        click_input_widget(password);
        lv_textarea_set_text(ui_test_operations_state().input_textarea, passwords[language]);
        wash_storage_test_block(storage, 1);
        click_input_button(1);
        assert(wash_storage_test_wait_blocked(storage, 500));
        assert(ui_test_operations_state().password_save_id && ui_test_operations_state().input_overlay);
        assert(ui_test_driver_password_level(passwords[language]) == 0);
        wash_storage_test_block(storage, 0);
        wait_runtime_save();
        assert(!ui_test_operations_state().input_overlay);
        assert(ui_test_driver_password_level(passwords[language]) == 1);
        printf("%s real pointer clicks: RW100/device/password editors open, cancel has no side effect, confirmation waits for save/ACK\n", languages[language]);
    }
    ui_operations_bind_runtime(ui_test_driver_ops());
    wash_ops_destroy(ops);

}

static void runtime_click_and_save_case(mb_client_t *client, mb_worker_t *worker)
{
    const char *languages[] = {"zh", "en", "es"};
    const char *failed[] = {"保存失败，请重试", "Save failed; try again",
                            "Error al guardar; inténtelo de nuevo"};
    const ui_generated_screen_t *home = ui_navigation_find("Home");
    const ui_generated_screen_t *factory = ui_navigation_find("Factory Setup");
    const ui_generated_screen_t *other = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *start = widget_for_write(home, MB_COIL_7);
    wash_app_t *app = ui_test_driver_app();
    wash_storage_t *storage = ui_test_driver_storage();
    wash_ops_t *ops = NULL;
    mb_mock_transaction_t evidence_writes[8];
    size_t evidence_count = 0;
    mb_request_result_t evidence_result = {0};
    uint32_t saved_value = 0, failed_value = 0;
    assert(home && factory && other && start);
    assert(wash_ops_create(&ops, app, worker) == 0);
    ui_operations_bind_runtime(ops);

    for(unsigned i = 0; i < ARRAY_SIZE(languages); ++i) {
        uint64_t cursor = 0;
        wash_setting_t reset = {101, 0};
        ui_feedback_state_t feedback;
        assert(ui_test_driver_seed_settings(&reset, 1) == 0);
        uint64_t version = wash_app_settings_version(app);
        assert(ui_set_language(languages[i]) == 0);
        assert(ui_set_access_level(4) == 0);
        ui_feedback_init(i == 0 ? 1 : i == 1 ? 0 : 2);
        assert(ui_show_screen(home->uuid) == 0);
        pump(200);
        lv_obj_t *object = visible_control(lv_screen_active(), start);
        assert(object != NULL);
        assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
        uint64_t barrier = arm_write(client, MB_COIL_7);
        pointer_press(object);
        pointer_release();
        assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
        assert(ui_operations_pending() && traced_writes(client, cursor, MB_COIL_7) == 1);
        uint64_t request_id = pending_request_id();
        ui_feedback_get_state(&feedback);
        assert(!feedback.visible || feedback.kind == UI_FEEDBACK_PENDING);
        /* A second UI activation cannot create another accepted command. */
        assert(ui_simulator_activate("Home:8") == 0);
        assert(traced_writes(client, cursor, MB_COIL_7) == 1);
        /* A local-only save must not replace the pending Modbus tracker. */
        assert(ui_show_screen(factory->uuid) == 0);
        pump(200);
        assert(ui_simulator_activate("Factory Setup:2") == 0);
        assert(ui_operations_pending() && !wash_app_save_busy(app));
        assert(ui_test_operations_state().pending_requests.count == 1 &&
               pending_request_id() == request_id);
        assert(local_setting_value(101) == 0 && wash_app_settings_version(app) == version);
        assert(ui_navigation_current_model() == factory);
        assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
        for(unsigned n = 0; n < 200 && ui_operations_pending(); ++n) pump(5);
        assert(!ui_operations_pending() && traced_writes(client, cursor, MB_COIL_7) == 1);
        assert(ui_test_operations_state().pending_requests.count == 0 &&
               ui_test_operations_state().last_request_outcome == 1);
        ui_feedback_get_state(&feedback);
        assert(!feedback.visible); /* Device success stays quiet. */
        if(i == 0) {
            mb_mock_transaction_t transactions[1024];
            size_t count = 0;
            assert(mb_worker_query_request(worker, request_id, NULL, &evidence_result) == MB_OK);
            assert(evidence_result.state == MB_REQUEST_COMPLETED && evidence_result.audit.new_value == 1);
            assert(mb_client_mock_trace_copy_after(client, cursor, transactions, ARRAY_SIZE(transactions), &count) == MB_OK);
            for(size_t n = 0; n < count; ++n) {
                if(transactions[n].fc == 5 && transactions[n].pdu_addr == 6) {
                    assert(evidence_count < ARRAY_SIZE(evidence_writes));
                    evidence_writes[evidence_count++] = transactions[n];
                }
            }
            assert(evidence_count == 1);
        }

        /* The same save becomes available once the original ACK is consumed. */
        wash_storage_test_block(storage, 1);
        assert(ui_simulator_activate("Factory Setup:2") == 0);
        assert(wash_storage_test_wait_blocked(storage, 500));
        pump(50);
        assert(ui_navigation_current_model() == factory && local_setting_value(101) == 0);
        assert(ui_operations_pending() && wash_app_save_busy(app));
        assert(ui_simulator_activate("Factory Setup:2") == 0);
        assert(wash_app_settings_version(app) == version);
        wash_storage_test_block(storage, 0);
        wait_runtime_save();
        assert(local_setting_value(101) == 1 && wash_app_settings_version(app) == version + 1);
        saved_value = local_setting_value(101);
        assert(ui_navigation_current_model() == home);
        pump(ui_test_screen_load_time_ms() + 20U);

        assert(ui_test_driver_seed_settings(&reset, 1) == 0);
        assert(ui_show_screen(factory->uuid) == 0);
        pump(200);
        version = wash_app_settings_version(app);
        wash_storage_test_fail(storage, 13); /* SQLITE_FULL. */
        wash_storage_test_block(storage, 1);
        assert(ui_simulator_activate("Factory Setup:2") == 0);
        assert(wash_storage_test_wait_blocked(storage, 500));
        assert(ui_navigation_current_model() == factory);
        wash_storage_test_block(storage, 0);
        wait_runtime_save();
        assert(local_setting_value(101) == 0 && wash_app_settings_version(app) == version);
        failed_value = local_setting_value(101);
        assert(ui_navigation_current_model() == factory);
        ui_feedback_get_state(&feedback);
        assert(feedback.visible && feedback.kind == UI_FEEDBACK_ERROR &&
               feedback.message == UI_FEEDBACK_MSG_SAVE_FAILED && strcmp(feedback.text, failed[i]) == 0);
        assert(visible_label(lv_layer_top(), failed[i]) != NULL);
        wash_storage_test_fail(storage, 0);
        ui_feedback_init(i == 0 ? 1 : i == 1 ? 0 : 2);
        /* A save owned outside this view is busy, not a broken device cable. */
        uint64_t external_ticket = 0;
        wash_setting_t external_change = {100, 3};
        wash_storage_test_block(storage, 1);
        assert(wash_app_submit_settings(app, &external_change, 1, wash_operation_log_next_id(), 1,
                                       &external_ticket) == 0);
        assert(wash_storage_test_wait_blocked(storage, 500));
        assert(ui_simulator_activate("Factory Setup:2") == 0);
        ui_feedback_get_state(&feedback);
        assert(feedback.message == UI_FEEDBACK_MSG_STORAGE_BUSY && local_setting_value(101) == 0);
        screenshot_root(lv_layer_top(), languages[i], "storage-busy-reason");
        wash_storage_test_block(storage, 0);
        wash_app_save_result_t external_result = {0};
        int taken = 0;
        for(unsigned n = 0; n < 200 && !taken; ++n) {
            pump(5);
            taken = wash_app_take_save_result(app, external_ticket, &external_result);
        }
        assert(taken == 1 && external_result.error == 0);
        ui_feedback_init(i == 0 ? 1 : i == 1 ? 0 : 2);
        printf("%s runtime: MB_COIL_7 ON once; pending command retains its tracker and blocks RW101 save; ACK permits save; save waits before navigation and failure stays visible\n", languages[i]);
    }
    /* Leaving and returning creates a different page instance. Accepted work
     * still commits, but its old navigation must never run on this instance. */
    wash_setting_t reset = {101, 0};
    assert(ui_test_driver_seed_settings(&reset, 1) == 0);
    assert(ui_show_screen(factory->uuid) == 0);
    pump(200);
    lv_obj_t *old_screen = lv_screen_active();
    wash_storage_test_block(storage, 1);
    assert(ui_simulator_activate("Factory Setup:2") == 0);
    assert(wash_storage_test_wait_blocked(storage, 500));
    assert(ui_show_screen(other->uuid) == 0);
    pump(ui_test_screen_load_time_ms() + 20U);
    assert(!lv_obj_is_valid(old_screen));
    assert(ui_show_screen(factory->uuid) == 0);
    pump(ui_test_screen_load_time_ms() + 20U);
    wash_storage_test_block(storage, 0);
    wait_runtime_save();
    assert(local_setting_value(101) == 1 && ui_navigation_current_model() == factory);
    assert(mkdir("build/ui-runtime-fixes", 0700) == 0 || errno == EEXIST);
    FILE *evidence = fopen("build/ui-runtime-fixes/ui-entry.json", "w");
    assert(evidence != NULL);
    fprintf(evidence, "{\n  \"operation_id\":\"%s|%s|click\",\n  \"point_id\":\"MB_COIL_7\",\n  \"value\":%u,\n  \"writes\":[",
            home->uuid, start->source_uuid, (unsigned)evidence_result.audit.new_value);
    for(size_t n = 0; n < evidence_count; ++n) {
        const mb_mock_transaction_t *tx = &evidence_writes[n];
        fprintf(evidence, "%s{\"seq\":%llu,\"fc\":%u,\"pdu_addr\":%d,\"count\":%d,\"completed\":%u,\"result\":%d}",
            n ? "," : "", (unsigned long long)tx->seq, tx->fc, tx->pdu_addr, tx->count, tx->completed, tx->result);
    }
    fprintf(evidence, "],\n  \"save\":{\"operation_id\":\"b26b4516-447c-4fb9-8e5e-31f4a189c5fa|c71871f2-da22-45c8-b4b8-367e1e4374e5|click\",\"register\":\"RW101\",\"success_value\":%u,\"failure_value\":%u}\n}\n", saved_value, failed_value);
    assert(fclose(evidence) == 0);
    ui_operations_bind_runtime(ui_test_driver_ops());
    wash_ops_destroy(ops);

    puts("runtime save survives old page deletion without running stale navigation");
}

static void runtime_control_lock_case(void)
{
    const char *reasons[] = {"release_unconfirmed", "release_rejected", "release_not_submitted",
                             "reset_unconfirmed", "unknown_internal_reason"};
    const char *messages[] = {
        "松开结果未确认，请现场检查\nRelease not confirmed; check the equipment\nLiberación sin confirmar; revise el equipo",
        "设备拒绝松开，请现场检查\nRelease rejected; check the equipment\nLiberación rechazada; revise el equipo",
        "无法发送松开指令，请现场检查\nUnable to send release; check the equipment\nNo se pudo enviar la liberación; revise el equipo",
        "复位结果未确认，请现场检查\nReset not confirmed; check the equipment\nRestablecimiento sin confirmar; revise el equipo",
        "操作未完成，请现场检查\nOperation incomplete; check the equipment\nOperación incompleta; revise el equipo"};
    for(unsigned i = 0; i < ARRAY_SIZE(reasons); ++i) {
        ui_control_lock_apply(1, 1, reasons[i]);
        lv_obj_update_layout(lv_layer_top());
        assert(visible_label(lv_layer_top(), reasons[i]) == NULL);
        lv_obj_t *label = visible_label(lv_layer_top(), messages[i]);
        assert(label != NULL);
        lv_obj_update_layout(label);
        assert(lv_obj_get_height(label) < 100);
        screenshot_root(lv_layer_top(), "all", reasons[i]);
    }
    ui_control_lock_apply(0, 0, NULL);
    /* Warm the actual LVGL labels/draw path before measuring repeated
     * creation and deletion, including the longer translated causes. */
    for(unsigned i = 0; i < 10; ++i) {
        ui_control_lock_apply(1, i % 2, reasons[i % ARRAY_SIZE(reasons)]);
        lv_obj_update_layout(lv_layer_top());
        lv_refr_now(NULL);
        ui_control_lock_apply(0, 0, NULL);
        lv_refr_now(NULL);
    }
    lv_mem_monitor_t before, after;
    lv_mem_monitor(&before);
    uint32_t top_children = lv_obj_get_child_count(lv_layer_top());
    size_t before_used = before.total_size - before.free_size, peak_used = before_used;
    assert(before.total_size != 0);
    for(unsigned i = 0; i < 200; ++i) {
        ui_control_lock_apply(1, i % 2, reasons[i % ARRAY_SIZE(reasons)]);
        lv_obj_update_layout(lv_layer_top());
        lv_refr_now(NULL);
        ui_control_lock_apply(0, 0, NULL);
        lv_refr_now(NULL);
        lv_mem_monitor(&after);
        size_t used = after.total_size - after.free_size;
        if(used > peak_used) peak_used = used;
        assert(used <= before_used + 256U);
        assert(lv_obj_get_child_count(lv_layer_top()) == top_children);
    }
    size_t after_used = after.total_size - after.free_size;
    FILE *memory = fopen("build/ui-runtime-fixes/control-lock-memory.json", "w");
    assert(memory != NULL);
    fprintf(memory, "{\"warmup_cycles\":10,\"measured_cycles\":200,\"before_bytes\":%zu,\"after_bytes\":%zu,\"peak_after_cleanup_bytes\":%zu,\"top_children\":%u}\n",
            before_used, after_used, peak_used, (unsigned)top_children);
    assert(fclose(memory) == 0);
    printf("LVGL control lock: 200 create/destroy cycles; heap %zu -> %zu bytes; peak after cleanup %zu bytes\n",
           before_used, after_used, peak_used);
    puts("control fault screen shows plain Chinese, English and Spanish reasons");
}

static void runtime_recovery_case(mb_client_t *client, mb_worker_t *worker)
{
    const ui_generated_screen_t *model = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *widget = widget_for_write(model, MB_COIL_65);
    const char *languages[] = {"zh", "en", "es"};
    const char *retry_text = "重试恢复\nRetry recovery\nReintentar recuperación";
    for(unsigned i = 0; i < ARRAY_SIZE(languages); ++i) {
        wash_ops_t *ops = NULL;
        uint64_t cursor = 0;
        assert(wash_ops_create(&ops, ui_test_driver_app(), worker) == 0);
        ui_operations_bind_runtime(ops);

        assert(ui_set_language(languages[i]) == 0);
        assert(ui_set_access_level(4) == 0);
        assert(ui_show_screen(model->uuid) == 0);
        pump(150);
        assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
        wash_caller_t controller = {.remote = 1, .connection_id = 71,
            .request_seq = 1, .level = 4};
        uint64_t epoch = 0;
        const char *reason = NULL;
        assert(wash_ops_control_acquire(ops, &controller, &epoch, &reason) == WASH_OPS_OK);
        controller.control_epoch = epoch;
        wash_ops_receipt_t pressed = {0};
        char operation[180];
        snprintf(operation, sizeof(operation), "%s|%s|click", model->uuid, widget->source_uuid);
        assert(wash_ops_press(ops, &controller, operation, &pressed) == WASH_OPS_OK);
        mb_request_result_t on = wait_request(pressed.request_ids[0]);
        assert(on.audit.new_value == 1 && on.audit.step_result == MB_OK);
        mb_client_mock_set_exception(client, 2);
        wash_ops_connection_lost(ops, controller.connection_id, test_ticks());
        for(unsigned n = 0; n < 200 && wash_ops_control_state(ops) != WASH_CONTROL_FAULT; ++n) pump(5);
        assert(wash_ops_control_state(ops) == WASH_CONTROL_FAULT);
        pump(30); /* the UI shows the new control state on its next timer tick */
        assert(traced_writes(client, cursor, MB_COIL_65) == 2);
        lv_obj_t *retry = visible_label(lv_layer_top(), retry_text);
        assert(retry != NULL && lv_obj_is_visible(retry));
        screenshot_root(lv_layer_top(), languages[i], "recovery-failed");

        /* Explicit retry while still broken stays locked, with just one OFF. */
        pointer_press(lv_obj_get_parent(retry));
        pointer_release();
        for(unsigned n = 0; n < 200 && wash_ops_control_state(ops) != WASH_CONTROL_FAULT; ++n) pump(5);
        assert(wash_ops_control_state(ops) == WASH_CONTROL_FAULT);
        pump(30); /* the UI shows the new control state on its next timer tick */
        assert(traced_writes(client, cursor, MB_COIL_65) == 3);
        mb_client_mock_set_exception(client, 0);
        uint64_t barrier = arm_write(client, MB_COIL_65);
        retry = visible_label(lv_layer_top(), retry_text);
        pointer_press(lv_obj_get_parent(retry));
        pointer_release();
        assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
        pump(25);
        assert(wash_ops_control_state(ops) == WASH_CONTROL_WINDING);
        assert(visible_label(lv_layer_top(), retry_text) == NULL);
        ui_operations_recover_control();
        assert(traced_writes(client, cursor, MB_COIL_65) == 4);
        screenshot_root(lv_layer_top(), languages[i], "recovery-pending");
        assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
        for(unsigned n = 0; n < 200 && wash_ops_control_state(ops) != WASH_CONTROL_AVAILABLE; ++n) pump(5);
        assert(wash_ops_control_state(ops) == WASH_CONTROL_AVAILABLE);
        pump(30); /* the UI shows the new control state on its next timer tick */
        assert(visible_label(lv_layer_top(), "故障锁定\nFault lock\nBloqueo por fallo") == NULL);
        mb_write_audit_t audit;
        assert(mb_worker_last_momentary_audit(worker, &audit) == MB_OK);
        assert(audit.new_value == 0 && audit.step_result == MB_OK);
        /* Ordinary use actually works again, not only the displayed state. */
        pointer_press(visible_control(lv_screen_active(), widget));
        pointer_release();
        for(unsigned n = 0; n < 200 && ui_operations_pending(); ++n) pump(5);
        assert(!ui_operations_pending() && traced_writes(client, cursor, MB_COIL_65) == 6);
        ui_operations_bind_runtime(ui_test_driver_ops());
        wash_ops_destroy(ops);
    }

    puts("real pointer recovery: fault persists until OFF ACK; pending button hidden, no duplicate ON/OFF, local operation restored in three languages");
}

static void runtime_numeric_completion_case(mb_client_t *client, mb_worker_t *worker)
{
    wash_ops_t *ops = NULL;
    const ui_generated_screen_t *model = numeric_model();
    const ui_generated_widget_t *widget = widget_for_write(model, MB_HR_57);
    uint64_t cursor = 0;
    assert(wash_ops_create(&ops, ui_test_driver_app(), worker) == 0);
    ui_operations_bind_runtime(ops);

    assert(ui_set_access_level(4) == 0);
    assert(ui_show_screen(model->uuid) == 0);
    show_native_input(widget, mb_point_by_id(MB_HR_57));
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-5");
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    uint64_t barrier = arm_write(client, MB_HR_57);
    ui_test_submit_input();
    assert(ui_test_operations_state().input_overlay != NULL && ui_operations_pending());
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    ui_test_submit_input();
    assert(traced_writes(client, cursor, MB_HR_57) == 1);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 100 && ui_operations_pending(); ++i) pump(5);
    assert(!ui_operations_pending() && ui_test_operations_state().input_overlay == NULL);
    assert(traced_writes(client, cursor, MB_HR_57) == 1);

    show_native_input(widget, mb_point_by_id(MB_HR_57));
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-6");
    barrier = arm_write(client, MB_HR_57);
    ui_test_submit_input();
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    mb_client_mock_set_exception(client, 3);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 100 && ui_operations_pending(); ++i) pump(5);
    assert(!ui_operations_pending() && ui_test_operations_state().input_overlay != NULL);
    mb_client_mock_set_exception(client, 0);
    close_native_input();

    show_native_input(widget, mb_point_by_id(MB_HR_57));
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-7");
    barrier = arm_write(client, MB_HR_57);
    ui_test_submit_input();
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    close_native_input();
    show_native_input(widget, mb_point_by_id(MB_HR_57));
    uint64_t next_input_id = ui_test_operations_state().input_view_id;
    assert(next_input_id != 0);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 100 && ui_operations_pending(); ++i) pump(5);
    assert(!ui_operations_pending() && ui_test_operations_state().input_view_id == next_input_id &&
           ui_test_operations_state().input_overlay != NULL);
    close_native_input();

    show_native_input(widget, mb_point_by_id(MB_HR_57));
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-8");
    barrier = arm_write(client, MB_HR_57);
    ui_test_submit_input();
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    /* Losing the worker while an accepted input is pending must fail shutdown. */
    ui_operations_set_worker(NULL);
    assert(ui_operations_flush_checked() != 0);
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    ui_operations_bind_runtime(ui_test_driver_ops());
    wash_ops_destroy(ops);
    puts("runtime numeric input waits for ACK, isolates old views, and reports unresolved shutdown work");
}


static void exception_result_cases(mb_client_t *client)
{
    const ui_generated_screen_t *model = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *widget = widget_for_write(model, MB_COIL_51);
    const unsigned codes[] = {1, 2, 3, 6, 10, 4, 5, 8, 11, 7};
    const ui_feedback_message_t messages[] = {
        UI_FEEDBACK_MSG_WRITE_FUNCTION, UI_FEEDBACK_MSG_WRITE_ADDRESS,
        UI_FEEDBACK_MSG_WRITE_VALUE, UI_FEEDBACK_MSG_WRITE_BUSY,
        UI_FEEDBACK_MSG_WRITE_PATH, UI_FEEDBACK_MSG_WRITE_EXCEPTION,
        UI_FEEDBACK_MSG_WRITE_PROCESSING, UI_FEEDBACK_MSG_WRITE_EXCEPTION,
        UI_FEEDBACK_MSG_WRITE_EXCEPTION, UI_FEEDBACK_MSG_WRITE_EXCEPTION};
    const char *languages[] = {"zh", "en", "es"};
    assert(ui_show_screen(model->uuid) == 0);
    for(unsigned language = 0; language < ARRAY_SIZE(languages); ++language) {
        assert(ui_set_language(languages[language]) == 0);
        for(unsigned i = 0; i < ARRAY_SIZE(codes); ++i) {
            uint64_t cursor = 0;
            assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
            uint64_t barrier = arm_write(client, MB_COIL_51);
            activate_generated_widget(bound_object_for_widget(widget), widget);
            assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
            uint64_t id = pending_request_id();
            mb_client_mock_set_exception(client, (int)codes[i]);
            assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
            mb_request_result_t result = wait_request(id);
            for(unsigned attempt = 0; attempt < 100 && ui_operations_pending(); ++attempt) pump(5);
            assert(result.audit.step_exception_code == codes[i]);
            assert(ui_test_operations_state().last_request_outcome == (i < 5 ? -1 : -2));
            ui_feedback_state_t feedback;
            ui_feedback_get_state(&feedback);
            assert(feedback.visible && feedback.message == messages[i]);
            assert(feedback.kind == (i < 5 ? UI_FEEDBACK_ERROR : UI_FEEDBACK_UNKNOWN));
            assert(feedback.operation_id == result.origin.operation_id);
            assert(traced_writes(client, cursor, MB_COIL_51) == 1);
            mb_client_mock_set_exception(client, 0);
            pump(25);
            mb_request_result_t retained = wait_request(id);
            assert(retained.audit.step_exception_code == codes[i]);
        }
    }
    puts("Three-language write rejection/unknown causes, retained exceptions, one attempt passed");
}


static void local_pulse_case(void)
{
    ui_generated_widget_t business = {0};
    business.label_zh = "测试本地脉冲";
    business.target_uuid = "";
    business.read_point_id = business.write_point_id = UI_POINT_NONE;
    ui_generated_control_action_t pulse = {0};
    pulse.point_id = UI_POINT_NONE;
    pulse.kind = UI_CONTROL_ACTION_LOCAL_BIT;
    pulse.register_id = UI_LOCAL_REGISTER_LW;
    pulse.address = 777;
    pulse.operation = UI_ACTION_OP_ON_PULSE;
    pulse.pulse_ms = 20;
    uint64_t id = wash_operation_log_next_id();
    assert(ui_test_apply_local_action(&pulse, id, &business) == 0);
    pump(80);
    uint32_t value = 1;
    assert(ui_local_state_get(UI_LOCAL_REGISTER_LW, 777, &value) == 0 && value == 0);
    assert(logged_event(id, 0, "completed", "LW777", "pulse_final") == 1);

    /* A navigation-only temporary flag must remain absent from operation logs. */
    business.action = UI_ACTION_NAVIGATE;
    id = wash_operation_log_next_id();
    assert(ui_test_apply_local_action(&pulse, id, &business) == 0);
    pump(80);
    assert(logged_event(id, 0, "completed", "LW777", "pulse_final") == 0);
}

static void rejection_cases(void)
{
    const ui_generated_screen_t *model = numeric_model();
    assert(ui_show_screen(model->uuid) == 0);
    const ui_generated_widget_t *numeric = widget_for_write(model, MB_HR_57);
    show_native_input(numeric, mb_point_by_id(MB_HR_57));
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-99");
    ui_test_submit_input();
    assert(ui_test_operations_state().input_overlay != NULL && !ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 0);
    close_native_input();

    const ui_generated_widget_t *password = NULL;
    for(size_t i = 0; i < ui_generated_screen_count; ++i)
        for(size_t j = 0; j < ui_generated_screens[i].widget_count; ++j)
            if(ui_generated_screens[i].widgets[j].input_kind == UI_INPUT_LOCK_PASSWORD)
                password = &ui_generated_screens[i].widgets[j];
    assert(password != NULL);
    assert(ui_set_access_level(4) == 0);
    show_native_input(password, NULL);
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "98765432");
    assert(ui_set_access_level(1) == 0);
    ui_test_submit_input();
    assert(!ui_test_operations_state().password_save_id && ui_test_operations_state().input_overlay != NULL);
    close_native_input();

    const ui_generated_screen_t *brush = ui_navigation_find("Brush Control 340");
    assert(ui_show_screen(brush->uuid) == 0);
    ui_generated_widget_t denied = *widget_for_write(brush, MB_COIL_51);
    denied.controls_user_level = 1;
    denied.required_level = 4;
    denied.auto_password_prompt = 0;
    assert(!ui_test_bind_widget_source(&denied, brush));
    activate_generated_widget(NULL, &denied);
    assert(!ui_test_bind_widget_source(NULL, NULL));
    assert(!ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 0);
    assert(ui_set_access_level(4) == 0);

    wait_log();
    FILE *file = fopen(operation_log_path, "r");
    assert(file != NULL);
    char line[4096];
    unsigned range = 0, secret_denied = 0, permission = 0;
    while(fgets(line, sizeof(line), file)) {
        assert(strstr(line, "98765432") == NULL && strstr(line, "THP1") == NULL);
        if(strstr(line, "\"reason\":\"invalid_value\"")) {
            assert(strstr(line, "\"result\":\"rejected\"") && strstr(line, "\"request_id\":0,"));
            assert(strstr(line, "\"target\":\"4X57\"") && strstr(line, "\"value\":-99,"));
            ++range;
        }
        if(strstr(line, "\"reason\":\"permission_denied\"")) {
            assert(strstr(line, "\"result\":\"rejected\"") && strstr(line, "\"request_id\":0,"));
            if(strstr(line, "\"target\":\"lock_password\"")) {
                assert(strstr(line, "\"has_value\":0,\"value\":null") != NULL);
                ++secret_denied;
            }
            if(strstr(line, "\"target\":\"0X51\"")) {
                assert(strstr(line, "\"value\":1,") != NULL);
                ++permission;
            }
        }
    }
    fclose(file);
    assert(range == 1 && secret_denied == 1 && permission == 1);
}

static void unchanged_local_setting_case(void)
{
    wash_setting_t existing = {101, 1};
    assert(ui_test_driver_seed_settings(&existing, 1) == 0);
    assert(ui_show_screen("Factory Setup") == 0);
    pump(ui_test_screen_load_time_ms() + 20U);
    /* Locate the real generated control, independent of translation text. */
    const ui_generated_screen_t *model = ui_navigation_find("Factory Setup");
    const ui_generated_widget_t *widget = NULL;
    for(size_t i = 0; i < model->widget_count; ++i)
        if(model->widgets[i].kind == UI_WIDGET_BUTTON &&
           strcmp(model->widgets[i].component_id, "2") == 0) widget = &model->widgets[i];
    assert(widget != NULL);
    lv_obj_t *object = visible_control(lv_screen_active(), widget);
    pointer_press(object);
    pump(30);
    assert(ui_test_operations_state().local_save_id == 0);
    pointer_release();
    assert(ui_test_operations_state().local_save_id == 0); /* Same value does not submit a fake disk save. */
    wait_log();
    FILE *file = fopen(operation_log_path, "r");
    assert(file != NULL);
    char line[4096];
    unsigned unchanged = 0;
    while(fgets(line, sizeof(line), file)) {
        if(strstr(line, "\"target\":\"RW101\"")) {
            assert(strstr(line, "\"result\":\"unchanged\""));
            assert(strstr(line, "\"reason\":\"already_set\""));
            assert(strstr(line, "\"value\":1,"));
            ++unchanged;
        }
    }
    fclose(file);
    assert(unchanged == 1);
}

static unsigned language_log_count(void)
{
    char line[4096];
    uint64_t previous_id = 0;
    unsigned count = 0;
    wait_log();
    FILE *file = fopen(operation_log_path, "r");
    assert(file != NULL);
    while(fgets(line, sizeof(line), file)) {
        if(!strstr(line, "\"target\":\"SRW10050\"")) continue;
        assert(strstr(line, "\"result\":\"completed\"") != NULL);
        assert(strstr(line, "\"request_id\":0,") != NULL);
        assert(strstr(line, "\"phase\":\"submit\"") != NULL);
        const char *id = strstr(line, "\"operation_id\":");
        assert(id != NULL);
        uint64_t operation_id = strtoull(id + strlen("\"operation_id\":"), NULL, 10);
        assert(operation_id > previous_id);
        previous_id = operation_id;
        ++count;
    }
    fclose(file);
    return count;
}

static void language_pointer_case(void)
{
    assert(ui_set_language("zh") == 0);
    assert(ui_show_screen("parameters") == 0);
    pump(ui_test_screen_load_time_ms() + 20U);
    const ui_generated_widget_t *widget = NULL;
    for(size_t i = 0; i < ui_navigation_find("Parameter Settings")->widget_count; ++i) {
        const ui_generated_widget_t *candidate = &ui_navigation_find("Parameter Settings")->widgets[i];
        for(size_t j = candidate->control_action_start;
            j < candidate->control_action_start + candidate->control_action_count; ++j)
            if(ui_generated_control_actions[j].operation == UI_ACTION_OP_LANGUAGE_NEXT)
                widget = candidate;
    }
    assert(widget != NULL);
    const int expected[] = {UI_TEST_LANGUAGE_ZH, UI_TEST_LANGUAGE_EN,
                                       UI_TEST_LANGUAGE_ES, UI_TEST_LANGUAGE_ZH};
    unsigned initial_logs = language_log_count();
    for(unsigned i = 0; i < 3; ++i) {
        assert(ui_current_language() == expected[i]);
        pointer_press(visible_control(lv_screen_active(), widget));
        pump(30);
        assert(ui_current_language() == expected[i]);
        assert(language_log_count() == initial_logs + i);
        pointer_release();
        pump(20);
        if(ui_current_language() != expected[i + 1])
            fprintf(stderr, "language pointer step %u: got %d, expected %d; logs %u\n",
                    i, ui_current_language(), expected[i + 1], language_log_count());
        assert(ui_current_language() == expected[i + 1]);
        assert(language_log_count() == initial_logs + i + 1);
    }
    puts("local language pointer: CLICKED-only cycle and exactly one operation log per click passed");
}

static void missing_business_runtime_case(mb_client_t *client)
{
    const ui_generated_screen_t *brush = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *click = widget_for_write(brush, MB_COIL_51);
    const ui_generated_widget_t *reset = widget_for_write(brush, MB_COIL_65);
    const ui_generated_screen_t *numeric = numeric_model();
    const ui_generated_widget_t *input = widget_for_write(numeric, MB_HR_57);
    uint64_t cursor = 0;

    pump(ui_test_screen_load_time_ms() + 20U);
    assert(ui_show_screen(brush->uuid) == 0);
    pump(ui_test_screen_load_time_ms() + 20U);

    ui_operations_bind_runtime(NULL);
    assert(ui_set_access_level(4) == 0);
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    activate_generated_widget(bound_object_for_widget(click), click);
    pump(30);
    assert(!ui_operations_pending() &&
           ui_test_operations_state().pending_requests.count == 0 &&
           traced_writes(client, cursor, MB_COIL_51) == 0);

    assert(generated_widget_reset_action(reset) != NULL);
    assert(press_generated_reset(bound_object_for_widget(reset), reset) == -1);
    pump(30);
    assert(ui_test_operations_state().active_reset_widget == NULL &&
           !ui_test_operations_state().pending_requests.held &&
           release_active_reset() == MB_OK &&
           traced_writes(client, cursor, MB_COIL_65) == 0);

    assert(ui_show_screen(numeric->uuid) == 0);
    pump(ui_test_screen_load_time_ms() + 20U);

    show_native_input(input, mb_point_by_id(MB_HR_57));
    assert(ui_test_operations_state().input_textarea != NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "-9");
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    ui_test_submit_input();
    pump(30);
    assert(ui_test_operations_state().input_overlay != NULL &&
           !ui_operations_pending() &&
           ui_test_operations_state().pending_requests.count == 0 &&
           traced_writes(client, cursor, MB_HR_57) == 0);
    close_native_input();

    ui_operations_bind_runtime(ui_test_driver_ops());
    puts("missing business runtime rejects click, input, and press without device writes");
}

static uint64_t button_case(mb_client_t *client, const char *language,
                             const char *success_text)
{
    const ui_generated_screen_t *model = ui_navigation_find("Brush Control 340");
    assert(model != NULL);
    const ui_generated_widget_t *widget = widget_for_write(model, MB_COIL_51);
    assert(widget->read_point_id == MB_COIL_251);
    mb_client_mock_set_bit(client, mb_point_by_id(MB_COIL_251)->pdu_offset, 0);
    assert(ui_show_screen(model->uuid) == 0);
    wait_point(MB_COIL_251, 0);
    lv_obj_t *image = visible_binding(MB_COIL_251, UI_TEST_BIND_IMAGE);
    const lv_image_dsc_t *off = ui_fstudio_asset_image(widget->graph_asset_off);
    const lv_image_dsc_t *on = ui_fstudio_asset_image(widget->graph_asset_on);
    assert(off != NULL && on != NULL && off != on);
    assert(lv_image_get_src(image) == off);
    lv_obj_t *object = bound_object_for_widget(widget);
    assert(object != NULL && lv_obj_is_visible(object));
    int previous_outcome = ui_test_operations_state().last_request_outcome;
    uint64_t cursor = 0;
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    uint64_t barrier = arm_write(client, MB_COIL_51);
    pointer_press(object);
    pump(30);
    assert(!ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 0);
    assert(traced_writes(client, cursor, MB_COIL_51) == 0);
    pointer_release();
    uint64_t id = assert_pending(client, barrier, previous_outcome, success_text);
    assert(lv_image_get_src(image) == off);
    finish_write(client, barrier, id, success_text);
    assert(traced_writes(client, cursor, MB_COIL_51) == 1);
    assert(point_has_value(MB_COIL_251, 0));
    assert(lv_image_get_src(image) == off);
    screenshot(language, "button-ack-off");
    mb_client_mock_set_bit(client, mb_point_by_id(MB_COIL_251)->pdu_offset, 1);
    wait_point(MB_COIL_251, 1);
    assert(lv_image_get_src(image) == on);
    screenshot(language, "button-read-on");
    pump(120);
    return id;
}

static void home_start_pending_case(mb_client_t *client)
{
    struct {
        lv_obj_t *object;
        int disabled;
    } controls[128];
    struct {
        lv_obj_t *object;
        const void *source;
        int point_id;
    } images[128];
    size_t control_count = 0, image_count = 0;
    const ui_generated_widget_t *widget = widget_for_write(ui_navigation_find("Home"), MB_COIL_7);
    assert(strcmp(widget->component_id, "8") == 0 &&
           widget->read_point_id == MB_COIL_207);
    mb_client_mock_set_bit(client, mb_point_by_id(MB_COIL_207)->pdu_offset, 0);
    mb_client_mock_set_bit(client, mb_point_by_id(MB_COIL_208)->pdu_offset, 1);
    mb_client_mock_set_bit(client, mb_point_by_id(MB_COIL_209)->pdu_offset, 0);
    assert(ui_show_screen(ui_navigation_find("Home")->uuid) == 0);
    wait_point(MB_COIL_207, 0);
    wait_point(MB_COIL_208, 1);
    wait_point(MB_COIL_209, 0);
    pump(ui_test_screen_load_time_ms() + 20U);
    lv_obj_t *object = bound_object_for_widget(widget);
    assert(object != NULL && !lv_obj_has_state(object, LV_STATE_DISABLED));
    mb_snapshot_t snapshot;
    assert(mb_worker_get_snapshot(ui_test_operations_state().worker, &snapshot) == MB_OK);
    for(size_t i = 0; i < ui_test_condition_count(); ++i) {
        lv_obj_t *object = ui_test_condition_object(i);
        if(!lv_obj_is_valid(object) || !lv_obj_is_visible(object)) continue;
        assert(control_count < sizeof(controls) / sizeof(controls[0]));
        controls[control_count].object = object;
        controls[control_count++].disabled = lv_obj_has_state(object, LV_STATE_DISABLED);
    }
    for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
        ui_test_snapshot_binding_t copy;
        assert(ui_test_snapshot_at(i, &copy) == 0);
        const ui_test_snapshot_binding_t *binding = &copy;
        if((binding->kind != UI_TEST_BIND_IMAGE &&
            binding->kind != UI_TEST_BIND_HOME_IMAGE &&
            binding->kind != UI_TEST_BIND_HOME_RUN_IMAGE) ||
           !lv_obj_is_valid(binding->object) || !lv_obj_is_visible(binding->object)) continue;
        const mb_point_desc_t *point = mb_point_by_id(binding->point_id);
        int64_t value = 0;
        mb_quality_t quality = MB_QUALITY_BAD;
        assert(point != NULL);
        assert(mb_snapshot_get_value(&snapshot, point->station, point->area,
                                    point->main_addr, &value, &quality) == MB_OK);
        assert(quality == MB_QUALITY_GOOD);
        const void *source = ui_fstudio_asset_image(value != 0 ?
            binding->graph_asset_on : binding->graph_asset_off);
        assert(source != NULL && lv_image_get_src(binding->object) == source);
        assert(image_count < sizeof(images) / sizeof(images[0]));
        images[image_count].object = binding->object;
        images[image_count].point_id = binding->point_id;
        images[image_count++].source = source;
    }
    assert(control_count > 3 && image_count >= 3);

    /* Count backend attempts independently of the short read/write trace;
     * rendering and log flushing may outlive its retention window. */
    uint64_t initial_write_count = 0;
    assert(mb_client_mock_write_bit_count(client, mb_point_by_id(MB_COIL_7)->pdu_offset,
                                          &initial_write_count) == MB_OK);
    uint64_t cursor = 0;
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    uint64_t barrier = arm_write(client, MB_COIL_7);
    int previous_outcome = ui_test_operations_state().last_request_outcome;
    pointer_press(object);
    pump(30);
    assert(!ui_test_operations_state().write_pending && traced_writes(client, cursor, MB_COIL_7) == 0);
    pointer_release();
    uint64_t id = assert_pending(client, barrier, previous_outcome, "Operación correcta");
    assert(ui_test_operations_state().pending_write_object == object);
    assert(lv_obj_has_state(object, LV_STATE_DISABLED));
    for(size_t i = 0; i < control_count; ++i)
        assert(lv_obj_has_state(controls[i].object, LV_STATE_DISABLED) ==
               (controls[i].object == object ? 1 : controls[i].disabled));
    for(size_t i = 0; i < image_count; ++i)
        assert(lv_image_get_src(images[i].object) == images[i].source);
    assert(point_has_value(MB_COIL_207, 0));
    screenshot("es", "home-start-running");

    finish_write(client, barrier, id, "Operación correcta");
    uint64_t completed_write_count = 0;
    assert(mb_client_mock_write_bit_count(client, mb_point_by_id(MB_COIL_7)->pdu_offset,
                                          &completed_write_count) == MB_OK);
    assert(completed_write_count - initial_write_count == 1);
    for(size_t i = 0; i < control_count; ++i)
        assert(lv_obj_has_state(controls[i].object, LV_STATE_DISABLED) == controls[i].disabled);
    for(size_t i = 0; i < image_count; ++i)
        assert(lv_image_get_src(images[i].object) == images[i].source);
    assert(point_has_value(MB_COIL_207, 0));
    screenshot("es", "home-start-ack-state0");

    mb_client_mock_set_bit(client, mb_point_by_id(MB_COIL_207)->pdu_offset, 1);
    wait_point(MB_COIL_207, 1);
    for(size_t i = 0; i < image_count; ++i)
        assert(lv_image_get_src(images[i].object) ==
               (images[i].point_id == MB_COIL_207 ?
                (const void *)ui_fstudio_asset_image(widget->graph_asset_on) : images[i].source));
    screenshot("es", "home-start-read-state1");
    printf("Home Start: real RUNNING request disables only c8; %zu controls and %zu read-state images preserved through ACK; later read updates Start\n",
           control_count, image_count);
}


static void u32_numeric_case(mb_client_t *client, mb_worker_t *worker)
{
    const ui_generated_screen_t *model = ui_navigation_find("Advanced Settings");
    const ui_generated_widget_t *widget = widget_for_write(model, MB_HR_21);
    const mb_point_desc_t *read_point = mb_point_by_id(MB_HR_221);
    const mb_point_desc_t *write_point = mb_point_by_id(MB_HR_21);
    assert(widget->read_point_id == MB_HR_221 && write_point->data_type == MB_TYPE_U32);
    mb_client_mock_set_register(client, read_point->pdu_offset, 5);
    mb_client_mock_set_register(client, read_point->pdu_offset + 1, 1);
    assert(!ui_set_language("zh") && !ui_set_access_level(4));
    assert(!ui_show_screen(model->uuid)); wait_point(MB_HR_221, 65541);
    pump(ui_test_screen_load_time_ms() + 20U);
    pointer_press(bound_object_for_widget(widget)); pointer_release();
    ui_test_operations_state_t state = ui_test_operations_state();
    assert(state.input_overlay && state.input_textarea);
    ui_view_objects_t view = ui_input_view_objects(state.input_view_id);
    assert(view.submit && !lv_obj_has_state(view.submit, LV_STATE_DISABLED));
    assert(!strcmp(lv_textarea_get_text(state.input_textarea), "65541"));
    uint64_t cursor = 0, barrier = 0;
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK);
    lv_textarea_set_text(state.input_textarea, "100000000");
    pointer_press(view.submit); pointer_release(); pump(30);
    assert(ui_test_operations_state().input_overlay && !ui_operations_pending());
    assert(traced_writes(client, cursor, MB_HR_21) == 0);
    lv_textarea_set_text(state.input_textarea, "99999999");
    assert(mb_client_mock_block_next(client, cursor, 16, write_point->pdu_offset, 2, &barrier) == MB_OK);
    pointer_press(view.submit); pointer_release();
    assert(mb_client_mock_wait_blocked(client, barrier, 1000) == MB_OK);
    pump(30); assert(lv_obj_has_state(view.submit, LV_STATE_DISABLED));
    assert(mb_client_mock_release_blocked(client, barrier) == MB_OK);
    for(unsigned i = 0; i < 400 && ui_test_operations_state().input_overlay; ++i) pump(5);
    assert(!ui_test_operations_state().input_overlay && !ui_operations_pending());
    mb_write_audit_t audit; assert(mb_worker_last_write_audit(worker, &audit) == MB_OK);
    assert(audit.point_id == MB_HR_21 && audit.new_value == 99999999 && audit.step_result == MB_OK);
    assert(traced_writes(client, cursor, MB_HR_21) == 1);
    mb_client_mock_set_register(client, read_point->pdu_offset, (uint16_t)99999999U);
    mb_client_mock_set_register(client, read_point->pdu_offset + 1, (uint16_t)(99999999U >> 16));
    wait_point(MB_HR_221, 99999999);
    pointer_press(bound_object_for_widget(widget)); pointer_release();
    assert(!strcmp(lv_textarea_get_text(ui_test_operations_state().input_textarea), "99999999"));
    close_native_input();
    puts("32-bit UI input: permission, range, one write and readback PASS");
}

int main(int argc, char **argv)
{
    /* Prevent inherited paths/seeds from reaching user data or fixture state. */
    for(size_t i = 0; environ[i] != NULL;) {
        if(strncmp(environ[i], "WASH_", 5) == 0) {
            char *name = strdup(environ[i]);
            assert(name != NULL);
            *strchr(name, '=') = '\0';
            assert(unsetenv(name) == 0);
            free(name);
            i = 0;
        }
        else ++i;
    }
    setenv("SDL_VIDEODRIVER", "dummy", 1);
    setenv("SDL_AUDIODRIVER", "dummy", 1);
    setenv("WASH_DATABASE_FILE", ":memory:", 1);
    setenv("WASH_LOCAL_STATE_FILE", "", 1);
    setenv("WASH_ALARM_HISTORY_FILE", "", 1);
    setenv("WASH_PASSWORD_HASH_FILE", "", 1);
    char log_directory[] = "/tmp/wash-ui-operation-XXXXXX";
    assert(mkdtemp(log_directory) != NULL);
    snprintf(operation_log_path, sizeof(operation_log_path), "%s/operations.jsonl", log_directory);
    assert(wash_operation_log_start(operation_log_path) == 0);
    assert(mkdir("build/ui-write-results", 0700) == 0 || errno == EEXIST);
    lv_init();
    lv_tick_set_cb(test_ticks);
    assert(lv_sdl_window_create(1024, 600) != NULL);
    test_pointer = lv_indev_create();
    assert(test_pointer != NULL);
    lv_indev_set_type(test_pointer, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(test_pointer, pointer_read);
    assert(ui_test_driver_start("mock-test", 0) == 0 && !wash_app_storage_error(ui_test_driver_app()));
    assert(ui_set_access_level(4) == 0);

    mb_worker_config_t config;
    mb_worker_t *worker = NULL;
    mb_worker_config_defaults(&config);
    config.fast_period_ms = 20;
    config.normal_period_ms = 20;
    config.slow_period_ms = 20;
    config.alarm_period_ms = 20;
    config.stale_after_ms = 5000;
    config.max_retries = 0;
    assert(mb_worker_start(&worker, &config) == MB_OK);
    assert(ui_set_modbus_worker(worker) == MB_OK);
    mb_client_t *client = mb_worker_client(worker);
    assert(client != NULL);
    int u32_only = argc == 2 && !strcmp(argv[1], "--u32-only");
    u32_numeric_case(client, worker);
    if(!u32_only) {
    missing_business_runtime_case(client);

    const char *languages[] = {"zh", "en", "es"};
    const char *success[] = {"操作成功", "Operation succeeded", "Operación correcta"};
    uint64_t previous_id = 0;
    for(unsigned i = 0; i < 3; ++i) {
        assert(ui_set_language(languages[i]) == 0);
        uint64_t numeric_id = numeric_case(client, languages[i], success[i]);
        uint64_t button_id = button_case(client, languages[i], success[i]);
        assert(numeric_id > previous_id && button_id > numeric_id);
        previous_id = button_id;
        printf("%s: request IDs %llu/%llu; pending barrier, logged ACK, no success toast, old value/state, and later poll refresh passed\n",
               languages[i], (unsigned long long)numeric_id, (unsigned long long)button_id);
    }
    home_start_pending_case(client);
    for(unsigned transition = 0; transition < 3; ++transition)
        momentary_pointer_case(client, transition);
    deleted_held_view_case(client);
    assert(ui_set_language("es") == 0);
    exception_result_cases(client);
    local_pulse_case();
    rejection_cases();
    unchanged_local_setting_case();
    language_pointer_case();
    runtime_click_and_save_case(client, worker);
    runtime_control_lock_case();
    runtime_recovery_case(client, worker);
    runtime_input_click_case(client, worker);
    runtime_numeric_completion_case(client, worker);
    }
    assert(ui_set_modbus_worker(NULL) == MB_OK);
    mb_worker_stop(worker);
    ui_test_driver_stop();
    assert(wash_operation_log_stop(2000) == 0);
    if(!u32_only) {
    FILE *source = fopen(operation_log_path, "rb");
    FILE *destination = fopen("build/ui-write-results/operations.jsonl", "wb");
    assert(source && destination);
    char data[4096];
    size_t size;
    while((size = fread(data, 1, sizeof(data), source)) != 0)
        assert(fwrite(data, 1, size, destination) == size);
    assert(fclose(source) == 0 && fclose(destination) == 0);
    }
    assert(unlink(operation_log_path) == 0);
    char lock_path[272];
    snprintf(lock_path, sizeof(lock_path), "%s.lock", operation_log_path);
    assert(unlink(lock_path) == 0 || errno == ENOENT);
    assert(rmdir(log_directory) == 0);
    lv_deinit();
    puts("UI write result integration passed; screenshots: build/ui-write-results");
    return 0;
}
