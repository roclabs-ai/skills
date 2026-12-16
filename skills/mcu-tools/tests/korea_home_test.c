#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ui/korea_home.h"
#include "ui/korea_home_status.h"
#include "ui/ui_common.h"
#include "ui/ui_feedback.h"

static unsigned called;
static korea_home_point_id_t last_point;
static lv_point_t pointer_position;
static lv_indev_state_t pointer_state = LV_INDEV_STATE_RELEASED;
static void read_pointer(lv_indev_t *input, lv_indev_data_t *data)
{
    (void)input;
    data->point = pointer_position;
    data->state = pointer_state;
}
static void tap(lv_indev_t *input, lv_obj_t *object)
{
    lv_area_t area;
    lv_obj_update_layout(object);
    lv_obj_get_coords(object, &area);
    pointer_position.x = (area.x1 + area.x2) / 2;
    pointer_position.y = (area.y1 + area.y2) / 2;
    pointer_state = LV_INDEV_STATE_PRESSED; lv_indev_read(input);
    pointer_state = LV_INDEV_STATE_RELEASED; lv_indev_read(input);
}


static int capture_action(void *ctx, const korea_home_point_t *point)
{
    (void)ctx;
    ++called;
    last_point = point->id;
    return 0;
}

static void save_snapshot_if_requested(lv_obj_t *screen)
{
    const char *path = getenv("KOREA_HOME_TEST_SCREENSHOT");
    if(path == NULL) return;
    lv_draw_buf_t *shot = lv_snapshot_take(screen, LV_COLOR_FORMAT_RGB888);
    assert(shot != NULL);
    FILE *file = fopen(path, "wb");
    assert(file != NULL);
    fprintf(file, "P6\n%u %u\n255\n", (unsigned)shot->header.w, (unsigned)shot->header.h);
    for(uint32_t y=0; y<shot->header.h; ++y) {
        const uint8_t *row = shot->data + (size_t)y * shot->header.stride;
        for(uint32_t x=0; x<shot->header.w; ++x) {
            fputc(row[x*3+2],file); fputc(row[x*3+1],file); fputc(row[x*3],file);
        }
    }
    assert(fclose(file)==0);
    lv_draw_buf_destroy(shot);
}

static void labels_fit(lv_obj_t *object)
{
    if(lv_obj_check_type(object, &lv_label_class)) {
        const char *text = lv_label_get_text(object);
        const lv_font_t *font = lv_obj_get_style_text_font(object, 0);
        lv_point_t size;
        lv_text_get_size(&size, text, font, 0, 0, 32000, LV_TEXT_FLAG_NONE);
        if(size.x > lv_obj_get_width(object)) {
            fprintf(stderr, "Clipped label: %s (%d > %d)\n", text,
                    (int)size.x, (int)lv_obj_get_width(object));
            assert(size.x <= lv_obj_get_width(object));
        }
    }
    for(uint32_t i=0; i<lv_obj_get_child_count(object); ++i)
        labels_fit(lv_obj_get_child(object, (int32_t)i));
}

static lv_obj_t *button_label(korea_home_point_id_t point)
{
    lv_obj_t *button = korea_home_test_button(point);
    lv_obj_t *container = lv_obj_get_child(button, 1);
    return lv_obj_get_child(container, 0);
}

static const char *button_text(korea_home_point_id_t point)
{
    return lv_label_get_text(button_label(point));
}

int main(void)
{
    static const uint16_t address[] = {301,302,303,304,305,306,307,308,309,310,345,310,311,502};
    static const korea_home_point_id_t commands[] = {KOREA_HOME_START,KOREA_HOME_CANCEL,
        KOREA_HOME_PAUSE,KOREA_HOME_RESET,KOREA_HOME_MANUAL_AUTO,KOREA_HOME_CLEAR_COUNT,
        KOREA_HOME_RESET_ALARM,KOREA_HOME_MODE_1,KOREA_HOME_MODE_2,KOREA_HOME_MODE_3,KOREA_HOME_MODE_4};
    lv_init();
    lv_display_t *display = lv_display_create(1024, 600);
    assert(display != NULL);
    lv_indev_t *input = lv_indev_create();
    assert(input != NULL);
    lv_indev_set_type(input, LV_INDEV_TYPE_POINTER);
    lv_indev_set_display(input, display);
    lv_indev_set_read_cb(input, read_pointer);
    ui_common_set_language(UI_LANGUAGE_ZH);
    ui_feedback_init(UI_LANGUAGE_ZH);
    lv_obj_t *screen = korea_home_create();
    assert(screen != NULL);
    lv_screen_load(screen);
    lv_obj_update_layout(screen);
    assert(korea_home_point((korea_home_point_id_t)-1) == NULL);
    assert(korea_home_point(KOREA_HOME_POINT_COUNT) == NULL);
    for(unsigned i=0;i<KOREA_HOME_POINT_COUNT;++i) {
        const korea_home_point_t *p=korea_home_point((korea_home_point_id_t)i);
        assert(p && p->id==(korea_home_point_id_t)i && p->number==address[i]);
        assert(p->area==(i<11 ? KOREA_HOME_COIL : KOREA_HOME_INPUT_REGISTER));
        assert(p->writable==(i<11));
        assert(p->words==(i==KOREA_HOME_MACHINE_NUMBER ? 2 : 1));
    }
    assert(strcmp(korea_home_point(KOREA_HOME_START)->source_variable,"设备2_读写00301")==0);
    assert(strcmp(korea_home_point(KOREA_HOME_MACHINE_NUMBER)->source_variable,"设备2_只读3DUB0502")==0);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_WASH_COUNT)),"0")==0);
    lv_obj_t *running_status = korea_home_test_value(KOREA_HOME_RUNNING_STATUS);
    assert(strcmp(lv_label_get_text(running_status), "—") == 0);
    korea_home_set_status_display(KOREA_STATUS_DISPLAY_ORIGINAL);
    assert(strcmp(lv_label_get_text(running_status), "底喷") == 0);
    assert(strcmp(lv_label_get_text(korea_home_test_alarm_label()), "") == 0);
    ui_common_set_language(UI_LANGUAGE_EN);
    assert(strcmp(lv_label_get_text(running_status), "Bottom spray") == 0);
    ui_common_set_language(UI_LANGUAGE_ZH);
    korea_home_set_status_display(KOREA_STATUS_DISPLAY_RAW);
    assert(strcmp(lv_label_get_text(korea_home_test_alarm_label()),"暂无数据")==0);
    assert(lv_obj_send_event(korea_home_test_button(KOREA_HOME_START),LV_EVENT_CLICKED,NULL)==LV_RESULT_OK);
    ui_feedback_state_t feedback;
    ui_feedback_get_state(&feedback);
    assert(feedback.visible && feedback.kind == UI_FEEDBACK_ERROR &&
           strcmp(feedback.text,"设备未连接")==0 && called==0);

    korea_home_set_action_handler(capture_action,NULL);
    for(unsigned i=0;i<sizeof(commands)/sizeof(commands[0]);++i) {
        tap(input, korea_home_test_button(commands[i]));
        assert(last_point==commands[i] && called==i+1);
    }
    /* Submitting a request alone must not create feedback from the device. */
    assert(strcmp(button_text(KOREA_HOME_MODE_1),"模式1")==0);
    assert(lv_obj_has_flag(korea_home_test_state_image(KOREA_HOME_MODE_1),LV_OBJ_FLAG_HIDDEN));
    for(korea_home_point_id_t mode = KOREA_HOME_MODE_1; mode <= KOREA_HOME_MODE_4; ++mode)
        assert(lv_color_eq(lv_obj_get_style_text_color(button_label(mode), 0), lv_color_hex(0xff8000)));

    korea_home_snapshot_t snapshot={0};
    for(korea_home_point_id_t mode = KOREA_HOME_MODE_1; mode <= KOREA_HOME_MODE_4; ++mode) {
        snapshot.valid[mode] = 1;
        snapshot.value[mode] = 1;
    }
    snapshot.valid[KOREA_HOME_START]=1; snapshot.value[KOREA_HOME_START]=1;
    snapshot.valid[KOREA_HOME_WASH_COUNT]=1; snapshot.value[KOREA_HOME_WASH_COUNT]=12345;
    snapshot.valid[KOREA_HOME_RUNNING_STATUS]=1; snapshot.value[KOREA_HOME_RUNNING_STATUS]=12;
    snapshot.valid[KOREA_HOME_MACHINE_NUMBER]=1; snapshot.value[KOREA_HOME_MACHINE_NUMBER]=4000000000U;
    korea_home_update(&snapshot);
    assert(strcmp(button_text(KOREA_HOME_MODE_1),"模式1 ✓")==0);
    lv_obj_t *mode_label = button_label(KOREA_HOME_MODE_1);
    lv_font_glyph_dsc_t checkmark;
    assert(lv_font_get_glyph_dsc(lv_obj_get_style_text_font(mode_label, 0), &checkmark, 0x2713, 0));
    assert(!checkmark.is_placeholder);
    for(korea_home_point_id_t mode = KOREA_HOME_MODE_1; mode <= KOREA_HOME_MODE_4; ++mode)
        assert(lv_color_eq(lv_obj_get_style_text_color(button_label(mode), 0), lv_color_hex(0xff0000)));
    assert(strcmp(button_text(KOREA_HOME_START),"启动中")==0);
    assert(!lv_obj_has_flag(korea_home_test_state_image(KOREA_HOME_MODE_1),LV_OBJ_FLAG_HIDDEN));
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_WASH_COUNT)),"12345")==0);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_RUNNING_STATUS)),"状态 12")==0);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_MACHINE_NUMBER)),"4000000000")==0);
    snapshot.value[KOREA_HOME_MODE_2] = 0;
    korea_home_update(&snapshot);
    lv_obj_update_layout(screen); labels_fit(screen);
    save_snapshot_if_requested(screen);
    ui_common_set_language(UI_LANGUAGE_EN);
    assert(strcmp(button_text(KOREA_HOME_MODE_1),"Mode 1 ✓")==0);
    assert(strcmp(button_text(KOREA_HOME_START),"Starting")==0);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_RUNNING_STATUS)),"Status 12")==0);
    assert(strcmp(lv_label_get_text(korea_home_test_alarm_label()),"No data")==0);
    lv_obj_update_layout(screen); labels_fit(screen);
    for(korea_home_point_id_t mode = KOREA_HOME_MODE_1; mode <= KOREA_HOME_MODE_4; ++mode)
        snapshot.value[mode] = 0;
    korea_home_update(&snapshot);
    for(korea_home_point_id_t mode = KOREA_HOME_MODE_1; mode <= KOREA_HOME_MODE_4; ++mode)
        assert(lv_color_eq(lv_obj_get_style_text_color(button_label(mode), 0), lv_color_hex(0xff8000)));
    /* Source-order descriptions are only shown for explicitly simulated data. */
    assert(korea_home_status_count == 14);
    korea_home_set_simulated_status_labels(1);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_RUNNING_STATUS)),"12  Paused")==0);
    for(size_t i = 0; i < korea_home_status_count; ++i) {
        const korea_home_status_t *status = &korea_home_statuses[i];
        char expected[128];
        assert(korea_home_status_find(status->value) == status);
        snapshot.value[KOREA_HOME_RUNNING_STATUS] = status->value;
        for(int language = 0; language < 2; ++language) {
            ui_common_set_language(language ? UI_LANGUAGE_EN : UI_LANGUAGE_ZH);
            korea_home_update(&snapshot);
            snprintf(expected, sizeof(expected), "%u  %s", (unsigned)status->value,
                     language ? status->en : status->zh);
            assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_RUNNING_STATUS)), expected) == 0);
            lv_obj_update_layout(screen); labels_fit(screen);
        }
    }
    assert(korea_home_status_find(99) == NULL);
    snapshot.value[KOREA_HOME_RUNNING_STATUS] = 99;
    korea_home_update(&snapshot);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_RUNNING_STATUS)),"Status 99")==0);
    korea_home_set_simulated_status_labels(0);
    snapshot.value[KOREA_HOME_RUNNING_STATUS] = 12;
    korea_home_update(&snapshot);
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_RUNNING_STATUS)),"Status 12")==0);
    snapshot.valid[KOREA_HOME_MODE_2]=1; snapshot.value[KOREA_HOME_MODE_2]=2;
    snapshot.valid[KOREA_HOME_WASH_COUNT]=1; snapshot.value[KOREA_HOME_WASH_COUNT]=65536U;
    korea_home_update(&snapshot);
    assert(lv_obj_has_flag(korea_home_test_state_image(KOREA_HOME_MODE_2),LV_OBJ_FLAG_HIDDEN));
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_WASH_COUNT)),"—")==0);
    korea_home_update(NULL);
    assert(strcmp(button_text(KOREA_HOME_MODE_1),"Mode 1")==0);
    assert(lv_obj_has_flag(korea_home_test_state_image(KOREA_HOME_MODE_1),LV_OBJ_FLAG_HIDDEN));
    assert(strcmp(lv_label_get_text(korea_home_test_value(KOREA_HOME_MACHINE_NUMBER)),"0")==0);
    korea_home_set_alarm_text("Alarm");
    assert(strcmp(lv_label_get_text(korea_home_test_alarm_label()),"Alarm")==0);
    korea_home_set_alarm_text("");
    assert(strcmp(lv_label_get_text(korea_home_test_alarm_label()),"")==0);
    korea_home_update(NULL);
    assert(strcmp(lv_label_get_text(korea_home_test_alarm_label()),"No data")==0);
    ui_feedback_shutdown();
    ui_common_shutdown();
    lv_obj_delete(screen);
    lv_deinit();
    puts("Korea O2 home mapping, interaction, feedback and language checks passed");
    return 0;
}
