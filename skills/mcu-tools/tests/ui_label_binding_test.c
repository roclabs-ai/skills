#include "ui/ui_common.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

LV_FONT_DECLARE(ui_font_cjk_16);
LV_FONT_DECLARE(ui_font_home_20);

static uint32_t pixels[1024 * 12];
static uint32_t ticks(void) { return 0U; }
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *data)
{
    (void)area; (void)data;
    lv_display_flush_ready(display);
}
static void text_is(lv_obj_t *label, const char *expected)
{
    assert(strcmp(lv_label_get_text(label), expected) == 0);
}
static void font_is(lv_obj_t *label, const lv_font_t *expected)
{
    assert(lv_obj_get_style_text_font(label, 0) == expected);
}

static void small_text_font_fallback(void)
{
    ui_common_set_language(UI_LANGUAGE_EN);
    const lv_font_t *font = ui_common_small_text_font();
    assert(font != &lv_font_montserrat_14 && font->fallback == &ui_font_cjk_16);
    assert(font->line_height == lv_font_montserrat_14.line_height);
    assert(font->base_line == lv_font_montserrat_14.base_line);
    assert(font->dsc == lv_font_montserrat_14.dsc);
    assert(font->get_glyph_bitmap == lv_font_montserrat_14.get_glyph_bitmap);
    assert(lv_font_montserrat_14.fallback == NULL);
    lv_font_glyph_dsc_t missing = {0};
    int original_found = lv_font_get_glyph_dsc(&lv_font_montserrat_14, &missing, 0xFF01U, 0);
    assert(!original_found || missing.is_placeholder);
    printf("U+FF01 before fallback: found=%d placeholder=%u\n",
           original_found, (unsigned)missing.is_placeholder);
    for(uint32_t codepoint = 32U; codepoint <= 126U; ++codepoint) {
        lv_font_glyph_dsc_t actual = {0}, original = {0};
        assert(lv_font_get_glyph_dsc(font, &actual, codepoint, 'A'));
        assert(lv_font_get_glyph_dsc(&lv_font_montserrat_14, &original, codepoint, 'A'));
        assert(!actual.is_placeholder && actual.resolved_font == font);
        assert(actual.adv_w == original.adv_w && actual.box_w == original.box_w &&
               actual.box_h == original.box_h && actual.ofs_x == original.ofs_x &&
               actual.ofs_y == original.ofs_y && actual.gid.index == original.gid.index);
    }
    const uint32_t punctuation[] = {0xFF01U, 0x00B7U};
    for(size_t i = 0; i < sizeof(punctuation) / sizeof(punctuation[0]); ++i) {
        lv_font_glyph_dsc_t glyph = {0};
        assert(lv_font_get_glyph_dsc(font, &glyph, punctuation[i], 0));
        assert(!glyph.is_placeholder && glyph.resolved_font == &ui_font_cjk_16);
        printf("U+%04X after fallback: found=1 placeholder=0 resolved=ui_font_cjk_16\n",
               (unsigned)punctuation[i]);
    }
    ui_common_set_language(UI_LANGUAGE_ZH);
    assert(ui_common_small_text_font() == &ui_font_cjk_16);
    ui_common_set_language(UI_LANGUAGE_ES);
    assert(ui_common_small_text_font() == &ui_font_cjk_16);
    ui_common_set_language(UI_LANGUAGE_EN);
    assert(ui_common_small_text_font() == font);
}

typedef struct {
    int value;
    unsigned calls;
    int refresh_self;
    const lv_font_t *managed_font;
} value_t;

static void refresh_value(lv_obj_t *label, void *user_data)
{
    value_t *value = user_data;
    char text[48];
    ++value->calls;
    snprintf(text, sizeof(text), "%s %d", localized3("数值", "Value", "Valor"), value->value);
    lv_label_set_text(label, text);
    if(value->managed_font) lv_obj_set_style_text_font(label, value->managed_font, 0);
    if(value->refresh_self) ui_common_refresh_label(label);
}

static void static_and_font_bindings(void)
{
    lv_obj_t *root = lv_obj_create(lv_screen_active());
    lv_obj_t *label = lv_label_create(root);
    ui_common_set_language(UI_LANGUAGE_EN);
    bind_language3(label, "中文", "English", "Español", 0);
    assert(ui_common_binding_count() == 1U);
    text_is(label, "English");
    font_is(label, ui_common_small_text_font());
    ui_common_set_language(UI_LANGUAGE_ZH);
    text_is(label, "中文");
    font_is(label, &ui_font_cjk_16);
    ui_common_set_language(UI_LANGUAGE_ES);
    text_is(label, "Español");
    font_is(label, &ui_font_cjk_16);

    ui_common_update_label(label, "保存", "Save", NULL);
    text_is(label, "Save");
    ui_common_set_language(UI_LANGUAGE_ZH);
    text_is(label, "保存");
    bind_language3(label, "中文", "Home", "Inicio", 100);
    assert(ui_common_binding_count() == 1U);
    font_is(label, &ui_font_home_20);
    ui_common_set_language(UI_LANGUAGE_EN);
    font_is(label, &lv_font_montserrat_18);
    ui_common_set_language(UI_LANGUAGE_ES);
    font_is(label, &ui_font_cjk_16);

    static const int sizes[] = {1, 8, 16, 17, 21, 22, 72, 73, -1};
    ui_common_set_language(UI_LANGUAGE_EN);
    const lv_font_t *small = ui_common_small_text_font();
    const lv_font_t *expected[] = {
        &lv_font_montserrat_24, small, small,
        &lv_font_montserrat_18, &lv_font_montserrat_18, &lv_font_montserrat_24,
        &lv_font_montserrat_24, small, small
    };
    ui_common_set_language(UI_LANGUAGE_EN);
    for(size_t i = 0U; i < sizeof(sizes) / sizeof(sizes[0]); ++i) {
        bind_language3(label, "中文", "Size", "Tamaño", sizes[i]);
        font_is(label, expected[i]);
        assert(ui_common_binding_count() == 1U);
    }
    lv_obj_delete(root);
    assert(ui_common_binding_count() == 0U);
}

static void dynamic_content_and_replacement(void)
{
    lv_obj_t *root = lv_obj_create(lv_screen_active());
    lv_obj_t *label = lv_label_create(root);
    value_t first = {.value = 7}, second = {.value = 42, .refresh_self = 1};
    ui_common_set_language(UI_LANGUAGE_EN);
    bind_language3(label, "0", "0", "0", 14);
    assert(ui_common_bind_dynamic_label(label, refresh_value, &first, 18, UI_LABEL_FONT_AUTO) == 0);
    assert(ui_common_binding_count() == 1U && first.calls == 1U);
    text_is(label, "Value 7");
    font_is(label, &lv_font_montserrat_18);
    first.value = 9;
    ui_common_refresh_label(label);
    text_is(label, "Value 9");
    assert(first.calls == 2U);
    ui_common_set_language(UI_LANGUAGE_ZH);
    text_is(label, "数值 9");
    font_is(label, &ui_font_cjk_16);
    ui_common_set_language(UI_LANGUAGE_ES);
    text_is(label, "Valor 9");
    font_is(label, &ui_font_cjk_16);
    first.value = 10;
    ui_common_set_language(UI_LANGUAGE_ES);
    text_is(label, "Valor 10");
    ui_common_update_label(label, "0", "0", "0");
    text_is(label, "Valor 10");
    unsigned first_calls = first.calls;

    assert(ui_common_bind_dynamic_label(label, refresh_value, &second, 1, UI_LABEL_FONT_AUTO) == 0);
    assert(second.calls == 1U && first.calls == first_calls && ui_common_binding_count() == 1U);
    text_is(label, "Valor 42");
    ui_common_set_language(UI_LANGUAGE_EN);
    text_is(label, "Value 42");
    font_is(label, &lv_font_montserrat_24);
    assert(second.calls == 2U);
    set_bound_label_font_size(label, 18);
    text_is(label, "Value 42");
    font_is(label, &lv_font_montserrat_18);
    assert(second.calls == 3U);

    bind_language3(label, "静态", "Static", "Estático", 0);
    assert(ui_common_binding_count() == 1U);
    ui_common_set_language(UI_LANGUAGE_ES);
    text_is(label, "Estático");
    assert(second.calls == 3U);
    ui_common_unregister_label(label);
    assert(ui_common_binding_count() == 0U);
    lv_label_set_text(label, "Detached");
    ui_common_set_language(UI_LANGUAGE_ZH);
    ui_common_refresh_label(label);
    text_is(label, "Detached");

    second.refresh_self = 0;
    second.managed_font = &lv_font_montserrat_24;
    assert(ui_common_bind_dynamic_label(label, refresh_value, &second, 14, UI_LABEL_FONT_KEEP) == 0);
    font_is(label, &lv_font_montserrat_24);
    second.managed_font = NULL;
    ui_common_set_language(UI_LANGUAGE_ES);
    font_is(label, &lv_font_montserrat_24);
    text_is(label, "Valor 42");
    set_bound_label_font_size(label, 18);
    font_is(label, &ui_font_cjk_16);
    text_is(label, "Valor 42");
    ui_common_set_language(UI_LANGUAGE_EN);
    font_is(label, &lv_font_montserrat_18);

    assert(ui_common_bind_dynamic_label(NULL, refresh_value, &first, 14, UI_LABEL_FONT_AUTO) == -1);
    assert(ui_common_bind_dynamic_label(label, NULL, &first, 14, UI_LABEL_FONT_AUTO) == -1);
    assert(ui_common_bind_dynamic_label(label, refresh_value, &first, 14, (ui_label_font_mode_t)7) == -1);
    assert(ui_common_binding_count() == 1U);
    lv_obj_delete(root);
    assert(ui_common_binding_count() == 0U);
}

static void deleted_labels_do_not_survive(void)
{
    lv_obj_t *root = lv_obj_create(lv_screen_active());
    for(unsigned i = 0U; i < 64U; ++i) {
        lv_obj_t *label = lv_label_create(root);
        bind_language3(label, "旧", "Old", "Anterior", 0);
        lv_obj_delete(label);
        assert(ui_common_binding_count() == 0U);
        /* Even if LVGL reuses the address, the fresh label is unbound. */
        label = lv_label_create(root);
        lv_label_set_text(label, "Fresh");
        ui_common_set_language((ui_language_t)(i % 3U));
        text_is(label, "Fresh");
        assert(ui_common_binding_count() == 0U);
        bind_language3(label, "新", "New", "Nuevo", 0);
        assert(ui_common_binding_count() == 1U);
        lv_obj_delete(label);
    }
    ui_common_compact_bindings();
    assert(ui_common_binding_count() == 0U);
    lv_obj_delete(root);
}

#define GROWTH_LABELS 300U
typedef struct {
    lv_obj_t *root, *victim, *replacement;
    lv_obj_t *labels[GROWTH_LABELS];
    value_t values[GROWTH_LABELS];
    value_t replaced_value;
    unsigned calls;
    int armed;
} mutation_t;

static void mutate_bindings(lv_obj_t *label, void *user_data)
{
    mutation_t *state = user_data;
    ++state->calls;
    lv_label_set_text(label, "Mutation");
    if(!state->armed) return;
    state->armed = 0;
    lv_obj_delete(state->victim);
    state->victim = NULL;
    ui_common_compact_bindings();
    for(size_t i = 0U; i < GROWTH_LABELS; ++i) {
        state->labels[i] = lv_label_create(state->root);
        state->values[i].value = (int)i;
        assert(ui_common_bind_dynamic_label(state->labels[i], refresh_value,
            &state->values[i], 14, UI_LABEL_FONT_AUTO) == 0);
    }
    state->replaced_value.value = 99;
    assert(ui_common_bind_dynamic_label(state->replacement, refresh_value,
        &state->replaced_value, 14, UI_LABEL_FONT_AUTO) == 0);
    lv_obj_delete(label);
    ui_common_compact_bindings();
}

static void callbacks_can_grow_replace_and_delete(void)
{
    mutation_t state = {0};
    value_t victim = {.value = 3};
    state.root = lv_obj_create(lv_screen_active());
    lv_obj_t *mutator = lv_label_create(state.root);
    ui_common_set_language(UI_LANGUAGE_EN);
    assert(ui_common_bind_dynamic_label(mutator, mutate_bindings, &state, 14, UI_LABEL_FONT_AUTO) == 0);
    state.victim = lv_label_create(state.root);
    assert(ui_common_bind_dynamic_label(state.victim, refresh_value, &victim, 14, UI_LABEL_FONT_AUTO) == 0);
    state.replacement = lv_label_create(state.root);
    bind_language3(state.replacement, "0", "0", "0", 14);
    state.armed = 1;
    ui_common_set_language(UI_LANGUAGE_ES);
    assert(state.calls == 2U && victim.calls == 1U);
    assert(state.replaced_value.calls == 1U);
    text_is(state.replacement, "Valor 99");
    assert(ui_common_binding_count() == GROWTH_LABELS + 1U);
    for(size_t i = 0U; i < GROWTH_LABELS; ++i) {
        char expected[48];
        snprintf(expected, sizeof(expected), "Valor %u", (unsigned)i);
        text_is(state.labels[i], expected);
        assert(state.values[i].calls == 1U);
    }
    ui_common_set_language(UI_LANGUAGE_ZH);
    assert(state.replaced_value.calls == 2U);
    for(size_t i = 0U; i < GROWTH_LABELS; ++i) {
        char expected[48];
        snprintf(expected, sizeof(expected), "数值 %u", (unsigned)i);
        text_is(state.labels[i], expected);
        assert(state.values[i].calls == 2U);
        font_is(state.labels[i], &ui_font_cjk_16);
    }
    lv_obj_delete(state.root);
    assert(ui_common_binding_count() == 0U);
}

static void shutdown_detaches_live_labels(void)
{
    lv_obj_t *root = lv_obj_create(lv_screen_active());
    lv_obj_t *label = lv_label_create(root);
    bind_language3(label, "中文", "English", "Español", 0);
    ui_common_shutdown();
    assert(ui_common_binding_count() == 0U);
    lv_label_set_text(label, "Detached");
    ui_common_set_language(UI_LANGUAGE_EN);
    text_is(label, "Detached");
    bind_language3(label, "重开", "Reopened", "Reabierto", 0);
    assert(ui_common_binding_count() == 1U);
    text_is(label, "Reopened");
    lv_obj_delete(root);
    assert(ui_common_binding_count() == 0U);
}

int main(void)
{
    lv_init();
    lv_tick_set_cb(ticks);
    lv_display_t *display = lv_display_create(1024, 600);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    small_text_font_fallback();
    static_and_font_bindings();
    dynamic_content_and_replacement();
    deleted_labels_do_not_survive();
    callbacks_can_grow_replace_and_delete();
    shutdown_detaches_live_labels();
    ui_common_shutdown();
    lv_deinit();
    puts("PASS: static/dynamic labels, languages, current-value refresh, fonts, replacement, deletion and callback-safe table growth");
    return 0;
}
