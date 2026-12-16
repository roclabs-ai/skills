/* Exercise the real LVGL callbacks, including private interaction state. */
#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_test_api.h"
#include "ui/ui_operations.h"
#include "ui/ui_navigation.h"
#include "ui/ui_render_internal.h"
#include "ui/ui_local_state.h"
#include "ui/ui_common.h"
#include "ui/ui_policy.h"
#include "ui/fstudio_assets.h"
#include "storage/wash_operation_log.h"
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
#include "sqlite3.h"
#include <assert.h>
static uint32_t ticks(void) { struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return (uint32_t)((uint64_t)t.tv_sec*1000+t.tv_nsec/1000000); }
static void pump(unsigned ms) { uint32_t start=ticks();while(ticks()-start<ms){lv_timer_handler();struct timespec t={0,5000000L};nanosleep(&t,NULL);} }
static uint32_t value(uint32_t addr) {uint32_t v;ui_local_state_get(UI_LOCAL_REGISTER_RW,addr,&v);return v;}
static void finish(void) {for(int i=0;i<400&&(wash_app_save_busy(ui_test_driver_app())||ui_operations_pending());i++)pump(10);assert(!wash_app_save_busy(ui_test_driver_app())&&!ui_operations_pending());}
static uint32_t alarm_test_now;
static uint32_t alarm_ticks(void) { return alarm_test_now; }
static void factory_active_alarm_screenshot(const char *language, lv_obj_t *alarm);
static wash_alarm_t alarm_event(size_t index)
{
    size_t count = 0;
    const wash_alarm_t *events = ui_test_driver_alarm_history(&count);
    assert(events != NULL && index < count);
    return events[index];
}
static void alarm_language_refresh(const ui_generated_alarm_t *alarm,
                                   int active, int unknown)
{
    const char *languages[] = {"zh", "en", "es"};
    const char *headings[] = {"当前报警", "Active alarms", "Alarmas activas"};
    const char *messages[] = {alarm->text_zh, alarm->text_en, alarm->text_es};
    const char *pages[] = {"Home", UI_POLICY_WELCOME_UUID, "Factory Setup"};
    const ui_test_binding_kind_t kinds[] = {
        UI_TEST_BIND_ALARM_MARQUEE, UI_TEST_BIND_ALARM_COUNT, UI_TEST_BIND_ALARM_MARQUEE
    };
    for(size_t page = 0; page < ARRAY_SIZE(pages); ++page) {
        assert(!ui_show_screen(pages[page]));
        for(int i = 0; i < 8; ++i) { alarm_test_now += 50; lv_timer_handler(); }
        lv_obj_t *label = NULL;
        for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
            ui_test_snapshot_binding_t binding;
            assert(!ui_test_snapshot_at(i, &binding));
            if(binding.kind != kinds[page] || !binding.object ||
               !lv_obj_is_valid(binding.object) ||
               lv_obj_get_screen(binding.object) != lv_screen_active()) continue;
            assert(!label); label = binding.object;
        }
        assert(label && lv_obj_is_visible(label));
        char occurrence[9] = {0};
        for(size_t language = 0; language < ARRAY_SIZE(languages); ++language) {
            /* The cached alarm state must survive the language change itself. */
            assert(!ui_set_language(languages[language]));
            const char *text = lv_label_get_text(label);
            if(kinds[page] == UI_TEST_BIND_ALARM_MARQUEE) {
                if(active) {
                    assert(strstr(text, messages[language]));
                    assert(strlen(text) >= 10 && text[2] == ':' && text[5] == ':');
                    if(!language) memcpy(occurrence, text, 8);
                    else assert(!strncmp(text, occurrence, 8));
                }
                else assert(!*text);
            }
            else {
                char expected[96];
                snprintf(expected, sizeof(expected), "%s: %s", headings[language],
                         unknown ? "--" : active ? "1" : "0");
                assert(strstr(text, expected));
                if(active && !unknown) assert(strstr(text, messages[language]));
            }
            if(active && !unknown && !strcmp(pages[page], "Factory Setup"))
                factory_active_alarm_screenshot(languages[language], label);
        }
    }
    assert(!ui_show_screen("Home") && !ui_set_language("en"));
    for(int i = 0; i < 8; ++i) { alarm_test_now += 50; lv_timer_handler(); }
}

static void alarm_integration(void)
{
    mb_snapshot_t snap = {0};
    snap.link = MB_LINK_ONLINE;
    snap.data_valid = 1;
    for(size_t i = 0; i < MB_POINT_COUNT; ++i) snap.quality[i] = MB_QUALITY_GOOD;
    for(size_t i = 0; i < ui_generated_alarm_count; ++i) {
        const ui_generated_alarm_t *a = &ui_generated_alarms[i];
        int pid = mb_point_find(a->station, (mb_area_t)a->area, a->main_addr);
        assert(pid >= 0);
        snap.values[pid] = a->trigger_value ? 0 : 1;
        snap.quality[pid] = MB_QUALITY_GOOD;
    }
    const ui_generated_alarm_t *a = &ui_generated_alarms[0];
    int pid = mb_point_find(a->station, (mb_area_t)a->area, a->main_addr);
    assert(!ui_set_language("en"));
    assert(!ui_show_screen("Home"));
    alarm_test_now = ticks();
    lv_tick_set_cb(alarm_ticks);
    ui_test_driver_update_snapshot(&snap);
    assert(ui_test_alarm_summary().active == 0 && ui_test_alarm_summary().unknown == 0);
    snap.values[pid] = a->trigger_value;
    wash_storage_test_fail(ui_test_driver_storage(), SQLITE_BUSY);
    ui_test_driver_update_snapshot(&snap);
    assert(ui_test_alarm_summary().active == 1 && ui_alarm_history_event_count() == 1);
    assert(alarm_event(0).active && ui_test_alarm_raw(&snap, a) == 1);
    int found = 0;
    for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
        ui_test_snapshot_binding_t binding;
        assert(ui_test_snapshot_at(i, &binding) == 0);
        if(binding.kind == UI_TEST_BIND_ALARM_COUNT) {
            assert(strstr(lv_label_get_text(binding.object), "Active alarms: 1"));
            found = 1;
        } else if(binding.kind == UI_TEST_BIND_ALARM_MARQUEE) {
            /* The home marquee displays the active alarm text instead of a count. */
            assert(strstr(lv_label_get_text(binding.object), a->text_en));
            found = 1;
        }
    }
    assert(found);
    alarm_language_refresh(a, 1, 0);
    wash_alarm_save_status_t status;
    for(int i = 0; i < 300; ++i) {
        wash_storage_alarm_status(ui_test_driver_storage(), &status);
        if(status.error) break;
        struct timespec delay = {0, 5000000L}; nanosleep(&delay, NULL);
    }
    assert(status.error == SQLITE_BUSY && status.saved < status.requested);
    assert(alarm_event(0).active); /* failed persistence must not undo live alarm */
    assert(!ui_show_screen("History Alarm"));
    for(int i = 0; i < 8; ++i) { alarm_test_now += 50; lv_timer_handler(); }
    ui_test_driver_update_snapshot(&snap);
    assert(!lv_obj_has_flag(ui_test_alarm_row(0), LV_OBJ_FLAG_HIDDEN));
    assert(!strcmp(lv_label_get_text(ui_test_alarm_message(0)), a->text_en));
    snap.quality[pid] = MB_QUALITY_STALE;
    ui_test_driver_update_snapshot(&snap);
    assert(ui_test_alarm_summary().unknown == 1 && alarm_event(0).active);
    assert(ui_test_alarm_raw(&snap, a) == -1);
    alarm_language_refresh(a, 0, 1);
    assert(!ui_show_screen("Home")); /* recovery outside the history page */
    snap.quality[pid] = MB_QUALITY_GOOD;
    snap.values[pid] = a->trigger_value ? 0 : 1;
    ui_test_driver_update_snapshot(&snap);
    assert(ui_test_alarm_summary().active == 0 && !alarm_event(0).active);
    assert(alarm_event(0).restored_at != 0);
    alarm_language_refresh(a, 0, 0);
    wash_storage_test_fail(ui_test_driver_storage(), 0);
    for(int i = 0; i < 600; ++i) {
        wash_storage_alarm_status(ui_test_driver_storage(), &status);
        if(status.saved == status.requested) break;
        struct timespec delay = {0, 5000000L}; nanosleep(&delay, NULL);
    }
    assert(status.saved == status.requested && !status.error);
    lv_tick_set_cb(ticks);
}
extern char **environ;
static void password_screenshot(const char *lang)
{
 mkdir("build/lock-password-validation",0700);
 char path[256];snprintf(path,sizeof(path),"build/lock-password-validation/password-%s.ppm",lang);
 pump(200);lv_refr_now(NULL);
 lv_draw_buf_t *image=lv_snapshot_take(lv_screen_active(),LV_COLOR_FORMAT_RGB888);assert(image);
 assert(image->header.w==1024&&image->header.h==600);
 FILE *f=fopen(path,"wb");assert(f);fprintf(f,"P6\n1024 600\n255\n");
 for(unsigned y=0;y<600;y++)for(unsigned x=0;x<1024;x++) {
   uint8_t *p=image->data+(size_t)y*image->header.stride+x*3;
   unsigned char rgb[]={p[2],p[1],p[0]};assert(fwrite(rgb,1,3,f)==3);
 }
 assert(!fclose(f));lv_draw_buf_destroy(image);
 snprintf(path,sizeof(path),"build/lock-password-validation/password-%s.json",lang);
 assert(!ui_simulator_write_report(path));
 f=fopen(path,"r");assert(f);char line[8192];while(fgets(line,sizeof(line),f))assert(!strstr(line,"00765432"));fclose(f);
}
static void finish_password(void)
{ for(int i=0;i<500&&ui_test_operations_state().password_save_id;i++)pump(10);assert(!ui_test_operations_state().password_save_id); }
static void business_edge_pair(void)
{
    const ui_generated_screen_t *screen = ui_navigation_find("Brush Control 340");
    const ui_generated_widget_t *widget = NULL;
    for(size_t i = 0; i < screen->widget_count; ++i)
        if(screen->widgets[i].write_point_id == MB_COIL_65 &&
           generated_widget_reset_action(&screen->widgets[i])) widget = &screen->widgets[i];
    assert(widget);
    char id[180]; snprintf(id, sizeof(id), "%s|%s|click", screen->uuid, widget->source_uuid);
    wash_caller_t caller = {.level=4, .operation_scope_id=wash_operation_log_next_id()};
    wash_ops_receipt_t pressed, released;
    assert(wash_ops_press(ui_test_driver_ops(), &caller, id, &pressed) == WASH_OPS_OK);
    assert(wash_ops_release(ui_test_driver_ops(), &caller, pressed.press_token, &released) == WASH_OPS_OK);
}

static void password_integration(void)
{
 const ui_generated_widget_t *w=NULL;
 for(size_t i=0;i<ui_generated_screen_count;i++)for(size_t j=0;j<ui_generated_screens[i].widget_count;j++)
   if(ui_generated_screens[i].widgets[j].input_kind==UI_INPUT_LOCK_PASSWORD) {assert(!w);w=&ui_generated_screens[i].widgets[j];}
 assert(w);
 assert(!ui_set_access_level(1));show_native_input(w,NULL);assert(!ui_test_operations_state().input_overlay);
 assert(!ui_set_access_level(2));assert(!ui_show_screen("parameters"));
 char target[128];snprintf(target,sizeof(target),"%s:8",ui_navigation_find("Parameter Settings")->title_en);
 assert(!ui_simulator_activate(target));assert(ui_test_operations_state().input_overlay);
 assert(lv_textarea_get_password_mode(ui_test_operations_state().input_textarea));assert(!*lv_textarea_get_text(ui_test_operations_state().input_textarea));
 lv_textarea_set_text(ui_test_operations_state().input_textarea,"00123456");ui_test_expire_access();ui_test_submit_input();assert(!ui_test_operations_state().password_save_id);
 assert(ui_operations_access_visible());
 assert(!*lv_textarea_get_text(ui_test_operations_state().input_textarea));
 ui_test_cancel_access();
 assert(!ui_set_access_level(2));lv_textarea_set_text(ui_test_operations_state().input_textarea,"00123456");wash_storage_test_block(ui_test_driver_storage(),1);ui_test_submit_input();assert(ui_test_operations_state().password_save_id);
 assert(wash_storage_test_wait_blocked(ui_test_driver_storage(),500));uint64_t first=ui_test_operations_state().password_save_id;
 ui_test_submit_input();assert(ui_test_operations_state().password_save_id==first);
 wash_setting_t change={100,3};assert(ui_test_submit_local_changes(&change,1));
 assert(!ui_test_driver_password_level("00123456"));
 /* A blocked password save must not hold the independent Modbus worker. */
 mb_worker_config_t cfg;mb_worker_t *worker=NULL;mb_worker_config_defaults(&cfg);
 assert(mb_worker_start(&worker,&cfg)==MB_OK);assert(ui_set_modbus_worker(worker)==MB_OK);pump(100);
 business_edge_pair();pump(150);
 mb_write_audit_t audit;assert(mb_worker_last_momentary_audit(worker,&audit)==MB_OK);
 assert(audit.point_id==MB_COIL_65&&audit.new_value==0&&audit.result==MB_OK);
 assert(ui_set_modbus_worker(NULL)==MB_OK);mb_worker_stop(worker);
 assert(!ui_show_screen("Home"));assert(!ui_test_operations_state().input_overlay);
 wash_storage_test_block(ui_test_driver_storage(),0);finish_password();finish();assert(ui_test_driver_password_level("00123456")==1);
 assert(!strcmp(ui_simulator_current_screen_name(),ui_navigation_find("Home")->title_zh));
 const char *languages[]={"zh","en","es"};
 for(unsigned i=0;i<3;i++) {
   assert(!ui_set_access_level(2));assert(!ui_set_language(languages[i]));assert(!ui_show_screen("parameters"));
   show_native_input(w,NULL);assert(ui_test_operations_state().input_overlay);lv_textarea_set_text(ui_test_operations_state().input_textarea,"00765432");
   password_screenshot(languages[i]);
   wash_storage_test_fail(ui_test_driver_storage(),SQLITE_FULL);ui_test_submit_input();assert(ui_test_operations_state().password_save_id);finish_password();
   assert(ui_test_operations_state().input_overlay&&ui_test_driver_password_level("00123456")==1&&!ui_test_driver_password_level("00765432"));
   wash_storage_test_fail(ui_test_driver_storage(),0);lv_textarea_set_text(ui_test_operations_state().input_textarea,"00123456");ui_test_submit_input();finish_password();assert(!ui_test_operations_state().input_overlay);
 }
 /* Closing and reopening an input must not attach the old completion to the new view. */
 show_native_input(w,NULL);lv_textarea_set_text(ui_test_operations_state().input_textarea,"00123456");wash_storage_test_block(ui_test_driver_storage(),1);ui_test_submit_input();
 close_native_input();show_native_input(w,NULL);lv_obj_t *fresh=ui_test_operations_state().input_overlay;
 wash_storage_test_block(ui_test_driver_storage(),0);finish_password();assert(ui_test_operations_state().input_overlay==fresh);close_native_input();
}

static lv_obj_t *find_value_label(lv_obj_t *parent, const char *text)
{
    if(lv_obj_check_type(parent, &lv_label_class) &&
       (!text || !strcmp(lv_label_get_text(parent), text))) return parent;
    for(uint32_t i = 0; i < lv_obj_get_child_count(parent); ++i) {
        lv_obj_t *found = find_value_label(lv_obj_get_child(parent, i), text);
        if(found) return found;
    }
    return NULL;
}

static lv_obj_t *local_value_object(const ui_generated_widget_t *widget)
{
    lv_obj_t *screen = lv_screen_active();
    lv_obj_t *matched = NULL;
    unsigned matches = 0;
    lv_obj_update_layout(screen);
    for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
        ui_test_snapshot_binding_t binding;
        assert(!ui_test_snapshot_at(i, &binding));
        if(binding.kind != UI_TEST_BIND_LOCAL_VALUE || !binding.object ||
           !lv_obj_is_valid(binding.object) || lv_obj_get_screen(binding.object) != screen) continue;
        assert(lv_obj_check_type(binding.object, &lv_label_class));
        lv_obj_t *object = lv_obj_get_parent(binding.object);
        if(!object || lv_obj_get_x(object) != widget->x || lv_obj_get_y(object) != widget->y ||
           lv_obj_get_width(object) != widget->width || lv_obj_get_height(object) != widget->height) continue;
        assert(find_value_label(object, NULL) == binding.object);
        matched = object;
        ++matches;
    }
    assert(matches == 1 && matched);
    return matched;
}

static void assert_local_value_display(const ui_generated_widget_t *widget, uint32_t expected)
{
    lv_obj_t *object = local_value_object(widget);
    assert(object && lv_obj_is_valid(object));
    lv_obj_t *label = find_value_label(object, NULL);
    char text[32]; snprintf(text, sizeof(text), "%u", (unsigned)expected);
    assert(label && !strcmp(lv_label_get_text(label), text));
    assert(value(widget->input_address) == expected);
    assert(!ui_test_operations_state().worker); /* No snapshot refresh drives this value. */
}

static void local_preview_stays_unpublished(const ui_generated_widget_t *widget,
                                           uint32_t effective)
{
    const char *languages[] = {"zh", "en", "es"};
    uint32_t proposed = effective == 10U ? 1U : effective + 1U;
    lv_obj_t *label = find_value_label(local_value_object(widget), NULL);
    char expected[32]; snprintf(expected, sizeof(expected), "%u", (unsigned)effective);
    assert(label && !ui_test_operations_state().local_save_id);
    ui_local_state_begin_preview();
    assert(!ui_local_state_set(UI_LOCAL_REGISTER_RW, widget->input_address, proposed));
    assert(value(widget->input_address) == proposed); /* The operation sees its preview. */
    for(size_t i = 0; i < ARRAY_SIZE(languages); ++i) {
        ui_common_refresh_label(label);
        assert(!strcmp(lv_label_get_text(label), expected));
        assert(!ui_set_language(languages[i]));
        assert(!strcmp(lv_label_get_text(label), expected));
        uint32_t committed = 0;
        assert(!wash_local_state_get_effective(wash_app_local_state(ui_test_driver_app()),
                                              UI_LOCAL_REGISTER_RW, widget->input_address,
                                              &committed));
        assert(committed == effective && value(widget->input_address) == proposed);
        assert(!ui_test_operations_state().local_save_id);
    }
    wash_setting_t changes[WASH_SETTINGS_CAPACITY];
    assert(ui_local_state_end_preview(changes) == 1);
    assert(changes[0].address == widget->input_address && changes[0].value == proposed);
    /* Deliberately discard this operation; no save or publication is accepted. */
    assert_local_value_display(widget, effective);
    assert(!ui_set_language("en"));
    assert_local_value_display(widget, effective);
    puts("RW100 preview stays private during explicit display and language refresh");
}

static void open_local_value_input(const ui_generated_widget_t *widget, const char *title)
{
    lv_obj_t *object = local_value_object(widget);
    assert(object && !ui_test_operations_state().input_overlay);
    lv_obj_send_event(object, LV_EVENT_CLICKED, NULL);
    ui_test_operations_state_t state = ui_test_operations_state();
    assert(state.input_overlay && state.input_textarea);
    assert(find_value_label(state.input_overlay, title));
    char current[32]; snprintf(current, sizeof(current), "%u", (unsigned)value(widget->input_address));
    assert(!strcmp(lv_textarea_get_text(state.input_textarea), current));
}

static void page_screenshot(const char *directory, const char *name)
{
    assert(!mkdir(directory, 0700) || errno == EEXIST);
    lv_refr_now(NULL);
    lv_draw_buf_t *image = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_RGB888);
    assert(image && image->header.w == 1024 && image->header.h == 600);
    char path[256];
    snprintf(path, sizeof(path), "%s/%s.ppm", directory, name);
    FILE *file = fopen(path, "wb"); assert(file);
    fprintf(file, "P6\n1024 600\n255\n");
    for(unsigned y = 0; y < 600; ++y) for(unsigned x = 0; x < 1024; ++x) {
        uint8_t *pixel = image->data + (size_t)y * image->header.stride + x * 3;
        unsigned char rgb[] = {pixel[2], pixel[1], pixel[0]};
        assert(fwrite(rgb, 1, 3, file) == 3);
    }
    assert(!fclose(file)); lv_draw_buf_destroy(image);
    snprintf(path, sizeof(path), "%s/%s.json", directory, name);
    assert(!ui_simulator_write_report(path));
}

static void local_value_screenshot(const char *language, const char *phase)
{
    char name[64];
    snprintf(name, sizeof(name), "value-%s-%s", language, phase);
    pump(150);
    page_screenshot("build/local-value-display", name);
}

static void local_value_deleted(lv_event_t *event)
{
    unsigned *count = lv_event_get_user_data(event);
    ++*count;
}

static const char *screen_title_text(const ui_generated_screen_t *screen)
{
    if(ui_current_language() == UI_LANGUAGE_ZH) return screen->title_zh;
    if(ui_current_language() == UI_LANGUAGE_ES) return screen->title_es;
    return screen->title_en;
}

static void assert_screen_title_above_alarm(const ui_generated_screen_t *screen)
{
    lv_obj_t *title = find_value_label(lv_screen_active(), screen_title_text(screen));
    lv_obj_t *alarm = NULL;
    assert(title);
    for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
        ui_test_snapshot_binding_t binding;
        assert(!ui_test_snapshot_at(i, &binding));
        if(binding.kind != UI_TEST_BIND_ALARM_MARQUEE || !binding.object ||
           !lv_obj_is_valid(binding.object) ||
           lv_obj_get_screen(binding.object) != lv_screen_active()) continue;
        assert(!alarm);
        alarm = binding.object;
    }
    assert(alarm);
    lv_obj_update_layout(lv_screen_active());
    assert(lv_obj_get_x(title) < lv_obj_get_x(alarm) + lv_obj_get_width(alarm));
    assert(lv_obj_get_x(alarm) < lv_obj_get_x(title) + lv_obj_get_width(title));
    assert(lv_obj_get_y(title) + lv_obj_get_height(title) < lv_obj_get_y(alarm));
}

static void assert_label_text_fits(lv_obj_t *label)
{
    lv_point_t size;
    const char *text = lv_label_get_text(label);
    const lv_font_t *font = lv_obj_get_style_text_font(label, 0);
    assert(text && *text && lv_obj_is_visible(label));
    const unsigned char *cursor = (const unsigned char *)text;
    while(*cursor) {
        uint32_t codepoint = *cursor++;
        unsigned remaining = 0;
        if(codepoint >= 0x80U) {
            if((codepoint & 0xE0U) == 0xC0U) { codepoint &= 0x1FU; remaining = 1; }
            else if((codepoint & 0xF0U) == 0xE0U) { codepoint &= 0x0FU; remaining = 2; }
            else { assert((codepoint & 0xF8U) == 0xF0U); codepoint &= 0x07U; remaining = 3; }
        }
        while(remaining--) {
            assert((*cursor & 0xC0U) == 0x80U);
            codepoint = (codepoint << 6U) | (*cursor++ & 0x3FU);
        }
        lv_font_glyph_dsc_t glyph = {0};
        int found = lv_font_get_glyph_dsc(font, &glyph, codepoint, 0);
        if(!found || glyph.is_placeholder)
            fprintf(stderr, "Missing active-alarm/title glyph U+%04X\n", (unsigned)codepoint);
        assert(found && !glyph.is_placeholder);
    }
    lv_text_get_size(&size, text, font,
                     lv_obj_get_style_text_letter_space(label, 0),
                     lv_obj_get_style_text_line_space(label, 0),
                     LV_COORD_MAX, LV_TEXT_FLAG_NONE);
    assert(size.x <= lv_obj_get_content_width(label));
    assert(size.y <= lv_obj_get_content_height(label));
}

static void factory_active_alarm_screenshot(const char *language, lv_obj_t *alarm)
{
    const ui_generated_screen_t *factory = ui_navigation_find("Factory Setup");
    assert(factory && ui_navigation_current_model() == factory);
    assert(ui_test_alarm_summary().active == 1 && !ui_test_alarm_summary().unknown);
    assert_screen_title_above_alarm(factory);
    lv_obj_t *title = find_value_label(lv_screen_active(), screen_title_text(factory));
    assert_label_text_fits(title);
    assert_label_text_fits(alarm);
    lv_area_t title_rect, alarm_rect;
    lv_obj_get_coords(title, &title_rect);
    lv_obj_get_coords(alarm, &alarm_rect);
    printf("Factory active alarm %s: title=[%d,%d,%d,%d] alarm=[%d,%d,%d,%d] text=%s; both texts fit and all glyphs exist\n",
           language, (int)title_rect.x1, (int)title_rect.y1,
           (int)title_rect.x2, (int)title_rect.y2,
           (int)alarm_rect.x1, (int)alarm_rect.y1,
           (int)alarm_rect.x2, (int)alarm_rect.y2, lv_label_get_text(alarm));
    assert(!mkdir("build/current-review-verification", 0700) || errno == EEXIST);
    char name[64];
    snprintf(name, sizeof(name), "factory-%s", language);
    page_screenshot("build/current-review-verification/active-alarm", name);
}

static void local_value_display_integration(void)
{
    const ui_generated_screen_t *factory = ui_navigation_find("Factory Setup");
    const ui_generated_screen_t *previous_page = ui_navigation_current_model();
    int previous_language = ui_current_language();
    const ui_generated_widget_t *widget = NULL;
    assert(factory && previous_page && !ui_test_operations_state().worker);
    assert(!ui_test_operations_state().local_save_id && !ui_test_operations_state().input_overlay);
    for(size_t i = 0; i < factory->widget_count; ++i) {
        const ui_generated_widget_t *candidate = &factory->widgets[i];
        if(candidate->kind == UI_WIDGET_VALUE && candidate->input_kind == UI_INPUT_NUMERIC &&
           candidate->input_register_id == UI_LOCAL_REGISTER_RW && candidate->input_address == 100U) {
            assert(!widget); widget = candidate;
        }
    }
    assert(widget && widget->input_has_range && widget->input_min == 1 && widget->input_max == 10);
    uint32_t previous_value = value(widget->input_address);
    assert(previous_value >= 1 && previous_value <= 10);
    assert(!ui_set_language("en") && !ui_show_screen(factory->uuid)); pump(150);
    assert_local_value_display(widget, previous_value);
    local_preview_stays_unpublished(widget, previous_value);

    open_local_value_input(widget, "Enter value");
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "3");
    wash_storage_test_block(ui_test_driver_storage(), 1);
    ui_test_submit_input(); assert(wash_app_save_busy(ui_test_driver_app()));
    assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
    pump(60); assert_local_value_display(widget, previous_value);
    wash_storage_test_block(ui_test_driver_storage(), 0); finish(); pump(30);
    assert(!ui_test_operations_state().input_overlay); assert_local_value_display(widget, 3);

    open_local_value_input(widget, "Enter value");
    lv_textarea_set_text(ui_test_operations_state().input_textarea, "4");
    wash_storage_test_fail(ui_test_driver_storage(), SQLITE_FULL);
    wash_storage_test_block(ui_test_driver_storage(), 1);
    ui_test_submit_input(); assert(wash_app_save_busy(ui_test_driver_app()));
    assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
    pump(60); assert_local_value_display(widget, 3);
    wash_storage_test_block(ui_test_driver_storage(), 0); finish(); pump(30);
    assert(ui_test_operations_state().input_overlay); assert_local_value_display(widget, 3);
    wash_storage_test_fail(ui_test_driver_storage(), 0); close_native_input(); pump(30);

    const char *languages[] = {"zh", "en", "es"};
    const char *titles[] = {"输入数值", "Enter value", "Introduzca un valor"};
    const char *cancel_text[] = {"取消", "Cancel", "Cancelar"};
    for(size_t i = 0; i < ARRAY_SIZE(languages); ++i) {
        assert(!ui_set_language(languages[i]));
        /* Language refresh must not leave even the current frame at static 0. */
        assert_local_value_display(widget, 3);
        assert_screen_title_above_alarm(factory);
        local_value_screenshot(languages[i], "page");
        assert_local_value_display(widget, 3);
        open_local_value_input(widget, titles[i]);
        local_value_screenshot(languages[i], "input");
        lv_textarea_set_text(ui_test_operations_state().input_textarea, "10");
        lv_obj_t *cancel = find_value_label(ui_test_operations_state().input_overlay, cancel_text[i]);
        assert(cancel && lv_obj_check_type(lv_obj_get_parent(cancel), &lv_button_class));
        lv_obj_send_event(lv_obj_get_parent(cancel), LV_EVENT_CLICKED, NULL); pump(30);
        assert(!ui_test_operations_state().input_overlay && !ui_test_operations_state().local_save_id);
        assert_local_value_display(widget, 3);
    }

    /* Factory Setup is a disposable runtime page. Verify actual object deletion
     * before reopening, so a retained label cannot make this case pass. */
    unsigned deleted = 0;
    lv_obj_add_event_cb(local_value_object(widget), local_value_deleted, LV_EVENT_DELETE, &deleted);
    assert(!ui_show_screen("Home")); pump(ui_test_screen_load_time_ms() + 30U);
    assert(deleted == 1);
    assert(!ui_show_screen(factory->uuid)); pump(150); assert_local_value_display(widget, 3);
    assert(!ui_set_language("en")); assert_local_value_display(widget, 3);
    size_t active_bindings = ui_common_binding_count();
    for(unsigned cycle = 0; cycle < 4; ++cycle) {
        assert(!ui_show_screen("Home")); pump(ui_test_screen_load_time_ms() + 30U);
        assert(!ui_show_screen(factory->uuid)); pump(ui_test_screen_load_time_ms() + 30U);
        assert_local_value_display(widget, 3);
        /* Count only live labels, independent of allocated registry capacity. */
        assert(ui_common_binding_count() <= active_bindings);
    }

    const char *invalid[] = {"0", "11"};
    for(size_t i = 0; i < ARRAY_SIZE(invalid); ++i) {
        open_local_value_input(widget, "Enter value");
        lv_textarea_set_text(ui_test_operations_state().input_textarea, invalid[i]);
        ui_test_submit_input(); pump(30);
        assert(ui_test_operations_state().input_overlay && !ui_test_operations_state().local_save_id);
        assert_local_value_display(widget, 3); close_native_input(); pump(30);
    }
    uint32_t accepted[] = {1, 10, previous_value};
    for(size_t i = 0; i < ARRAY_SIZE(accepted); ++i) {
        char text[32]; snprintf(text, sizeof(text), "%u", (unsigned)accepted[i]);
        open_local_value_input(widget, "Enter value");
        lv_textarea_set_text(ui_test_operations_state().input_textarea, text);
        ui_test_submit_input(); assert(wash_app_save_busy(ui_test_driver_app()));
        finish(); pump(30);
        assert(!ui_test_operations_state().input_overlay);
        assert_local_value_display(widget, accepted[i]);
    }
    assert(!ui_show_screen(previous_page->uuid)); pump(150);
    assert(!ui_set_language(previous_language == UI_LANGUAGE_ZH ? "zh" :
                           previous_language == UI_LANGUAGE_ES ? "es" : "en"));
    assert(value(widget->input_address) == previous_value);
    puts("RW100 display: committed values without Modbus, blocked/failed/cancelled saves, three languages, recreated page and range limits");
}

static void pulse_survives_navigation(void)
{
    assert(!ui_test_operations_state().worker && !ui_test_operations_state().local_save_id);
    assert(!ui_show_screen("Factory Setup")); pump(150);
    const ui_generated_screen_t *source = ui_navigation_current_model();
    uint64_t source_generation = ui_navigation_generation();
    unsigned deleted = 0;
    lv_obj_t *marker = lv_obj_create(ui_navigation_base_screen());
    lv_obj_add_event_cb(marker, local_value_deleted, LV_EVENT_DELETE, &deleted);

    /* Commit the initial phase before starting its timer, as the real saved
     * pulse path does. The timer and its final save retain that operation ID. */
    wash_setting_t on = {777, 1};
    assert(!ui_test_submit_local_changes(&on, 1));
    uint64_t operation_id = ui_test_operations_state().save_operation_id;
    assert(operation_id); finish(); assert(value(777) == 1);
    ui_generated_widget_t business = {0};
    business.label_zh = "测试已保存脉冲"; business.target_uuid = "";
    business.read_point_id = business.write_point_id = UI_POINT_NONE;
    ui_generated_control_action_t pulse = {0};
    pulse.kind = UI_CONTROL_ACTION_LOCAL_BIT; pulse.register_id = UI_LOCAL_REGISTER_RW;
    pulse.address = 777; pulse.operation = UI_ACTION_OP_ON_PULSE; pulse.pulse_ms = 500;
    wash_storage_test_block(ui_test_driver_storage(), 1);
    assert(!ui_test_apply_local_action(&pulse, operation_id, &business));
    assert(ui_test_operations_state().local_pulses && !ui_test_operations_state().local_save_id);

    assert(ui_navigation_home().status == UI_NAVIGATION_DONE);
    uint64_t target_generation = ui_navigation_generation();
    assert(target_generation > source_generation && ui_navigation_current_model() != source);
    pump(ui_test_screen_load_time_ms() + 30U);
    assert(deleted == 1); /* The originating page and borrowed views are gone. */
    for(unsigned i = 0; i < 200 && !ui_test_operations_state().local_save_id; ++i) pump(10);
    ui_test_operations_state_t final = ui_test_operations_state();
    assert(final.local_save_id && !final.local_pulses);
    assert(final.save_operation_id == operation_id);
    assert(wash_storage_test_wait_blocked(ui_test_driver_storage(), 500));
    assert(value(777) == 1); pump(30);
    assert(ui_test_operations_state().local_save_id == final.local_save_id && value(777) == 1);
    assert(ui_navigation_generation() == target_generation);
    assert(ui_navigation_current_model() == ui_navigation_find("Home"));
    wash_storage_test_block(ui_test_driver_storage(), 0); finish();
    assert(value(777) == 0 && !ui_test_operations_state().local_pulses);
    assert(ui_navigation_generation() == target_generation);
    assert(ui_navigation_current_model() == ui_navigation_find("Home"));
    puts("RW pulse survives expired page generation and actual page deletion; final save keeps operation ID and commits OFF without navigation");
}

int main(void) {
 for(size_t i=0;environ[i];) {
   if(!strncmp(environ[i],"WASH_",11)) {
     char *name=strdup(environ[i]);*strchr(name,'=')='\0';unsetenv(name);free(name);i=0;
   } else ++i;
 }

 setenv("SDL_VIDEODRIVER","dummy",1);setenv("SDL_AUDIODRIVER","dummy",1);
 char dir[]="/tmp/wash-ui-storage-XXXXXX", db[256]; assert(mkdtemp(dir));
 snprintf(db,sizeof(db),"%s/wash.db",dir);
 setenv("WASH_DATABASE_FILE",db,1);setenv("WASH_LOCAL_STATE_FILE","",1);setenv("WASH_ALARM_HISTORY_FILE","",1);setenv("WASH_PASSWORD_HASH_FILE","",1);
 lv_init();lv_tick_set_cb(ticks);assert(lv_sdl_window_create(1024,600));assert(!ui_test_driver_start("test",0));assert(!ui_set_access_level(4));
 assert(!ui_show_screen("Factory Setup"));pump(50);
 wash_storage_test_block(ui_test_driver_storage(),1);assert(!ui_simulator_activate("Factory Setup:2"));assert(wash_app_save_busy(ui_test_driver_app()));assert(wash_storage_test_wait_blocked(ui_test_driver_storage(),500));assert(value(101)==0);
 /* The independent Modbus worker must still accept and complete ON/OFF. */
 mb_worker_config_t config; mb_worker_t *worker=NULL; mb_worker_config_defaults(&config);
 assert(mb_worker_start(&worker,&config)==MB_OK); assert(ui_set_modbus_worker(worker)==MB_OK); pump(100);
 business_edge_pair();
 pump(150); assert(wash_app_save_busy(ui_test_driver_app()));
 mb_write_audit_t edge_result; assert(mb_worker_last_momentary_audit(worker,&edge_result)==MB_OK);
 assert(edge_result.point_id==MB_COIL_65 && edge_result.new_value==0 && edge_result.result==MB_OK);
 assert(ui_set_modbus_worker(NULL)==MB_OK); mb_worker_stop(worker);
 /* Navigation remains available while the worker is blocked. */
 assert(!ui_show_screen("Home"));pump(50);assert(!strcmp(ui_simulator_current_screen_name(),ui_navigation_find("Home")->title_zh));
 wash_storage_test_block(ui_test_driver_storage(),0);finish();assert(value(101)==1);assert(!strcmp(ui_simulator_current_screen_name(),ui_navigation_find("Home")->title_zh));
 wash_setting_t batch[]={{100,2},{101,0}};
 wash_storage_test_fail(ui_test_driver_storage(),SQLITE_FULL);assert(!ui_test_submit_local_changes(batch,2));assert(ui_test_submit_local_changes(batch,2));finish();assert(value(100)==0&&value(101)==1);
 wash_storage_test_fail(ui_test_driver_storage(),0);assert(!ui_test_submit_local_changes(batch,2));finish();assert(value(100)==2&&value(101)==0);
 const ui_generated_widget_t *input=NULL;
 for(size_t i=0;i<ui_generated_screen_count;i++)for(size_t j=0;j<ui_generated_screens[i].widget_count;j++) {
   const ui_generated_widget_t *w=&ui_generated_screens[i].widgets[j];
   if(w->input_kind==UI_INPUT_NUMERIC && w->input_register_id==UI_LOCAL_REGISTER_RW) input=w;
 }
 assert(input);
 const char *languages[]={"zh","en","es"};
 for(size_t i=0;i<3;i++) {
   assert(!ui_set_language(languages[i]));show_native_input(input,NULL);assert(ui_test_operations_state().input_overlay);
   uint32_t old=value(input->input_address);lv_textarea_set_text(ui_test_operations_state().input_textarea,"3");
   wash_storage_test_fail(ui_test_driver_storage(),SQLITE_FULL);ui_test_submit_input();assert(wash_app_save_busy(ui_test_driver_app()));finish();
   assert(ui_test_operations_state().input_overlay&&value(input->input_address)==old);close_native_input();
 }
 wash_storage_test_fail(ui_test_driver_storage(),0);show_native_input(input,NULL);lv_textarea_set_text(ui_test_operations_state().input_textarea,"3");
 wash_storage_test_block(ui_test_driver_storage(),1);ui_test_submit_input();assert(wash_app_save_busy(ui_test_driver_app()));assert(ui_test_operations_state().input_overlay);close_native_input();
 show_native_input(input,NULL);lv_obj_t *new_overlay=ui_test_operations_state().input_overlay;
 wash_storage_test_block(ui_test_driver_storage(),0);finish();assert(ui_test_operations_state().input_overlay==new_overlay&&value(input->input_address)==3);close_native_input();
 /* Failed navigation must keep the real input and its pending save current. */
 assert(!ui_show_screen("Home"));pump(150);
 show_native_input(input,NULL);
 lv_textarea_set_text(ui_test_operations_state().input_textarea,"2");
 wash_storage_test_block(ui_test_driver_storage(),1);ui_test_submit_input();
 assert(wash_app_save_busy(ui_test_driver_app()));
 assert(wash_storage_test_wait_blocked(ui_test_driver_storage(),500));
 lv_obj_t *saving_overlay=ui_test_operations_state().input_overlay;
 uint64_t saving_generation=ui_navigation_generation();
 assert(ui_navigation_load(ui_navigation_current_model()).status==UI_NAVIGATION_NOOP);
 assert(ui_test_operations_state().input_overlay==saving_overlay&&ui_navigation_generation()==saving_generation);
 ui_test_navigation_fail_subscription(MB_ERR_INTERNAL);
 assert(ui_navigation_load(ui_navigation_find("刷组选择340")).status==UI_NAVIGATION_ERROR);
 assert(ui_test_operations_state().input_overlay==saving_overlay&&lv_obj_is_valid(saving_overlay));
 assert(ui_navigation_generation()==saving_generation);
 ui_test_navigation_fail_subscription(MB_OK);
 wash_storage_test_block(ui_test_driver_storage(),0);finish();
 assert(value(input->input_address)==2&&!ui_test_operations_state().input_overlay);
 assert(ui_navigation_current_model()==ui_navigation_find("Home"));
 puts("failed navigation and same-page NOOP preserve the pending input save");
 local_value_display_integration();
 password_integration();
 alarm_integration();
 pulse_survives_navigation();
 /* A pulse final stage must survive page changes and shutdown. */
 ui_generated_control_action_t pulse={0};pulse.kind=UI_CONTROL_ACTION_LOCAL_BIT;pulse.register_id=UI_LOCAL_REGISTER_RW;pulse.address=777;pulse.operation=UI_ACTION_OP_ON_PULSE;pulse.pulse_ms=5000;
 wash_setting_t on={777,1};assert(!ui_test_submit_local_changes(&on,1));finish();assert(!ui_test_apply_local_pulse(&pulse,1,0,1));assert(ui_test_operations_state().local_pulses);
 wash_storage_test_fail(ui_test_driver_storage(),SQLITE_FULL);
 assert(ui_flush_persistence_checked()!=0);
 assert(!ui_test_operations_state().local_pulses);
 wash_storage_test_fail(ui_test_driver_storage(),0);
 ui_test_driver_stop();lv_deinit();
 wash_storage_snapshot_t *loaded = calloc(1, sizeof(*loaded)); assert(loaded);
 wash_storage_t *reopened = NULL;
 assert(!wash_storage_start(&reopened,db,"","",(unsigned)ui_generated_alarm_count,loaded));
 assert(loaded->has_lock_password&&wash_password_matches("00123456",&loaded->lock_password));
 assert(loaded->alarm_count == 1 && loaded->alarms[0].id == 1);
 assert(!loaded->alarms[0].active && loaded->alarms[0].restored_at != 0);
 assert(!wash_storage_stop(reopened,2000)); free(loaded); unlink(db); rmdir(dir);

 puts("UI storage and alarm integration tests passed");return 0;
}
