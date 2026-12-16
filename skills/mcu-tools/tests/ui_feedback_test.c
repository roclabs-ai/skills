#include "ui/ui_feedback.h"
#include "lvgl.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static uint32_t ticks;
static uint32_t pixels[1024 * 12];
static uint32_t test_ticks(void) { return ticks; }
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data)
{
    (void)area; (void)data;
    lv_display_flush_ready(display);
}
static ui_feedback_state_t current(void)
{
    ui_feedback_state_t state;
    ui_feedback_get_state(&state);
    return state;
}
static void advance(uint32_t milliseconds)
{
    ticks += milliseconds;
    lv_timer_handler();
}
static void check_glyphs(lv_obj_t *label)
{
    const unsigned char *text = (const unsigned char *)lv_label_get_text(label);
    const lv_font_t *font = lv_obj_get_style_text_font(label, 0);
    while(*text) {
        uint32_t codepoint = *text++;
        unsigned remaining = 0;
        if(codepoint >= 0xF0) { codepoint &= 7U; remaining = 3U; }
        else if(codepoint >= 0xE0) { codepoint &= 15U; remaining = 2U; }
        else if(codepoint >= 0xC0) { codepoint &= 31U; remaining = 1U; }
        while(remaining--) codepoint = (codepoint << 6) | (*text++ & 63U);
        lv_font_glyph_dsc_t glyph = {0};
        if(codepoint >= 32U && (!lv_font_get_glyph_dsc(font, &glyph, codepoint, 0) || glyph.is_placeholder)) {
            fprintf(stderr, "Missing feedback glyph U+%04X in %s\n", codepoint, lv_label_get_text(label));
            assert(0);
        }
    }
}

int main(void)
{
    wash_ops_receipt_t receipt = {0};
    receipt.status = WASH_OPS_BUSY;
    snprintf(receipt.reason, sizeof(receipt.reason), "storage_busy");
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_STORAGE_BUSY);
    snprintf(receipt.reason, sizeof(receipt.reason), "result_full");
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_BUSY);
    snprintf(receipt.reason, sizeof(receipt.reason), "write_not_available");
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_WRITE_DISABLED);
    receipt.reason[0] = 0;
    receipt.status = WASH_OPS_RANGE;
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_RANGE);
    receipt.status = WASH_OPS_MACHINE;
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_MACHINE);
    receipt.step_count = 2;
    receipt.steps[0] = (wash_ops_step_receipt_t){.point_id = 1, .state = -1, .error = MB_ERR_EXCEPTION, .exception_code = 2};
    receipt.steps[1] = (wash_ops_step_receipt_t){.point_id = 2, .state = -2, .error = MB_ERR_TIMEOUT};
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_WRITE_TIMEOUT);
    receipt.step_count = 1;
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_WRITE_ADDRESS);
    receipt.steps[0].state = -3;
    receipt.steps[0].exception_code = 0;
    receipt.steps[0].error = MB_ERR_QUEUE_FULL;
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_BUSY);
    receipt.steps[0].point_id = -1;
    assert(ui_feedback_operation_message(&receipt) == UI_FEEDBACK_MSG_SAVE_FAILED);
    lv_init();
    lv_tick_set_cb(test_ticks);
    lv_display_t *display = lv_display_create(1024, 600);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    ui_feedback_init(0);

    assert(ui_feedback_show(UI_FEEDBACK_PENDING, UI_FEEDBACK_MSG_PROCESSING, 101));
    assert(current().duration_ms == 0U && current().visible);
    assert(lv_obj_get_child_count(lv_layer_top()) == 1U);
    lv_obj_t *label = lv_obj_get_child(lv_layer_top(), 0);
    lv_obj_update_layout(label);
    assert(lv_obj_get_width(label) == 360);
    assert(lv_obj_get_y(label) == 66);
    assert(lv_label_get_long_mode(label) == LV_LABEL_LONG_WRAP);
    lv_screen_load(lv_obj_create(NULL));
    assert(current().visible && lv_obj_get_parent(label) == lv_layer_top());
    ui_feedback_clear_pending(102);
    assert(current().visible);
    advance(20000U);
    assert(current().visible);
    ui_feedback_clear_pending(101);
    assert(!current().visible);

    assert(ui_feedback_show(UI_FEEDBACK_ERROR, UI_FEEDBACK_MSG_COMMAND_FAILED, 201));
    assert(current().duration_ms == 3000U);
    assert(!ui_feedback_show(UI_FEEDBACK_PENDING, UI_FEEDBACK_MSG_SAVING, 202));
    assert(!ui_feedback_show(UI_FEEDBACK_INFO, UI_FEEDBACK_MSG_UNAVAILABLE, 0));
    assert(!ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, 203));
    assert(!ui_feedback_show(UI_FEEDBACK_ERROR, UI_FEEDBACK_MSG_COMMAND_FAILED, 201));
    uint32_t shown_at = current().shown_at_ms;
    ui_feedback_set_language(1);
    assert(strcmp(current().text, "操作未完成") == 0);
    ui_feedback_set_language(2);
    assert(strcmp(current().text, "Operación incompleta") == 0);
    assert(current().shown_at_ms == shown_at);
    advance(2999U);
    assert(current().visible);
    advance(1U);
    assert(!current().visible);
    assert(!ui_feedback_show(UI_FEEDBACK_ERROR, UI_FEEDBACK_MSG_COMMAND_FAILED, 201));
    assert(!ui_feedback_show(UI_FEEDBACK_PENDING, UI_FEEDBACK_MSG_PROCESSING, 201));
    assert(ui_feedback_show(UI_FEEDBACK_UNKNOWN, UI_FEEDBACK_MSG_RESULT_UNKNOWN, 202));
    assert(current().duration_ms == 3000U);
    advance(3000U);
    assert(!current().visible);

    assert(ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, 203));
    assert(current().duration_ms == 1500U);
    ui_feedback_clear_pending(203);
    assert(current().visible);
    advance(1499U);
    assert(current().visible);
    advance(1U);
    assert(!current().visible);
    assert(!ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, 203));
    assert(ui_feedback_show(UI_FEEDBACK_INFO, UI_FEEDBACK_MSG_UNAVAILABLE, 0));
    advance(1500U);
    assert(!current().visible);

    ui_feedback_init(0);
    for(uint64_t id = 1U; id <= UI_FEEDBACK_COMPLETED_CAPACITY; ++id)
        assert(ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, id));
    assert(!ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, 1U));
    assert(ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, 33U));
    assert(ui_feedback_show(UI_FEEDBACK_SAVED, UI_FEEDBACK_MSG_SETTINGS_SAVED, 1U));
    assert(lv_obj_get_child_count(lv_layer_top()) == 1U);

    char custom[] = "Legacy message";
    assert(ui_feedback_show_text(UI_FEEDBACK_INFO, custom, 0));
    custom[0] = 'X';
    assert(strcmp(current().text, "Legacy message") == 0);
    ui_feedback_set_language(1);
    assert(strcmp(current().text, "Legacy message") == 0);
    char long_text[601];
    for(size_t i = 0U; i < 200U; ++i) memcpy(long_text + i * 3U, "中", 3U);
    long_text[600] = '\0';
    assert(ui_feedback_show_text(UI_FEEDBACK_INFO, long_text, 0));
    assert(strlen(current().text) == 381U);
    assert(!ui_feedback_show_text(UI_FEEDBACK_INFO, NULL, 0));
    assert(!ui_feedback_show(UI_FEEDBACK_INFO, UI_FEEDBACK_MSG_NONE, 0));

    for(int language = 0; language < 3; ++language) {
        ui_feedback_set_language(language);
        for(int message = UI_FEEDBACK_MSG_VERIFYING; message < UI_FEEDBACK_MSG_COUNT; ++message) {
            assert(ui_feedback_show(UI_FEEDBACK_INFO, (ui_feedback_message_t)message, 0));
            check_glyphs(lv_obj_get_child(lv_layer_top(), 0));
            lv_obj_t *translated = lv_obj_get_child(lv_layer_top(), 0);
            lv_obj_update_layout(translated);
            assert(lv_obj_get_y(translated) >= 0);
            assert(lv_obj_get_y(translated) + lv_obj_get_height(translated) <= 600);
        }
    }

    /* Signed/unsigned tick rollover does not extend a finite message. */
    ui_feedback_init(0);
    ticks = UINT32_MAX - 749U;
    assert(ui_feedback_show(UI_FEEDBACK_INFO, UI_FEEDBACK_MSG_PROCESSING, 0));
    advance(1499U);
    assert(current().visible);
    advance(1U);
    assert(!current().visible);
    ui_feedback_shutdown();
    assert(lv_obj_get_child_count(lv_layer_top()) == 0U);
    lv_deinit();
    puts("PASS: single top-layer feedback, priority, lifetimes, operation matching, bounded dedup, languages, UTF-8 copy and tick rollover");
    return 0;
}
