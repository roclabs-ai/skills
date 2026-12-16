/* Controller tests use a real headless LVGL display and fake external hooks.
 * No UI internals, storage, worker, serial port or device are involved. */
#include "ui/ui_navigation.h"
#include "ui/ui_policy.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static unsigned render_count, release_count, input_close_count, enter_count, quit_count;
static int release_result, subscription_result, authorized = 1, fail_render;
static const ui_generated_screen_t *last_subscription;
static unsigned notices[2];
static lv_obj_t *current_input;

static lv_obj_t *render(const ui_generated_screen_t *model, lv_obj_t *parent,
                        uint16_t width, uint16_t height)
{
    assert(model != NULL);
    ++render_count;
    if(fail_render) return NULL;
    lv_obj_t *object = lv_obj_create(parent);
    if(parent != NULL) {
        assert(width > 0 && width <= 1024 && height > 0 && height <= 600);
        lv_obj_set_size(object, width, height);
    }
    return object;
}
static int release_pressed(void) { ++release_count; return release_result; }
static int subscribe(const ui_generated_screen_t *model)
{
    if(subscription_result == MB_OK) last_subscription = model;
    return subscription_result;
}
static void screen_event(const ui_generated_screen_t *model, ui_control_action_event_t event)
{
    assert(model != NULL);
    if(event == UI_ACTION_EVENT_SCREEN_ENTER) ++enter_count;
    else if(event == UI_ACTION_EVENT_SCREEN_QUIT) ++quit_count;
    else assert(0);
}
static void close_inputs(void)
{
    ++input_close_count;
    if(current_input) lv_obj_delete(current_input);
    current_input = NULL;
}
static uint64_t prompted_request;
static ui_navigation_auth_result_t authorize(const ui_generated_screen_t *model, int popup,
                                             uint64_t request_id)
{
    assert(model != NULL && (popup == 0 || popup == 1));
    if(!authorized) prompted_request = request_id;
    return (ui_navigation_auth_result_t){authorized ? UI_NAVIGATION_AUTH_ALLOW :
        UI_NAVIGATION_AUTH_PROMPTED, MB_OK};
}
static int completed(ui_navigation_result_t result)
{ return result.status == UI_NAVIGATION_DONE || result.status == UI_NAVIGATION_NOOP; }
static void notice(ui_navigation_notice_t kind) { assert(kind < 2); ++notices[kind]; }
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    (void)area; (void)pixels;
    lv_display_flush_ready(display);
}
static void pump(void)
{
    for(unsigned i = 0; i < 4; ++i) { lv_tick_inc(40); lv_timer_handler(); }
}

static int listed(const char *text, const char *const *values, size_t count)
{
    for(size_t i = 0; i < count; ++i) if(strcmp(text, values[i]) == 0) return 1;
    return 0;
}

static void policy_scope(void)
{
    /* Network settings and user management have native pages. Other replacements
     * and the existing access levels retain their product policy. */
    static const char *const replaced[] = {
        "修改密码", "删除用户权限", "新增用户权限", "权限设置",
        "用户权限登录", "用户权限登录-2", "10进制数值键盘（横向）",
        "10进制数值键盘（纵向）", "16进制数值键盘", "ascii字母键盘",
        "密码输入", "确定执行", "系统信息", "通讯信息"
    };
    unsigned unavailable_count = 0, replaced_count = 0, protected_count = 0;
    for(size_t i = 0; i < ui_generated_screen_count; ++i) {
        const ui_generated_screen_t *model = &ui_generated_screens[i];
        int expected = listed(model->title_zh, replaced, sizeof(replaced) / sizeof(replaced[0])) ? 2 : 0;
        assert((int)ui_policy_profile_notice(model) == expected);
        unavailable_count += expected == 1;
        replaced_count += expected == 2;
        int required = strcmp(model->title_zh, "高级设置") == 0 ? 4 :
            (strcmp(model->title_zh, "联网设置") == 0 || strcmp(model->title_zh, "其他设置") == 0) ? 3 :
            strcmp(model->title_zh, "参数设定") == 0 ? 2 : 0;
        assert(wash_catalog_page_level(model->uuid) == required);
        protected_count += required != 0;
        ui_generated_screen_t renamed = *model;
        renamed.title_zh = renamed.title_en = renamed.title_es = "renamed";
        assert((int)ui_policy_profile_notice(&renamed) == expected);
        for(size_t j = 0; j < model->widget_count; ++j) {
            const ui_generated_widget_t *widget = &model->widgets[j];
            int old_hidden = strcmp(model->title_en, "Advanced Settings") == 0 &&
                widget->kind == UI_WIDGET_BUTTON && widget->write_point_id == MB_COIL_19;
            assert(wash_catalog_machine_omitted(model->uuid, widget->kind == UI_WIDGET_BUTTON, widget->component_id, widget->write_point_id, 3, 1) == old_hidden);
            assert(!wash_catalog_machine_omitted(model->uuid, widget->kind == UI_WIDGET_BUTTON, widget->component_id, widget->write_point_id, 3, 0));
            assert(!wash_catalog_machine_omitted(model->uuid, widget->kind == UI_WIDGET_BUTTON, widget->component_id, widget->write_point_id, 2, 1));
        }
    }
    assert(unavailable_count == 0 && replaced_count == 14 && protected_count == 4);
    const ui_generated_screen_t *home = ui_navigation_find(UI_POLICY_HOME_UUID);
    assert(home != NULL);
    unsigned direct_count = 0, run_count = 0, native_count = 0, own_feedback_count = 0;
    for(size_t i = 0; i < home->widget_count; ++i) {
        direct_count += ui_policy_home_direct(home, &home->widgets[i]);
        run_count += ui_policy_home_run(home, &home->widgets[i]);
        native_count += ui_policy_home_native_icon(home, &home->widgets[i]);
        own_feedback_count += ui_policy_home_owns_feedback(home, &home->widgets[i]);
    }
    assert(direct_count == 24 && run_count == 3 && native_count == 5 && own_feedback_count == 4);
    ui_generated_screen_t other = *home;
    other.uuid = UI_POLICY_WELCOME_UUID;
    for(size_t i = 0; i < home->widget_count; ++i) assert(!ui_policy_home_direct(&other, &home->widgets[i]));
}

static void navigation_lifecycle(void)
{
    ui_navigation_hooks_t hooks = {render, release_pressed, subscribe, screen_event,
                                   close_inputs, authorize, notice};
    const ui_generated_screen_t *home = ui_navigation_find(UI_POLICY_HOME_UUID);
    const ui_generated_screen_t *a = ui_navigation_find("刷组选择340");
    const ui_generated_screen_t *b = ui_navigation_find("侧刷设置");
    assert(home && a && b);
    assert(ui_navigation_find(home->title_en) == home);
    assert(ui_navigation_find(home->title_es) == home);
    char number[32]; snprintf(number, sizeof(number), "%ld", (long)home->numeric_id);
    assert(ui_navigation_find(number) == home);
    assert(ui_navigation_index(NULL) == UI_NAVIGATION_NONE);
    assert(ui_navigation_initialize(&hooks) == MB_OK);
    assert(ui_navigation_initialize(&hooks) == MB_ERR_BUSY);
    ui_navigation_set_initial(1);
    lv_obj_t *home_screen = lv_obj_create(NULL);
    lv_obj_t *catalog = lv_obj_create(NULL);
    assert(ui_navigation_register_persistent(home, home_screen) == MB_OK);
    ui_navigation_set_catalog(catalog);
    assert(ui_navigation_start(home) == MB_OK);
    assert(last_subscription == home && lv_screen_active() == home_screen);
    assert(ui_navigation_model_for_screen(home_screen) == home);

    uint64_t generation = ui_navigation_generation();
    unsigned before_render = render_count;
    authorized = 0;
    ui_navigation_result_t pending = ui_navigation_load(a);
    assert(pending.status == UI_NAVIGATION_AUTH_PENDING && pending.request_id == prompted_request);
    assert(ui_navigation_current_model() == home && render_count == before_render);
    assert(ui_navigation_generation() == generation);
    authorized = 1;
    assert(completed(ui_navigation_resume(pending.request_id)));
    pump();
    lv_obj_t *a_screen = lv_screen_active();
    assert(ui_navigation_model_for_screen(a_screen) == a);
    assert(completed(ui_navigation_load(b)));
    assert(ui_navigation_model_for_screen(a_screen) == NULL);
    pump();
    before_render = render_count;
    assert(completed(ui_navigation_back()));
    pump();
    assert(ui_navigation_current_model() == a && render_count == before_render + 1);
    assert(completed(ui_navigation_home()));
    pump();
    assert(completed(ui_navigation_back()) && ui_navigation_current_model() == home);
    assert(completed(ui_navigation_catalog()));
    pump();
    assert(ui_navigation_current_index() == UI_NAVIGATION_CATALOG && last_subscription == NULL);
    assert(completed(ui_navigation_back()) && ui_navigation_current_model() == home);
    pump();

    release_result = MB_ERR_BUSY;
    assert(ui_navigation_load(a).error == MB_ERR_BUSY);
    assert(ui_navigation_current_model() == home && last_subscription == home);
    pump();
    release_result = MB_OK;
    subscription_result = MB_ERR_INTERNAL;
    assert(ui_navigation_load(a).error == MB_ERR_INTERNAL);
    assert(ui_navigation_current_model() == home && last_subscription == home);
    pump();
    subscription_result = MB_OK;
    fail_render = 1;
    assert(ui_navigation_load(a).error == MB_ERR_INTERNAL && notices[UI_NAVIGATION_NOTICE_PAGE_MEMORY] == 1);
    assert(ui_navigation_current_model() == home);
    fail_render = 0;

    for(size_t i = 0; i < 4; ++i) {
        assert(ui_navigation_open_popup(a).status == UI_NAVIGATION_DONE);
        assert(ui_navigation_popup_count() == i + 1 && ui_navigation_top_popup_model() == a);
        assert(ui_navigation_base_screen() == home_screen);
        assert(lv_obj_is_valid(ui_navigation_top_popup_panel()));
    }
    before_render = render_count;
    assert(ui_navigation_open_popup(b).error == MB_ERR_BUSY);
    assert(render_count == before_render && notices[UI_NAVIGATION_NOTICE_POPUP_DEPTH] == 1);
    release_result = MB_ERR_BUSY;
    assert(ui_navigation_close_popup().status == UI_NAVIGATION_ERROR && ui_navigation_popup_count() == 4);
    release_result = MB_OK;
    for(size_t i = 4; i > 0; --i)
        assert(ui_navigation_close_popup().status == UI_NAVIGATION_DONE && ui_navigation_popup_count() == i - 1);
    pump();
    assert(ui_navigation_current_model() == home && last_subscription == home);
    assert(ui_navigation_close_popup().status == UI_NAVIGATION_NOOP);

    /* History retains only the latest 16 entries, and no hidden page objects. */
    for(unsigned i = 0; i < 20; ++i) {
        assert(completed(ui_navigation_load(i % 2 ? a : b)));
        pump();
    }
    for(unsigned i = 0; i < 16; ++i) {
        assert(completed(ui_navigation_back()));
        pump();
        assert(ui_navigation_current_model() != home);
    }
    assert(completed(ui_navigation_back()));
    pump();
    assert(ui_navigation_current_model() == home);
    assert(release_count > 0 && input_close_count > 0 && enter_count > 0 && quit_count > 0);
}

static lv_display_t *fresh_navigation(void)
{
    release_result = subscription_result = fail_render = 0;
    authorized = 1;
    current_input = NULL;
    lv_display_t *display = lv_display_create(1024, 600);
    static _Alignas(LV_DRAW_BUF_ALIGN) uint8_t pixels[1024 * 20 * 4];
    assert(display);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    ui_navigation_hooks_t hooks = {render, release_pressed, subscribe, screen_event,
                                   close_inputs, authorize, notice};
    assert(ui_navigation_initialize(&hooks) == MB_OK);
    ui_navigation_set_initial(1);
    /* Runtime Home is intentional: Home rendering can fail on the return trip. */
    assert(completed(ui_navigation_home())); pump();
    assert(completed(ui_navigation_load(ui_navigation_find("刷组选择340")))); pump();
    assert(completed(ui_navigation_load(ui_navigation_find("侧刷设置")))); pump();
    return display;
}

static void finish_navigation(lv_display_t *display)
{
    current_input = NULL;
    lv_display_delete(display);
    ui_navigation_deinitialize();
}

static void inject_failure(unsigned failure)
{
    fail_render = failure == 0;
    release_result = failure == 1 ? MB_ERR_BUSY : MB_OK;
    subscription_result = failure == 2 ? MB_ERR_INTERNAL : MB_OK;
}

static void clear_failure(void)
{ fail_render = 0; release_result = subscription_result = MB_OK; }

static void failed_history_transitions(void)
{
    const ui_generated_screen_t *a = ui_navigation_find("刷组选择340");
    const ui_generated_screen_t *b = ui_navigation_find("侧刷设置");
    for(unsigned home = 0; home < 2; ++home) for(unsigned failure = 0; failure < 3; ++failure) {
        lv_display_t *display = fresh_navigation();
        current_input = lv_textarea_create(ui_navigation_base_screen());
        lv_textarea_set_text(current_input, "unchanged");
        lv_obj_t *input = current_input;
        uint64_t generation = ui_navigation_generation();
        unsigned closed = input_close_count, entered = enter_count, quit = quit_count;
        assert(ui_navigation_load(b).status == UI_NAVIGATION_NOOP);
        assert(ui_navigation_generation() == generation && current_input == input);
        inject_failure(failure);
        ui_navigation_result_t failed = home ? ui_navigation_home() : ui_navigation_back();
        assert(failed.status == UI_NAVIGATION_ERROR);
        assert(ui_navigation_current_model() == b && last_subscription == b);
        assert(ui_navigation_generation() == generation && current_input == input && lv_obj_is_valid(input));
        assert(!strcmp(lv_textarea_get_text(input), "unchanged"));
        assert(input_close_count == closed && enter_count == entered && quit_count == quit);
        clear_failure();
        assert(completed(ui_navigation_back())); pump();
        assert(ui_navigation_current_model() == a);
        assert(ui_navigation_generation() == generation + 1 && current_input == NULL);
        assert(completed(ui_navigation_back())); pump();
        assert(ui_navigation_current_model() == ui_navigation_find(UI_POLICY_HOME_UUID));
        printf("failed %s / %s preserves history, input and generation\n", home ? "home" : "back",
               failure == 0 ? "render" : failure == 1 ? "release" : "subscription");
        finish_navigation(display);
    }
}

static ui_navigation_result_t requested_intent(unsigned intent)
{
    if(intent == 0) return ui_navigation_back();
    if(intent == 1) return ui_navigation_home();
    return ui_navigation_load_clearing_history(ui_navigation_find("刷组选择340"));
}

static void authentication_intents(void)
{
    const ui_generated_screen_t *home = ui_navigation_find(UI_POLICY_HOME_UUID);
    const ui_generated_screen_t *a = ui_navigation_find("刷组选择340");
    const ui_generated_screen_t *b = ui_navigation_find("侧刷设置");
    for(unsigned intent = 0; intent < 3; ++intent) {
        lv_display_t *display = fresh_navigation();
        uint64_t generation = ui_navigation_generation();
        authorized = 0;
        ui_navigation_result_t pending = requested_intent(intent);
        assert(pending.status == UI_NAVIGATION_AUTH_PENDING && pending.request_id == prompted_request);
        assert(requested_intent(intent).request_id == pending.request_id);
        assert(ui_navigation_current_model() == b && ui_navigation_generation() == generation);
        authorized = 1;
        assert(ui_navigation_resume(pending.request_id).status == UI_NAVIGATION_DONE); pump();
        assert(ui_navigation_current_model() == (intent == 1 ? home : a));
        assert(ui_navigation_generation() == generation + 1);
        assert(ui_navigation_resume(pending.request_id).error == MB_ERR_STALE);
        assert(completed(ui_navigation_back())); pump();
        assert(ui_navigation_current_model() == home); /* Never push B during resumed Back/Home. */
        finish_navigation(display);
    }
    for(unsigned stale = 0; stale < 3; ++stale) {
        lv_display_t *display = fresh_navigation();
        authorized = 0;
        ui_navigation_result_t pending = ui_navigation_back();
        assert(pending.status == UI_NAVIGATION_AUTH_PENDING);
        authorized = 1;
        if(stale == 0) ui_navigation_cancel(pending.request_id);
        else if(stale == 1) ui_navigation_invalidate_view();
        else {
            assert(completed(ui_navigation_load(ui_navigation_find(UI_POLICY_WELCOME_UUID)))); pump();
        }
        uint64_t generation = ui_navigation_generation();
        const ui_generated_screen_t *current = ui_navigation_current_model();
        assert(ui_navigation_resume(pending.request_id).error == MB_ERR_STALE);
        assert(ui_navigation_current_model() == current && ui_navigation_generation() == generation);
        assert(completed(ui_navigation_back())); pump();
        assert(ui_navigation_current_model() == (stale == 2 ? b : a));
        finish_navigation(display);
    }
    for(unsigned failure = 0; failure < 3; ++failure) {
        lv_display_t *display = fresh_navigation();
        authorized = 0;
        ui_navigation_result_t pending = ui_navigation_back();
        authorized = 1;
        uint64_t generation = ui_navigation_generation();
        inject_failure(failure);
        assert(ui_navigation_resume(pending.request_id).status == UI_NAVIGATION_ERROR);
        assert(ui_navigation_current_model() == b && ui_navigation_generation() == generation);
        clear_failure();
        assert(completed(ui_navigation_back())); pump();
        assert(ui_navigation_current_model() == a);
        finish_navigation(display);
    }
    /* An unrelated failed request must not cancel the pending login intent. */
    lv_display_t *display = fresh_navigation();
    authorized = 0;
    ui_navigation_result_t pending = ui_navigation_back();
    authorized = 1;
    subscription_result = MB_ERR_INTERNAL;
    assert(ui_navigation_load(ui_navigation_find(UI_POLICY_WELCOME_UUID)).status == UI_NAVIGATION_ERROR);
    clear_failure();
    assert(ui_navigation_resume(pending.request_id).status == UI_NAVIGATION_DONE); pump();
    assert(ui_navigation_current_model() == a);
    finish_navigation(display);
    puts("authentication preserves Back/Home/clear intent; cancelled and stale IDs cannot resume");
}

static void popup_failure_and_noop(void)
{
    const ui_generated_screen_t *a = ui_navigation_find("刷组选择340");
    const ui_generated_screen_t *b = ui_navigation_find("侧刷设置");
    for(unsigned failure = 1; failure < 3; ++failure) for(unsigned back = 0; back < 2; ++back) {
        lv_display_t *display = fresh_navigation();
        assert(ui_navigation_open_popup(a).status == UI_NAVIGATION_DONE);
        current_input = lv_textarea_create(ui_navigation_top_popup_panel());
        lv_obj_t *input = current_input;
        uint64_t generation = ui_navigation_generation();
        unsigned closed = input_close_count;
        inject_failure(failure);
        ui_navigation_result_t failed = back ? ui_navigation_back() : ui_navigation_close_popup();
        assert(failed.status == UI_NAVIGATION_ERROR && ui_navigation_popup_count() == 1);
        assert(ui_navigation_current_model() == a && ui_navigation_generation() == generation);
        assert(current_input == input && input_close_count == closed);
        clear_failure();
        assert(ui_navigation_back().status == UI_NAVIGATION_DONE); pump();
        assert(ui_navigation_popup_count() == 0 && ui_navigation_current_model() == b);
        assert(ui_navigation_generation() == generation + 1);
        generation = ui_navigation_generation();
        assert(ui_navigation_close_popup().status == UI_NAVIGATION_NOOP);
        assert(ui_navigation_generation() == generation);
        assert(completed(ui_navigation_back())); pump();
        assert(ui_navigation_current_model() == a);
        finish_navigation(display);
    }
    lv_display_t *display = fresh_navigation();
    assert(ui_navigation_open_popup(a).status == UI_NAVIGATION_DONE);
    uint64_t generation = ui_navigation_generation();
    assert(ui_navigation_load(b).status == UI_NAVIGATION_DONE);
    assert(ui_navigation_popup_count() == 0 && ui_navigation_generation() == generation + 1);
    assert(ui_navigation_load(b).status == UI_NAVIGATION_NOOP);
    assert(ui_navigation_generation() == generation + 1);
    assert(ui_navigation_back().status == UI_NAVIGATION_DONE); pump();
    assert(ui_navigation_current_model() == a); /* Closing a popup did not push its base again. */
    finish_navigation(display);
    puts("popup close failures never fall back to history; same-page requests preserve the view");
}

static void rapid_screen_transitions(void)
{
    const ui_generated_screen_t *home = ui_navigation_find(UI_POLICY_HOME_UUID);
    const ui_generated_screen_t *a = ui_navigation_find("刷组选择340");
    const ui_generated_screen_t *b = ui_navigation_find("侧刷设置");
    lv_display_t *display = fresh_navigation();
    lv_obj_t *home_screen = lv_obj_create(NULL);
    assert(ui_navigation_register_persistent(home, home_screen) == MB_OK);
    ui_navigation_set_initial(0);
    for(unsigned i = 0; i < 30; ++i) {
        /* A second navigation can arrive before the animation timer runs.
         * Exercise runtime -> persistent -> runtime and a quick return. */
        assert(completed(ui_navigation_load(a)));
        assert(completed(ui_navigation_home()));
        assert(completed(ui_navigation_load(b)));
        assert(completed(ui_navigation_home()));
        pump();
        assert(lv_obj_is_valid(home_screen) && lv_screen_active() == home_screen);
        assert(ui_navigation_model_for_screen(home_screen) == home);
        assert(completed(ui_navigation_load(a)));
        pump();
        assert(ui_navigation_current_model() == a);
        assert(ui_navigation_model_for_screen(lv_screen_active()) == a);
    }
    finish_navigation(display);
    puts("rapid screen transitions preserve persistent pages and safely recreate old runtime pages");
}

int main(void)
{
    lv_init();
    lv_display_t *display = lv_display_create(1024, 600);
    static _Alignas(LV_DRAW_BUF_ALIGN) uint8_t pixels[1024 * 20 * 4];
    assert(display != NULL);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    policy_scope();
    navigation_lifecycle();
    lv_display_delete(display);
    ui_navigation_deinitialize();
    failed_history_transitions();
    authentication_intents();
    popup_failure_and_noop();
    rapid_screen_transitions();
    lv_deinit();
    puts("navigation lifecycle and product policy tests pass");
    return 0;
}
