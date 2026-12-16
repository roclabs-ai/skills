#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_navigation.h"
#include "ui/ui_operations.h"
#include "ui/ui_policy.h"
#include "ui/ui_feedback.h"
#include "ui/ui_test_api.h"
#include "ui/ui_login_view.h"
#include "ui/ui_input_view.h"
#include "ui/ui_local_state.h"
#include "security/wash_auth_worker.h"
#include "security/wash_auth_session.h"
#include "security/wash_crypto.h"

#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static const char *passwords[] = {"00123456", "23456789", "34567890", "45678901"};
static const char *new_passwords[] = {"87654321", "76543210", "65432109"};
static const char *languages[] = {"zh", "en", "es"};
static const char *verifying[] = {"正在验证", "Verifying", "Verificando"};
static const char *denied[] = {"密码错误或等级不足", "Invalid password or access level", "Contraseña incorrecta o nivel insuficiente"};
static const char *ready[] = {"需要等级", "Level required", "Nivel requerido"};
static uint32_t clock_offset;
static unsigned heartbeat_count;
static char fixture_directory[] = "/tmp/wash-auth-ui-XXXXXX";
static char fixture_database[256], fixture_passwords[256];
static const char *capture_directory = "build/architecture-refactor/auth-ui";

static uint32_t monotonic_ms(void)
{
    struct timespec now; assert(!clock_gettime(CLOCK_MONOTONIC, &now));
    return (uint32_t)((uint64_t)now.tv_sec * 1000U + (unsigned long)now.tv_nsec / 1000000U);
}
static uint32_t ticks(void) { return monotonic_ms() + clock_offset; }
static void pump(unsigned milliseconds)
{
    uint32_t start = monotonic_ms();
    do {
        lv_timer_handler();
        struct timespec delay = {0, 5000000L}; nanosleep(&delay, NULL);
    } while(monotonic_ms() - start < milliseconds);
}
static void heartbeat(lv_timer_t *timer) { (void)timer; ++heartbeat_count; }
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    (void)area; (void)pixels;
    lv_display_flush_ready(display);
}
static wash_auth_worker_t *auth_worker(void) { return wash_app_auth(ui_test_driver_app()); }
static void assert_status_glyphs(lv_obj_t *label)
{
    const lv_font_t *font = lv_obj_get_style_text_font(label, LV_PART_MAIN);
    const unsigned char *text = (const unsigned char *)lv_label_get_text(label);
    assert(font && text);
    while(*text) {
        uint32_t codepoint = *text++;
        if(codepoint < 0x80U) continue;
        unsigned remaining;
        if((codepoint & 0xE0U) == 0xC0U) { codepoint &= 0x1FU; remaining = 1; }
        else if((codepoint & 0xF0U) == 0xE0U) { codepoint &= 0x0FU; remaining = 2; }
        else { assert((codepoint & 0xF8U) == 0xF0U); codepoint &= 0x07U; remaining = 3; }
        while(remaining--) {
            assert((*text & 0xC0U) == 0x80U);
            codepoint = (codepoint << 6U) | (*text++ & 0x3FU);
        }
        lv_font_glyph_dsc_t glyph = {0};
        int found = lv_font_get_glyph_dsc(font, &glyph, codepoint, 0);
        if(!found || glyph.is_placeholder)
            fprintf(stderr, "Missing authentication status glyph U+%04X\n", (unsigned)codepoint);
        assert(found && !glyph.is_placeholder);
    }
}
static const char *status_text(void)
{
    ui_test_auth_state_t state = ui_test_auth_state();
    assert(state.status && lv_obj_is_valid(state.status));
    assert_status_glyphs(state.status);
    return lv_label_get_text(state.status);
}
static void set_password(const char *password)
{
    ui_test_auth_state_t state = ui_test_auth_state();
    assert(state.textarea && lv_obj_is_valid(state.textarea));
    lv_textarea_set_text(state.textarea, password);
}
static void assert_keyboard_state(lv_obj_t *keyboard, lv_obj_t *textarea, int busy)
{
    assert(keyboard && textarea);
    assert(lv_obj_has_state(textarea, LV_STATE_DISABLED) == (bool)busy);
    unsigned cancel_count = 0, submit_count = 0;
    for(uint32_t i = 0;; ++i) {
        const char *text = lv_buttonmatrix_get_button_text(keyboard, i);
        if(text == NULL) break;
        int disabled = lv_buttonmatrix_has_button_ctrl(keyboard, i, LV_BUTTONMATRIX_CTRL_DISABLED);
        if(strcmp(text, LV_SYMBOL_CLOSE) == 0 || strcmp(text, LV_SYMBOL_KEYBOARD) == 0) {
            ++cancel_count; assert(!disabled);
        } else if(strcmp(text, LV_SYMBOL_OK) == 0) {
            ++submit_count; assert(disabled == busy);
        } else if(busy) assert(disabled);
    }
    assert(cancel_count > 0 && submit_count > 0);
}
static void assert_keyboard_busy(int busy)
{
    ui_test_auth_state_t state = ui_test_auth_state();
    assert_keyboard_state(state.keyboard, state.textarea, busy);
}
static lv_obj_t *find_object(lv_obj_t *object, const lv_obj_class_t *class_p, const char *label)
{
    if(lv_obj_check_type(object, class_p) && (!label || !strcmp(lv_label_get_text(object), label)))
        return object;
    for(uint32_t i = 0; i < lv_obj_get_child_count(object); ++i) {
        lv_obj_t *found = find_object(lv_obj_get_child(object, i), class_p, label);
        if(found) return found;
    }
    return NULL;
}
static lv_obj_t *input_button(size_t language, int cancel)
{
    static const char *cancel_text[] = {"取消", "Cancel", "Cancelar"};
    static const char *confirm_text[] = {"确认", "Confirm", "Confirmar"};
    lv_obj_t *overlay = ui_test_operations_state().input_overlay;
    assert(overlay);
    lv_obj_t *label = find_object(overlay, &lv_label_class,
        cancel ? cancel_text[language] : confirm_text[language]);
    assert(label);
    lv_obj_t *button = lv_obj_get_parent(label);
    assert(lv_obj_check_type(button, &lv_button_class));
    return button;
}
static void assert_input_busy(size_t language, int busy)
{
    ui_test_operations_state_t state = ui_test_operations_state();
    assert(state.input_overlay && state.input_textarea);
    lv_obj_t *keyboard = find_object(state.input_overlay, &lv_keyboard_class, NULL);
    assert_keyboard_state(keyboard, state.input_textarea, busy);
    assert(lv_obj_has_state(input_button(language, 0), LV_STATE_DISABLED) == (bool)busy);
    assert(!lv_obj_has_state(input_button(language, 1), LV_STATE_DISABLED));
    assert(lv_textarea_get_text(state.input_textarea)[0] == '\0');
}

static void capture_status(const char *language, const char *phase, lv_obj_t *status)
{
    assert(!mkdir("build/architecture-refactor", 0700) || errno == EEXIST);
    assert(!mkdir("build/architecture-refactor/auth-ui", 0700) || errno == EEXIST);
    pump(40); lv_refr_now(NULL);
    assert(status && lv_obj_is_valid(status));
    assert_status_glyphs(status);
    lv_draw_buf_t *image = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_RGB888);
    assert(image && image->header.w == 1024 && image->header.h == 600);
    char path[256];
    snprintf(path, sizeof(path), "%s/auth-%s-%s.ppm", capture_directory, language, phase);
    FILE *stream = fopen(path, "wb"); assert(stream);
    fprintf(stream, "P6\n1024 600\n255\n");
    for(unsigned y = 0; y < 600; ++y) for(unsigned x = 0; x < 1024; ++x) {
        uint8_t *pixel = image->data + (size_t)y * image->header.stride + x * 3;
        uint8_t rgb[] = {pixel[2], pixel[1], pixel[0]};
        assert(fwrite(rgb, 1, 3, stream) == 3);
    }
    assert(!fclose(stream)); lv_draw_buf_destroy(image);
    snprintf(path, sizeof(path), "%s/auth-%s-%s.json", capture_directory, language, phase);
    assert(!ui_simulator_write_report(path));
    stream = fopen(path, "r"); assert(stream);
    char line[8192];
    while(fgets(line, sizeof(line), stream)) {
        for(size_t i = 0; i < 4; ++i) assert(strstr(line, passwords[i]) == NULL);
        for(size_t i = 0; i < 3; ++i) assert(strstr(line, new_passwords[i]) == NULL);
    }
    assert(!fclose(stream));
}
static void capture(const char *language, const char *phase)
{
    capture_status(language, phase, ui_test_auth_state().status);
}
static void capture_input(const char *language, const char *phase, ui_feedback_message_t message)
{
    lv_obj_t *overlay = ui_test_operations_state().input_overlay;
    assert(overlay);
    lv_obj_t *status = find_object(overlay, &lv_label_class, ui_feedback_text(message));
    capture_status(language, phase, status);
}

static void open_advanced(void)
{
    assert(!ui_show_screen(WASH_CATALOG_ADVANCED_SETTINGS_UUID));
    assert(ui_operations_access_visible());
}
static void finish_auth(void)
{
    assert(wash_auth_worker_test_wait_ready(auth_worker(), 5000));
    ui_operations_poll();
    pump(30);
    assert(!ui_test_auth_state().busy);
}
static void advance_retry(void)
{
    clock_offset += ui_test_auth_state().retry_ms + 1U;
    pump(40);
    assert(!ui_test_auth_state().retry_ms);
}

static void save_remote_password(const char *password)
{
    wash_app_t *app = ui_test_driver_app();
    uint64_t ticket = 0;
    assert(!wash_app_submit_password(app, password, 0, 1, &ticket));
    wash_app_save_result_t result = {0};
    uint32_t deadline = monotonic_ms() + 5000U;
    int complete;
    do {
        /* Publish the commit without first giving the UI a polling turn. */
        wash_app_poll(app);
        complete = wash_app_take_save_result(app, ticket, &result);
        if(complete == 1) break;
        struct timespec delay = {0, 5000000L}; nanosleep(&delay, NULL);
    } while((int32_t)(monotonic_ms() - deadline) < 0);
    assert(complete == 1 && !result.error);
}

static void remote_password_sync(void)
{
    assert(!ui_set_access_level(0));
    show_access_prompt(NULL, 1, 0, NULL);
    wash_auth_worker_test_block(auth_worker(), 1);
    set_password(passwords[0]); ui_test_submit_access();
    assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
    save_remote_password(new_passwords[0]);
    wash_auth_worker_test_block(auth_worker(), 0); finish_auth();
    assert(ui_operations_access_visible() && !ui_operations_access_level());

    set_password(new_passwords[0]); ui_test_submit_access(); finish_auth();
    assert(ui_operations_access_level() == 1);
    assert(!ui_set_access_level(0));
    show_access_prompt(NULL, 1, 0, NULL);
    set_password(passwords[0]); ui_test_submit_access(); finish_auth();
    assert(!ui_operations_access_level());
    ui_test_cancel_access();

    assert(!ui_set_access_level(0));
    save_remote_password(passwords[0]);
    show_access_prompt(NULL, 1, 0, NULL);
    set_password(passwords[0]); ui_test_submit_access(); finish_auth();
    assert(ui_operations_access_level() == 1);
    assert(!ui_set_access_level(0));
    puts("remote password: new login succeeds, old login and in-flight result are rejected");
}

static void slow_cancel_and_reopen(void)
{
    assert(!ui_set_access_level(0));
    assert(!ui_show_initial_screen("home"));
    open_advanced();
    wash_auth_worker_test_block(auth_worker(), 1);
    set_password(passwords[3]);
    uint32_t start = monotonic_ms();
    ui_test_submit_access();
    assert(monotonic_ms() - start < 250);
    assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
    ui_test_auth_state_t submitted = ui_test_auth_state();
    assert(submitted.busy && submitted.request_id);
    ui_test_submit_access(); ui_test_submit_access();
    assert(ui_test_auth_state().request_id == submitted.request_id);
    unsigned before = heartbeat_count;
    /* The first full software-rendered frame may exceed a short pump window;
     * require several event-loop turns, not a desktop rendering benchmark. */
    for(unsigned i = 0; i < 4; ++i) pump(30);
    assert(heartbeat_count > before + 2);
    assert_keyboard_busy(1);
    start = monotonic_ms();
    ui_test_cancel_access();
    assert(monotonic_ms() - start < 250 && !ui_operations_access_visible());
    open_advanced();
    assert(ui_test_auth_state().busy);
    ui_test_submit_access();
    assert(ui_test_auth_state().request_id == submitted.request_id);
    wash_auth_worker_test_block(auth_worker(), 0);
    finish_auth();
    assert(ui_operations_access_visible() && ui_operations_access_level() == 0);
    assert(ui_navigation_current_model() == ui_navigation_find(UI_POLICY_HOME_UUID));
    assert_keyboard_busy(0);
    ui_test_cancel_access();

    open_advanced();
    wash_auth_worker_test_block(auth_worker(), 1);
    set_password(passwords[3]); ui_test_submit_access();
    assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
    assert(!ui_show_screen(UI_POLICY_WELCOME_UUID));
    assert(!ui_operations_access_visible());
    wash_auth_worker_test_block(auth_worker(), 0);
    finish_auth();
    assert(ui_operations_access_level() == 0);
    assert(ui_navigation_current_model() == ui_navigation_find(UI_POLICY_WELCOME_UUID));
}

static void translated_states_and_countdown(void)
{
    for(size_t language = 0; language < 3; ++language) {
        assert(!ui_show_initial_screen("home"));
        assert(!ui_set_language(languages[language]));
        assert(!ui_set_access_level(0));
        open_advanced();
        assert(strstr(status_text(), ready[language]));
        capture(languages[language], "ready");
        wash_auth_worker_test_block(auth_worker(), 1);
        set_password(passwords[1]); /* Correct password, insufficient level. */
        ui_test_submit_access();
        assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
        assert(strstr(status_text(), verifying[language]));
        assert_keyboard_busy(1);
        capture(languages[language], "verifying");
        wash_auth_worker_test_block(auth_worker(), 0);
        finish_auth();
        assert(ui_operations_access_level() == 0 && ui_operations_access_visible());
        assert(ui_test_auth_state().retry_ms > 0);
        assert(strstr(status_text(), denied[language]));
        capture(languages[language], "denied");
        assert_keyboard_busy(1);
        advance_retry();
        assert_keyboard_busy(0);
        assert(strstr(status_text(), ready[language]));

        /* A second failed attempt produces a visible 2 -> 1 second update
         * without any button event. Closing/reopening preserves the delay. */
        set_password("99999999"); ui_test_submit_access(); finish_auth();
        uint32_t retry = ui_test_auth_state().retry_ms;
        assert(retry > 1000 && retry <= 2000);
        assert(strstr(status_text(), "2 s"));
        ui_test_cancel_access(); open_advanced();
        assert(ui_test_auth_state().retry_ms > 0);
        clock_offset += retry - 900U;
        pump(40);
        assert(strstr(status_text(), "1 s"));
        advance_retry();
        set_password(passwords[3]); ui_test_submit_access(); finish_auth();
        assert(!ui_operations_access_visible() && ui_operations_access_level() == 4);
        assert(ui_navigation_current_model() == ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID));
    }
    clock_offset += WASH_AUTH_SESSION_MS + 1U;
    assert(ui_operations_access_level() == 0);
    open_advanced();
    assert(ui_operations_access_visible());
    ui_test_cancel_access();
}

static void password_save_blocks_login(void)
{
    static const char *saving[] = {"正在保存", "Saving", "Guardando"};
    const ui_generated_widget_t *input = NULL;
    for(size_t i = 0; i < ui_generated_screen_count; ++i)
        for(size_t j = 0; j < ui_generated_screens[i].widget_count; ++j)
            if(ui_generated_screens[i].widgets[j].input_kind == UI_INPUT_LOCK_PASSWORD)
                input = &ui_generated_screens[i].widgets[j];
    assert(input);
    for(size_t language = 0; language < 3; ++language) {
        assert(!ui_set_language(languages[language]) && !ui_set_access_level(2));
        assert(!ui_show_screen("parameters"));
        show_native_input(input, NULL);
        ui_test_operations_state_t before = ui_test_operations_state();
        assert(before.input_textarea);
        lv_textarea_set_text(before.input_textarea, new_passwords[language]);
        wash_storage_test_random_fail(ui_test_driver_storage(), 1);
        wash_storage_test_block(ui_test_driver_storage(), 1);
        ui_test_submit_input();
        assert(ui_test_operations_state().password_save_id);
        assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
        assert_input_busy(language, 1);
        capture_input(languages[language], "password-saving", UI_FEEDBACK_MSG_SAVING);
        uint64_t submitted = ui_test_operations_state().password_save_id;
        ui_test_submit_input();
        assert(ui_test_operations_state().password_save_id == submitted);
        wash_storage_test_block(ui_test_driver_storage(), 0);
        for(unsigned i = 0; i < 1000 && ui_test_operations_state().password_save_id; ++i) pump(10);
        assert(!ui_test_operations_state().password_save_id);
        assert(ui_test_operations_state().input_overlay == before.input_overlay);
        assert_input_busy(language, 0);
        capture_input(languages[language], "password-save-failed", UI_FEEDBACK_MSG_SAVE_FAILED);
        wash_storage_test_random_fail(ui_test_driver_storage(), 0);
        lv_textarea_set_text(before.input_textarea, new_passwords[language]);
        wash_storage_test_block(ui_test_driver_storage(), 1);
        ui_test_submit_input();
        assert(ui_test_operations_state().password_save_id);
        assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
        assert_input_busy(language, 1);
        lv_obj_send_event(input_button(language, 1), LV_EVENT_CLICKED, NULL);
        assert(!ui_test_operations_state().input_overlay);
        assert(!ui_set_access_level(0));
        open_advanced();
        assert(strstr(status_text(), saving[language]));
        set_password(passwords[3]); ui_test_submit_access();
        assert(!ui_test_auth_state().busy && !ui_operations_access_level());
        assert_keyboard_busy(1);
        capture(languages[language], "saving");
        wash_storage_test_block(ui_test_driver_storage(), 0);
        for(unsigned i = 0; i < 1000 && ui_test_operations_state().password_save_id; ++i) pump(10);
        assert(!ui_test_operations_state().password_save_id);
        assert_keyboard_busy(0);
        set_password(passwords[3]); ui_test_submit_access(); finish_auth();
        assert(ui_operations_access_level() == 4 && !ui_operations_access_visible());
    }
}

static void service_errors(void)
{
    assert(!ui_set_language("en") && !ui_set_access_level(0));
    open_advanced();
    wash_auth_worker_test_fail(auth_worker(), EIO);
    set_password(passwords[3]); ui_test_submit_access(); finish_auth();
    assert(ui_operations_access_visible() && !ui_operations_access_level());
    assert(!ui_test_auth_state().retry_ms);
    assert(!strcmp(status_text(), ui_feedback_text(UI_FEEDBACK_MSG_AUTH_UNAVAILABLE)));
    assert_keyboard_busy(0);
    wash_auth_worker_test_fail(auth_worker(), 0);
    ui_test_cancel_access();
}

static void navigation_login_intents(void)
{
    const ui_generated_screen_t *home = ui_navigation_find(UI_POLICY_HOME_UUID);
    const ui_generated_screen_t *parameters = ui_navigation_find(WASH_CATALOG_PARAMETER_SETTINGS_UUID);
    const ui_generated_screen_t *welcome = ui_navigation_find(UI_POLICY_WELCOME_UUID);
    for(unsigned scenario = 0; scenario < 3; ++scenario) {
        assert(!ui_set_access_level(4));
        assert(ui_navigation_legacy_result(ui_navigation_home()) == MB_OK); pump(150);
        assert(!ui_show_screen(parameters->uuid)); pump(150);
        assert(!ui_show_screen(welcome->uuid)); pump(150);
        assert(!ui_set_access_level(0));
        uint64_t generation = ui_navigation_generation();
        ui_navigation_result_t pending = ui_navigation_back();
        assert(pending.status == UI_NAVIGATION_AUTH_PENDING && pending.request_id);
        assert(ui_navigation_back().request_id == pending.request_id);
        assert(ui_navigation_current_model() == welcome && ui_navigation_generation() == generation);
        if(scenario == 0) {
            lv_obj_t *prompt = ui_test_auth_state().overlay;
            ui_navigation_result_t conflicting = ui_navigation_load(ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID));
            assert(conflicting.status == UI_NAVIGATION_ERROR && conflicting.error == MB_ERR_BUSY);
            ui_test_navigation_fail_subscription(MB_ERR_INTERNAL);
            assert(ui_navigation_home().status == UI_NAVIGATION_ERROR);
            ui_test_navigation_fail_subscription(MB_OK);
            assert(ui_test_auth_state().overlay == prompt && lv_obj_is_valid(prompt));
            assert(ui_navigation_generation() == generation && ui_navigation_current_model() == welcome);
            set_password(passwords[3]); ui_test_submit_access(); finish_auth();
            assert(ui_navigation_current_model() == parameters && !ui_operations_access_visible());
            assert(ui_navigation_generation() == generation + 1);
            assert(ui_navigation_resume(pending.request_id).error == MB_ERR_STALE);
            assert(ui_navigation_legacy_result(ui_navigation_back()) == MB_OK); pump(150);
            assert(ui_navigation_current_model() == home); /* Resumed Back must not push Welcome. */
        } else {
            wash_auth_worker_test_block(auth_worker(), 1);
            set_password(passwords[3]); ui_test_submit_access();
            assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
            if(scenario == 1) ui_test_cancel_access();
            else assert(ui_navigation_home().status == UI_NAVIGATION_DONE);
            assert(!ui_operations_access_visible());
            assert(ui_navigation_resume(pending.request_id).error == MB_ERR_STALE);
            wash_auth_worker_test_block(auth_worker(), 0);
            finish_auth();
            assert(!ui_operations_access_level());
            assert(ui_navigation_current_model() == (scenario == 1 ? welcome : home));
            if(scenario == 1) {
                assert(ui_navigation_generation() == generation);
                assert(!ui_set_access_level(4));
                assert(ui_navigation_back().status == UI_NAVIGATION_DONE); pump(150);
                assert(ui_navigation_current_model() == parameters); /* Cancel did not consume history. */
            } else {
                assert(ui_navigation_back().status == UI_NAVIGATION_NOOP);
                assert(ui_navigation_current_model() == home);
            }
        }
    }
    assert(!ui_set_access_level(4));
    assert(ui_navigation_legacy_result(ui_navigation_home()) == MB_OK); pump(150);
    assert(!ui_show_screen(welcome->uuid)); pump(150);
    assert(!ui_set_access_level(0));
    ui_navigation_result_t pending = ui_navigation_load_clearing_history(
        ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID));
    assert(pending.status == UI_NAVIGATION_AUTH_PENDING);
    set_password(passwords[3]); ui_test_submit_access(); finish_auth();
    assert(ui_navigation_current_model() == ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID));
    assert(ui_navigation_back().status == UI_NAVIGATION_DONE); pump(150);
    assert(ui_navigation_current_model() == home);
    puts("real authentication resumes Back/clear intent; cancel and Home discard stale grants");
}

static const ui_generated_widget_t *password_widget(void)
{
    for(size_t i = 0; i < ui_generated_screen_count; ++i)
        for(size_t j = 0; j < ui_generated_screens[i].widget_count; ++j)
            if(ui_generated_screens[i].widgets[j].input_kind == UI_INPUT_LOCK_PASSWORD)
                return &ui_generated_screens[i].widgets[j];
    assert(0); return NULL;
}

static const ui_generated_widget_t *numeric_widget(const ui_generated_screen_t *screen, int point)
{
    for(size_t i = 0; i < screen->widget_count; ++i) {
        const ui_generated_widget_t *widget = &screen->widgets[i];
        if(widget->input_kind == UI_INPUT_NUMERIC && widget->write_point_id == point) return widget;
    }
    assert(0); return NULL;
}
static uint64_t trace_cursor(mb_client_t *client)
{
    uint64_t cursor = 0;
    assert(mb_client_mock_trace_cursor(client, &cursor) == MB_OK); return cursor;
}
static unsigned writes_since(mb_client_t *client, uint64_t cursor, int point_id)
{
    mb_mock_transaction_t trace[1024]; size_t count = 0; unsigned writes = 0;
    const mb_point_desc_t *point = mb_point_by_id(point_id); assert(point);
    assert(mb_client_mock_trace_copy_after(client, cursor, trace, 1024, &count) == MB_OK);
    assert(count < 1024);
    for(size_t i = 0; i < count; ++i)
        if(trace[i].fc == point->write_fc && trace[i].pdu_addr == point->pdu_offset) ++writes;
    return writes;
}
static void open_numeric(const ui_generated_screen_t *source, const ui_generated_widget_t *widget,
                         const char *value)
{
    close_native_input(); close_access_prompt();
    assert(!ui_set_access_level(4));
    assert(!ui_show_screen(source->uuid)); pump(150);
    show_native_input(widget, mb_point_by_id(widget->write_point_id));
    assert(ui_test_operations_state().input_textarea);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, value);
}
static ui_test_input_intent_t expire_and_confirm_at(unsigned line)
{
    ui_test_expire_access(); assert(!ui_operations_access_level());
    ui_test_submit_input();
    ui_test_input_intent_t intent = ui_test_input_intent();
    if(!intent.token || !intent.operation_id || !intent.input_id) {
        ui_test_operations_state_t operations = ui_test_operations_state();
        ui_view_objects_t view = ui_input_view_objects(operations.input_view_id);
        fprintf(stderr, "Missing reauthentication intent from test line %u: local_save=%llu, password_save=%llu, write_pending=%d, status=%s\n",
            line, (unsigned long long)operations.local_save_id,
            (unsigned long long)operations.password_save_id, operations.write_pending,
            view.status ? lv_label_get_text(view.status) : "no input view");
    }
    assert(intent.token && intent.operation_id && intent.input_id);
    assert(ui_operations_access_visible());
    ui_view_objects_t view = ui_input_view_objects(intent.input_id);
    assert_keyboard_state(view.keyboard, view.textarea, 1);
    assert(lv_obj_has_state(view.submit, LV_STATE_DISABLED));
    assert(!lv_obj_has_state(view.cancel, LV_STATE_DISABLED));
    ui_test_submit_input(); ui_test_submit_input();
    assert(ui_test_input_intent().token == intent.token);
    assert(ui_test_input_intent().operation_id == intent.operation_id);
    return intent;
}
#define expire_and_confirm() expire_and_confirm_at(__LINE__)
static void wait_ui_write(mb_worker_t *worker)
{
    assert(mb_worker_wait_idle(worker, 1000) == MB_OK);
    for(unsigned i = 0; i < 100 && ui_test_operations_state().write_pending; ++i) pump(10);
    assert(!ui_test_operations_state().write_pending);
}

static void input_resume_numeric(mb_worker_t *worker)
{
    const ui_generated_screen_t *advanced = ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID);
    const ui_generated_widget_t *month = numeric_widget(advanced, MB_HR_29);
    mb_client_t *client = mb_worker_client(worker);
    open_numeric(advanced, month, "5");
    uint64_t cursor = trace_cursor(client);
    ui_test_input_intent_t intent = expire_and_confirm();
    assert(intent.value == 5 && !writes_since(client, cursor, MB_HR_29));
    assert(!strcmp(ui_input_view_text(intent.input_id), "5"));
    assert(strstr(status_text(), "4"));
    set_password(passwords[1]); ui_test_submit_access(); finish_auth();
    assert(!ui_operations_access_level() && ui_test_input_intent().token == intent.token);
    assert(!writes_since(client, cursor, MB_HR_29));
    assert(strstr(status_text(), denied[1])); advance_retry();
    wash_auth_worker_test_block(auth_worker(), 1);
    set_password(passwords[3]); ui_test_submit_access();
    assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
    uint64_t request = ui_test_auth_state().request_id;
    ui_test_submit_access(); assert(ui_test_auth_state().request_id == request);
    /* Even a programmatic edit cannot change the accepted frozen value. */
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "6");
    wash_auth_worker_test_block(auth_worker(), 0); finish_auth(); wait_ui_write(worker);
    assert(!ui_test_input_intent().token && !ui_operations_input_visible());
    assert(writes_since(client, cursor, MB_HR_29) == 1);
    mb_write_audit_t audit = {0}; mb_request_result_t result = {0};
    assert(mb_worker_last_write_audit(worker, &audit) == MB_OK && audit.valid);
    assert(audit.point_id == MB_HR_29 && audit.new_value == 5 && audit.result == MB_OK);
    assert(mb_worker_query_request(worker, audit.request_id, NULL, &result) == MB_OK);
    assert(result.origin.operation_id == intent.operation_id);
    ui_test_submit_input(); pump(30); assert(writes_since(client, cursor, MB_HR_29) == 1);
    puts("expired numeric save resumes frozen value once with original operation ID");
}

static void input_resume_cancelled(mb_worker_t *worker)
{
    const ui_generated_screen_t *advanced = ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID);
    const ui_generated_widget_t *month = numeric_widget(advanced, MB_HR_29);
    mb_client_t *client = mb_worker_client(worker);
    for(unsigned scenario = 0; scenario < 4; ++scenario) {
        open_numeric(advanced, month, "5");
        uint64_t cursor = trace_cursor(client);
        ui_test_input_intent_t intent = expire_and_confirm();
        wash_auth_worker_test_block(auth_worker(), 1);
        set_password(passwords[3]); ui_test_submit_access();
        assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
        if(scenario == 0) {
            ui_test_cancel_access();
            assert(!strcmp(ui_input_view_text(intent.input_id), "5"));
            ui_view_objects_t view = ui_input_view_objects(intent.input_id);
            assert_keyboard_state(view.keyboard, view.textarea, 0);
        } else if(scenario == 1) {
            close_native_input();
            /* Replace both input and prompt while the previous hash is running. */
            assert(!ui_set_access_level(4)); show_native_input(month, mb_point_by_id(MB_HR_29));
            assert(ui_test_operations_state().input_view_id > intent.input_id);
            lv_textarea_set_text(ui_test_operations_state().input_textarea, "7");
            (void)expire_and_confirm();
        } else if(scenario == 2) {
            assert(ui_navigation_home().status == UI_NAVIGATION_DONE);
            assert(!ui_operations_input_visible());
        } else {
            /* Parent/view deletion bypasses controller cancellation. Poll must
             * reject that context before an old success grants any level. */
            ui_input_view_close(intent.input_id);
        }
        wash_auth_worker_test_block(auth_worker(), 0); finish_auth(); pump(30);
        assert(ui_operations_access_level() == 0 && !writes_since(client, cursor, MB_HR_29));
        if(scenario == 1) {
            assert(ui_operations_access_visible());
            assert(!strcmp(ui_input_view_text(ui_test_operations_state().input_view_id), "7"));
        } else assert(!ui_test_input_intent().token && !ui_operations_access_visible());
        close_native_input(); close_access_prompt(); pump(30);
    }
    puts("cancel, replacement, navigation and direct view deletion discard stale input grants");
}

static void input_resume_conditions(mb_worker_t *worker)
{
    const ui_generated_screen_t *advanced = ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID);
    ui_generated_widget_t guarded = *numeric_widget(advanced, MB_HR_29);
    /* Excluded pages owned the old LW fixture. RW cannot be assigned outside
     * preview, so use another remaining local equality that is not a live input. */
    size_t preferred = ui_generated_condition_count;
    size_t fallback = ui_generated_condition_count;
    for(size_t i = 0; i < ui_generated_condition_count; ++i) {
        const ui_generated_condition_t *c = &ui_generated_conditions[i];
        int live_input = 0;
        if(c->source != UI_CONDITION_SOURCE_LOCAL ||
           c->register_id == UI_LOCAL_REGISTER_RW ||
           c->comparator_a != UI_CONDITION_EQUAL ||
           c->comparator_b != UI_CONDITION_NONE) continue;
        for(size_t s = 0; s < ui_generated_screen_count && !live_input; ++s) {
            for(size_t w = 0; w < ui_generated_screens[s].widget_count; ++w) {
                const ui_generated_widget_t *widget = &ui_generated_screens[s].widgets[w];
                if(widget->input_kind != UI_INPUT_NONE &&
                   widget->input_register_id == c->register_id &&
                   widget->input_address == c->address) live_input = 1;
            }
        }
        if(fallback == ui_generated_condition_count) fallback = i;
        if(live_input) continue;
        if(c->register_id == UI_LOCAL_REGISTER_LW) { preferred = i; break; }
        if(preferred == ui_generated_condition_count) preferred = i;
    }
    size_t index = preferred < ui_generated_condition_count ? preferred : fallback;
    assert(index < ui_generated_condition_count);
    const ui_generated_condition_t *condition = &ui_generated_conditions[index];
    uint32_t previous_condition = 0;
    int had_condition = ui_local_state_get(condition->register_id, condition->address,
                                           &previous_condition) == 0;
    if(!had_condition) previous_condition = 0;
    guarded.display_condition_count = 0; guarded.operate_condition_start = (uint16_t)index;
    guarded.operate_condition_count = 1;
    assert(!ui_test_bind_widget_source(&guarded, advanced));
    open_numeric(advanced, numeric_widget(advanced, MB_HR_29), "5"); close_native_input();
    assert(!ui_local_state_set(condition->register_id, condition->address, condition->expected_a));
    show_native_input(&guarded, mb_point_by_id(MB_HR_29));
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "5");
    uint64_t cursor = trace_cursor(mb_worker_client(worker));
    ui_test_input_intent_t intent = expire_and_confirm();
    wash_auth_worker_test_block(auth_worker(), 1);
    set_password(passwords[3]); ui_test_submit_access();
    assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
    assert(!ui_local_state_set(condition->register_id, condition->address, condition->expected_a + 1));
    wash_auth_worker_test_block(auth_worker(), 0); finish_auth();
    assert(!ui_test_input_intent().token && ui_operations_access_level() == 4);
    assert(!writes_since(mb_worker_client(worker), cursor, MB_HR_29));
    ui_view_objects_t view = ui_input_view_objects(intent.input_id);
    assert(!strcmp(lv_label_get_text(view.status), ui_feedback_text(UI_FEEDBACK_MSG_CONDITION)));
    assert_keyboard_state(view.keyboard, view.textarea, 0);
    close_native_input(); assert(!ui_test_bind_widget_source(NULL, NULL));
    assert(!ui_local_state_set(condition->register_id, condition->address, previous_condition));
    puts("conditions are checked again after login before the frozen numeric write");
}

static void wait_local_save(void)
{
    uint32_t started = monotonic_ms();
    ui_test_operations_state_t operations;
    do {
        pump(10);
        operations = ui_test_operations_state();
        if(!wash_app_save_busy(ui_test_driver_app()) && !operations.local_save_id &&
           !operations.password_save_id && !operations.write_pending) return;
    } while((uint32_t)(monotonic_ms() - started) < 4000U);
    fprintf(stderr, "Previous UI save did not finish before the next authentication case\n");
    assert(0);
}

static void input_resume_local_and_password(void)
{
    const ui_generated_screen_t *parameters = ui_navigation_find(WASH_CATALOG_PARAMETER_SETTINGS_UUID);
    const ui_generated_widget_t *local = NULL; const ui_generated_screen_t *owner = NULL;
    for(size_t i = 0; i < ui_generated_screen_count; ++i)
        for(size_t j = 0; j < ui_generated_screens[i].widget_count; ++j) {
            const ui_generated_widget_t *w = &ui_generated_screens[i].widgets[j];
            if(w->input_kind == UI_INPUT_NUMERIC && w->input_register_id == UI_LOCAL_REGISTER_RW)
                { local = w; owner = &ui_generated_screens[i]; }
        }
    assert(local && owner);
    /* Add an input-level permission to a real catalog-backed control. The
     * source and operation identity stay those of the actual Factory page. */
    ui_generated_widget_t guarded = *local;
    guarded.controls_user_level = 1; guarded.required_level = 2;
    assert(!ui_test_bind_widget_source(&guarded, owner));
    open_numeric(owner, &guarded, "7");
    ui_test_input_intent_t intent = expire_and_confirm(); assert(intent.value == 7);
    wash_storage_test_block(ui_test_driver_storage(), 1);
    set_password(passwords[1]); ui_test_submit_access(); finish_auth();
    assert(ui_operations_access_level() == 2 && !ui_test_input_intent().token);
    uint64_t version = wash_app_settings_version(ui_test_driver_app());
    assert(wash_app_save_busy(ui_test_driver_app()));
    assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
    ui_test_submit_input(); assert(wash_app_save_busy(ui_test_driver_app()));
    assert(wash_app_settings_version(ui_test_driver_app()) == version);
    wash_storage_test_block(ui_test_driver_storage(), 0);
    /* Publication can precede the business/UI result being consumed. The next
     * input must start after the owning UI has finished the accepted save. */
    wait_local_save();
    uint32_t value = 0;
    assert(!ui_local_state_get(local->input_register_id, local->input_address, &value) && value == 7);
    assert(wash_app_settings_version(ui_test_driver_app()) == version + 1);
    close_native_input(); assert(!ui_test_bind_widget_source(NULL, NULL));

    open_numeric(owner, local, "8"); ui_test_expire_access(); ui_test_submit_input();
    assert(!ui_operations_access_visible() && !ui_test_input_intent().token);
    wait_local_save();
    assert(!ui_local_state_get(local->input_register_id, local->input_address, &value) && value == 8);
    close_native_input();

    assert(!ui_set_access_level(2) && !ui_show_screen(parameters->uuid)); pump(150);
    wait_local_save();
    show_native_input(password_widget(), NULL);
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "12345678");
    intent = expire_and_confirm();
    assert(!ui_input_view_text(intent.input_id)[0]);
    set_password(passwords[1]); ui_test_submit_access(); finish_auth();
    assert(!ui_test_operations_state().password_save_id && !ui_test_input_intent().token);
    assert(!ui_input_view_text(intent.input_id)[0]);
    assert_input_busy(1, 0); close_native_input();
    puts("RW continuation is single-submit; public RW rules stay public; password reauthentication requires retyping");
}

static void input_resume_page_and_release(mb_worker_t *worker)
{
    const ui_generated_screen_t *advanced = ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID);
    const ui_generated_widget_t *month = numeric_widget(advanced, MB_HR_29);
    const ui_generated_widget_t *reset = NULL;
    const ui_generated_screen_t *reset_owner = NULL;
    for(size_t i = 0; i < ui_generated_screen_count; ++i)
        for(size_t j = 0; j < ui_generated_screens[i].widget_count; ++j) {
            const ui_generated_widget_t *w = &ui_generated_screens[i].widgets[j];
            const ui_generated_control_action_t *a = generated_widget_reset_action(w);
            if(a && a->point_id == MB_COIL_65) { reset = w; reset_owner = &ui_generated_screens[i]; }
        }
    assert(reset);
    open_numeric(advanced, month, "5"); close_native_input(); ui_test_expire_access();
    activate_generated_widget(NULL, month);
    assert(ui_operations_access_visible() && !ui_operations_input_visible());
    ui_test_cancel_access();
    /* Leaving an expired protected page is still permitted. */
    assert(ui_navigation_home().status == UI_NAVIGATION_DONE);
    assert(!ui_operations_access_visible());

    assert(!ui_set_access_level(4) && !ui_show_screen(advanced->uuid)); pump(150);
    ui_generated_widget_t guarded = *reset;
    guarded.controls_user_level = 1; guarded.required_level = 4; guarded.auto_password_prompt = 1;
    assert(!ui_show_screen(reset_owner->uuid)); pump(150);
    assert(!ui_test_bind_widget_source(&guarded, reset_owner));
    ui_test_expire_access(); uint64_t cursor = trace_cursor(mb_worker_client(worker));
    assert(press_generated_reset(NULL, &guarded) != MB_OK);
    assert(ui_operations_access_visible());
    set_password(passwords[3]); ui_test_submit_access(); finish_auth();
    assert(!writes_since(mb_worker_client(worker), cursor, MB_COIL_65));
    assert(press_generated_reset(NULL, &guarded) == 1);
    assert(mb_worker_wait_idle(worker, 1000) == MB_OK);
    ui_test_expire_access(); assert(release_active_reset() == MB_OK); wait_ui_write(worker);
    assert(writes_since(mb_worker_client(worker), cursor, MB_COIL_65) == 2);
    assert(!ui_operations_access_visible());
    assert(!ui_test_bind_widget_source(NULL, NULL));
    puts("new business operations recheck source page; login never replays a physical press; accepted OFF bypasses expiry");
}

static void input_resume_popup_owner(void)
{
    const ui_generated_screen_t *advanced = ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID);
    const ui_generated_screen_t *parameters = ui_navigation_find(WASH_CATALOG_PARAMETER_SETTINGS_UUID);
    assert(!ui_set_access_level(4) && !ui_show_screen(advanced->uuid)); pump(150);
    assert(ui_navigation_open_popup(parameters).status == UI_NAVIGATION_DONE);
    assert(ui_navigation_top_popup_model() == parameters);
    assert(ui_navigation_model_for_screen(ui_navigation_base_screen()) == advanced);
    show_native_input(password_widget(), NULL);
    assert(ui_operations_input_visible());
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "12345678");
    ui_test_input_intent_t intent = expire_and_confirm(); assert(strstr(status_text(), "2"));
    set_password(passwords[1]); ui_test_submit_access(); finish_auth();
    assert(ui_operations_access_level() == 2 && ui_operations_input_visible());
    assert(!ui_input_view_text(intent.input_id)[0] && !ui_test_operations_state().password_save_id);
    assert(ui_navigation_top_popup_model() == parameters);
    close_native_input();
    assert(ui_navigation_close_popup().status == UI_NAVIGATION_DONE);
    puts("popup input uses its own source page level 2, without inheriting base page level 4");
}

static void input_resume_visuals(void)
{
    const ui_generated_screen_t *advanced = ui_navigation_find(WASH_CATALOG_ADVANCED_SETTINGS_UUID);
    const ui_generated_widget_t *month = numeric_widget(advanced, MB_HR_29);
    assert(!mkdir("build/architecture-round3", 0700) || errno == EEXIST);
    assert(!mkdir("build/architecture-round3/input-resume", 0700) || errno == EEXIST);
    capture_directory = "build/architecture-round3/input-resume";
    for(size_t language = 0; language < 3; ++language) {
        assert(!ui_set_language(languages[language]));
        open_numeric(advanced, month, "5");
        ui_test_input_intent_t intent = expire_and_confirm();
        wash_auth_worker_test_block(auth_worker(), 1);
        set_password(passwords[3]); ui_test_submit_access();
        assert(wash_auth_worker_test_wait_blocked(auth_worker(), 500));
        capture(languages[language], "resume-verifying");
        ui_test_cancel_access();
        assert(!strcmp(ui_input_view_text(intent.input_id), "5"));
        wash_auth_worker_test_block(auth_worker(), 0); finish_auth();
        capture_input(languages[language], "resume-cancelled", UI_FEEDBACK_MSG_SIGN_IN_REQUIRED);
        close_native_input();
    }
    assert(!ui_set_language("en"));
    capture_directory = "build/architecture-refactor/auth-ui";
}

static void expired_input_continuations(void)
{
    mb_worker_config_t config; mb_worker_config_defaults(&config); config.max_retries = 0;
    mb_worker_t *worker = NULL; assert(mb_worker_start(&worker, &config) == MB_OK);
    assert(ui_set_modbus_worker(worker) == MB_OK); assert(!ui_set_language("en"));
    input_resume_numeric(worker);
    input_resume_cancelled(worker);
    input_resume_conditions(worker);
    input_resume_local_and_password();
    input_resume_page_and_release(worker);
    input_resume_popup_owner();
    input_resume_visuals();
    assert(ui_set_modbus_worker(NULL) == MB_OK); mb_worker_stop(worker);
}

static void stale_window_events_and_results(void)
{
    assert(!ui_set_language("en") && !ui_set_access_level(0));
    open_advanced();
    ui_test_auth_state_t old_login = ui_test_auth_state();
    set_password(passwords[3]);
    ui_test_cancel_access();
    open_advanced();
    ui_test_auth_state_t login = ui_test_auth_state();
    assert(login.view_id > old_login.view_id);
    set_password("123");
    char status[192]; snprintf(status, sizeof(status), "%s", status_text());
    /* Async deletion has not run: these are real callbacks from the old keyboard. */
    assert(lv_obj_is_valid(old_login.keyboard));
    lv_obj_send_event(old_login.keyboard, LV_EVENT_READY, NULL);
    lv_obj_send_event(old_login.keyboard, LV_EVENT_CANCEL, NULL);
    ui_login_view_set_status(old_login.view_id, "stale result", 0xFFFFFF);
    ui_login_view_set_busy(old_login.view_id, 1);
    ui_login_view_clear_password(old_login.view_id);
    ui_login_view_close(old_login.view_id);
    assert(ui_test_auth_state().view_id == login.view_id && !ui_test_auth_state().busy);
    assert(!strcmp(ui_login_view_text(login.view_id), "123"));
    assert(!strcmp(status_text(), status));
    assert_keyboard_busy(0);
    ui_test_cancel_access(); pump(30);

    assert(!ui_set_access_level(4));
    assert(!ui_show_screen("parameters")); pump(150);
    const ui_generated_widget_t *widget = password_widget();
    show_native_input(widget, NULL);
    uint64_t old_id = ui_test_operations_state().input_view_id;
    ui_view_objects_t old = ui_input_view_objects(old_id);
    lv_textarea_set_text(old.textarea, "54321098");
    wash_storage_test_random_fail(ui_test_driver_storage(), 1);
    wash_storage_test_block(ui_test_driver_storage(), 1);
    ui_test_submit_input();
    assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
    uint64_t request = ui_test_operations_state().password_save_id;
    uint64_t generation = ui_navigation_generation();
    /* Same page and generation: the window ID alone distinguishes this result. */
    ui_input_view_close(old_id);
    show_native_input(widget, NULL);
    uint64_t current_id = ui_test_operations_state().input_view_id;
    ui_view_objects_t current = ui_input_view_objects(current_id);
    assert(current_id > old_id && ui_navigation_generation() == generation);
    lv_textarea_set_text(current.textarea, "321");
    snprintf(status, sizeof(status), "%s", lv_label_get_text(current.status));
    lv_obj_send_event(old.keyboard, LV_EVENT_READY, NULL);
    lv_obj_send_event(old.keyboard, LV_EVENT_CANCEL, NULL);
    lv_obj_send_event(old.submit, LV_EVENT_CLICKED, NULL);
    lv_obj_send_event(old.cancel, LV_EVENT_CLICKED, NULL);
    lv_obj_send_event(old.textarea, LV_EVENT_READY, NULL);
    ui_input_view_set_status(old_id, "stale result", 0xFFFFFF);
    ui_input_view_set_busy(old_id, 1, 0);
    ui_input_view_clear_secret(old_id);
    ui_input_view_close(old_id);
    assert(ui_test_operations_state().password_save_id == request);
    assert(ui_test_operations_state().input_view_id == current_id);
    assert(!strcmp(ui_input_view_text(current_id), "321"));
    assert(!strcmp(lv_label_get_text(current.status), status));
    wash_storage_test_block(ui_test_driver_storage(), 0);
    for(unsigned i = 0; i < 1000 && ui_test_operations_state().password_save_id; ++i) pump(10);
    assert(!ui_test_operations_state().password_save_id);
    assert(ui_test_operations_state().input_view_id == current_id);
    assert(ui_navigation_generation() == generation);
    assert(!strcmp(ui_input_view_text(current_id), "321"));
    assert(!strcmp(lv_label_get_text(current.status), status));
    assert_keyboard_state(current.keyboard, current.textarea, 0);
    wash_storage_test_random_fail(ui_test_driver_storage(), 0);
    close_native_input(); pump(30);
    puts("old login/input callbacks, stale IDs and same-page save results leave new windows unchanged");
}

static unsigned cleared_passwords;
static void assert_password_cleared(lv_event_t *event)
{
    lv_obj_t *textarea = lv_event_get_target_obj(event);
    assert(lv_textarea_get_text(textarea)[0] == '\0');
    ++cleared_passwords;
}
static void view_open_close_cycle(void)
{
    lv_obj_t *parent = lv_obj_create(lv_screen_active());
    uint64_t login = ui_login_view_open(parent, 4, NULL, NULL, NULL);
    assert(login);
    ui_view_objects_t login_objects = ui_login_view_objects(login);
    lv_textarea_set_text(login_objects.textarea, "87654321");
    lv_obj_add_event_cb(login_objects.textarea, assert_password_cleared, LV_EVENT_DELETE, NULL);
    lv_obj_delete(parent); /* Direct parent deletion must also erase the secret. */
    assert(!ui_login_view_visible(login));

    parent = lv_obj_create(lv_screen_active());
    ui_input_view_config_t config = {UI_INPUT_VIEW_PASSWORD, "Password", "", "Enter password", 0xA8F5FF, 8, 1};
    uint64_t input = ui_input_view_open(parent, &config, NULL, NULL, NULL);
    assert(input);
    ui_view_objects_t input_objects = ui_input_view_objects(input);
    lv_textarea_set_text(input_objects.textarea, "12345678");
    lv_obj_add_event_cb(input_objects.textarea, assert_password_cleared, LV_EVENT_DELETE, NULL);
    ui_input_view_close(input);
    lv_timer_handler(); /* Deliver the asynchronous close before releasing the parent. */
    lv_obj_delete(parent);
    assert(!ui_input_view_visible(input));
    ui_common_compact_bindings();
}
static void view_lifetime_stress(void)
{
    pump(100);
    for(unsigned i = 0; i < 8; ++i) view_open_close_cycle();
    lv_mem_monitor_t warm, after;
    lv_mem_monitor(&warm);
    for(unsigned i = 0; i < 32; ++i) view_open_close_cycle();
    lv_mem_monitor(&after);
    size_t warm_used = warm.total_size - warm.free_size;
    size_t after_used = after.total_size - after.free_size;
    assert(cleared_passwords == 80);
    assert(after_used <= warm_used + 256); /* Allow bounded timer/text cache variation. */
    printf("view lifetime: 40 cycles, secrets erased, LVGL heap %zu -> %zu bytes\n", warm_used, after_used);
}

static void fixture(void)
{
    assert(mkdtemp(fixture_directory));
    snprintf(fixture_database, sizeof(fixture_database), "%s/wash.db", fixture_directory);
    snprintf(fixture_passwords, sizeof(fixture_passwords), "%s/passwords", fixture_directory);
    int descriptor = open(fixture_passwords, O_WRONLY | O_CREAT | O_EXCL, 0600); assert(descriptor >= 0);
    FILE *stream = fdopen(descriptor, "w"); assert(stream);
    uint8_t salt[16] = {0}, hash[32];
    fprintf(stream, "THP1,%u,00000000000000000000000000000000\n", WASH_AUTH_MIN_ITERATIONS);
    for(unsigned i = 0; i < 4; ++i) {
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)passwords[i], strlen(passwords[i]),
            salt, sizeof(salt), WASH_AUTH_MIN_ITERATIONS, hash));
        fprintf(stream, "%u,", i + 1);
        for(size_t j = 0; j < sizeof(hash); ++j) fprintf(stream, "%02x", hash[j]);
        fputc('\n', stream);
    }
    ui_crypto_secure_zero(hash, sizeof(hash));
    assert(!fclose(stream));
    assert(!setenv("WASH_DATABASE_FILE", fixture_database, 1));
    assert(!setenv("WASH_PASSWORD_HASH_FILE", fixture_passwords, 1));
    assert(!setenv("WASH_LOCAL_STATE_FILE", "", 1));
    assert(!setenv("WASH_ALARM_HISTORY_FILE", "", 1));
}

static void remove_fixture(void)
{
    unlink(fixture_passwords); unlink(fixture_database);
    char path[272];
    snprintf(path, sizeof(path), "%s-wal", fixture_database); unlink(path);
    snprintf(path, sizeof(path), "%s-shm", fixture_database); unlink(path);
    assert(!rmdir(fixture_directory));
}

int main(int argc, char **argv)
{
    int no_worker = argc > 1 && strcmp(argv[1], "--no-auth") == 0;
    fixture();
    if(no_worker) wash_auth_worker_test_fail_start(EAGAIN);
    lv_init(); lv_tick_set_cb(ticks);
    lv_display_t *display = lv_display_create(1024, 600);
    static _Alignas(LV_DRAW_BUF_ALIGN) uint8_t pixels[1024 * 20 * 4];
    assert(display);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    assert(!ui_test_driver_start("test", 0));
    lv_timer_t *heartbeat_timer = lv_timer_create(heartbeat, 10, NULL); assert(heartbeat_timer);
    if(no_worker) {
        assert(!auth_worker());
        assert(!ui_set_language("en"));
        open_advanced(); set_password(passwords[3]); ui_test_submit_access();
        assert(!ui_test_auth_state().busy && !ui_operations_access_level());
        assert(!strcmp(status_text(), ui_feedback_text(UI_FEEDBACK_MSG_AUTH_UNAVAILABLE)));
        unsigned before = heartbeat_count;
        for(unsigned i = 0; i < 4; ++i) pump(30);
        assert(heartbeat_count > before);
        ui_test_cancel_access(); assert(!ui_operations_access_visible());
        assert(!ui_set_access_level(2) && !ui_show_screen("parameters")); pump(150);
        show_native_input(password_widget(), NULL);
        lv_textarea_set_text(ui_test_operations_state().input_textarea, "12345678");
        ui_test_input_intent_t intent = expire_and_confirm();
        set_password(passwords[1]); ui_test_submit_access();
        assert(!strcmp(status_text(), ui_feedback_text(UI_FEEDBACK_MSG_AUTH_UNAVAILABLE)));
        assert(!ui_input_view_text(intent.input_id)[0] && !ui_test_operations_state().password_save_id);
        ui_test_cancel_access();
        assert(!ui_test_input_intent().token); assert_input_busy(1, 0); close_native_input();
    } else if(argc > 1 && strcmp(argv[1], "--continuations") == 0) {
        expired_input_continuations();
    } else {
        remote_password_sync();
        slow_cancel_and_reopen();
        translated_states_and_countdown();
        password_save_blocks_login();
        service_errors();
        navigation_login_intents();
        stale_window_events_and_results();
        expired_input_continuations();
        view_lifetime_stress();
    }
    lv_timer_delete(heartbeat_timer);
    ui_test_driver_stop();
    lv_display_delete(display); lv_deinit();
    remove_fixture();
    puts(no_worker ? "authentication unavailable UI test passes" : "authentication interaction tests pass");
    return 0;
}
