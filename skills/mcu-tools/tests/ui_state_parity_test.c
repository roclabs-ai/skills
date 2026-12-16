/* Original 20251212 .wcfg expectations, independent of the extraction/generation code.
 * Each UUID names HMI/Frame/Basic/<uuid>.wcfg; component IDs are SwitchInfo.
 * Text is from Tag/Statuses/TagStatus/Items/TagStatusLanguage (languages 1/2/3),
 * RGB/alpha from FontStyle/Font/FontColor, feedback from Indicator/.../Bit/Address.
 * CRLF is normalized to LF. Intentional translation corrections are explicit below.
 * No Modbus worker or transport is created by this test. */
#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_test_api.h"
#include "ui/ui_operations.h"
#include "ui/ui_navigation.h"
#include "ui/ui_render_internal.h"
#include "business/wash_catalog.h"
#include "ui/ui_local_state.h"
#include "ui/ui_common.h"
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
#include <assert.h>
#include <sys/stat.h>

typedef struct {
    const char *uuid, *component;
    int point_id;
    unsigned machine, text_changes, color_changes;
    const char *text[2][3];
    uint32_t rgb[2][3];
    uint8_t alpha[2][3];
} expected_state_t;

static const expected_state_t expected_states[] = {
    /* 刷组选择340 c8 */
    {"0106a886-646d-4638-ba91-074ddb200c88", "8", MB_COIL_257, 1, 1, 0,
     {{"侧刷开", "Side brush open", "Encender el cepillo lateral"}, {"侧刷关", "Side brush closed", "Encender el cepillo lateral"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 顶刷参数设置 c2 */
    {"0b6751cd-16d9-4fff-aeac-b9fa522aa0fd", "2", MB_COIL_251, 1, 0, 1,
     {{"顶刷旋转", "top brush\n rotation", "Rotar el \ncepillo superior"}, {"顶刷旋转", "top brush\n rotation", "Rotar el \ncepillo superior"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0x000000U}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 顶刷参数设置 c3 */
    {"0b6751cd-16d9-4fff-aeac-b9fa522aa0fd", "3", MB_COIL_253, 1, 0, 1,
     {{"顶刷升", "top brush\n rise", "Elevar el \ncepillo superior"}, {"顶刷升", "top brush\n rise", "Elevar el \ncepillo superior"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0x000000U}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 顶刷参数设置 c4 */
    {"0b6751cd-16d9-4fff-aeac-b9fa522aa0fd", "4", MB_COIL_254, 1, 0, 1,
     {{"顶刷降", "top brush \ndrop down", "Bajar del \ncepillo superior"}, {"顶刷降", "top brush \ndrop down", "Bajar del \ncepillo superior"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0x000000U}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 默认模式 c3 */
    {"4084ec9c-8581-4317-b2ad-b9b519dda7d2", "3", MB_COIL_314, 1, 1, 0,
     {{"不启动", "Do not start", "No iniciar"}, {"立即启动", "start", "Iniciar ahora"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 刷组选择360 c8 */
    {"7ed13fb9-a3f0-4e60-9f08-8b564e6d8028", "8", MB_COIL_257, 1, 1, 0,
     {{"侧刷开", "Side brush open", "Encender el \ncepillo lateral"}, {"侧刷关", "Side brush closed", "Encender el cepillo lateral"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 主界面 c16 */
    {"c5c9a9e2-f453-4568-b611-242d6f281ba4", "16", MB_COIL_239, 1, 1, 0,
     {{"后视镜躲避", "Mirror\nbypass", "Evitar espejo\nretrovisor"}, {"后视镜不躲", "Mirror\nbypass", "Evitar espejo\nretrovisor"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c7 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "7", MB_COIL_238, 1, 1, 0,
     {{"高光蜡启用", "Gloss wax ON", "Cera de altobrillo\nhabilitada"}, {"高光蜡关闭", "Gloss wax OFF", "Cera de altobrillo\nhabilitada"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c10 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "10", MB_COIL_234, 1, 1, 0,
     {{"轮刷启用", "Wheel brush ON", "Cepillo de rueda\nhabilitado"}, {"轮刷关闭", "Wheel brush OFF", "Cepillo de rueda\nhabilitado"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c9 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "9", MB_COIL_231, 1, 1, 0,
     {{"顶刷启用", "Top brush ON", "Cepillo superior\nhabilitado"}, {"顶刷关闭", "Top brush OFF", "Cepillo superior\nhabilitado"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c11 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "11", MB_COIL_232, 1, 1, 0,
     {{"侧刷启用", "Side brush ON", "Cepillo lateral\nhabilitado"}, {"侧刷关闭", "Side brush OFF", "Cepillo lateral\nhabilitado"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c12 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "12", MB_COIL_233, 1, 1, 0,
     {{"底喷启用", "Bottom spray ON", "Activación de\n inyección inferior"}, {"底喷关闭", "Bottom spray OFF", "Cierre de \npulverización inferior"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c4 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "4", MB_COIL_235, 1, 1, 0,
     {{"顶风启用", "Top blower ON", "Viento de frente\nhabilitado"}, {"顶风关闭", "Top blower OFF", "Viento de frente\nhabilitado"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c5 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "5", MB_COIL_236, 1, 1, 0,
     {{"RO水启用", "RO water ON", "Activación de\n agua RO"}, {"RO水关闭", "RO water OFF", "Agua RO \napagada"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c6 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "6", MB_COIL_237, 1, 1, 0,
     {{"泡沫启用", "Foam ON", "Burbujas\nhabilitadas"}, {"泡沫关闭", "Foam OFF", "Burbujas\nhabilitadas"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 取消选项 c8 */
    {"d2518794-d1a8-417e-93d8-196bba4995bf", "8", MB_COIL_239, 1, 1, 0,
     {{"后视镜躲避", "Mirror bypass ON", "Evitación del espejo\nretrovisor"}, {"后视镜不躲", "Mirror bypass OFF", "Evitación del espejo\nretrovisor"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 顶刷退出距离 c1 */
    {"d7e8267c-ca21-4fd1-beb3-6de8882dfcd4", "1", MB_COIL_240, 3, 1, 0,
     {{"SUV车尾清洗", "SUV rear cleaning", "Lavar parte \ntrasera SUV"}, {"SUV车尾不洗", "SUV rear end \nnot washed", "No lavar parte\n trasera SUV"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 其他设置 c2 */
    {"e2dcc7ab-06ba-4ac5-a7ef-5d6c6321364d", "2", MB_COIL_316, 1, 1, 1,
     {{"车牌识别", "License Plate \nRecognition", "Leyendo patente"}, {"支付机", "Payment Machine", "Terminal \nde pago"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0x000000U}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 其他设置 c5 */
    {"e2dcc7ab-06ba-4ac5-a7ef-5d6c6321364d", "5", MB_COIL_317, 1, 1, 0,
     {{"道闸(若有)", "Gate (if any)", "Barrera \n(si aplica)"}, {"卷帘门(若有)", "Speed shutter\n door (if any)", "Persiana de\n acceso (si aplica)"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 其他设置 c6 */
    {"e2dcc7ab-06ba-4ac5-a7ef-5d6c6321364d", "6", MB_COIL_318, 1, 1, 0,
     {{"正常模式", "Normal mode", "Modo normal"}, {"关闭下降(若有)", "Close descent\n (if any)", "Cerrar/bajar\n (si aplica)"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 其他设置 c7 */
    {"e2dcc7ab-06ba-4ac5-a7ef-5d6c6321364d", "7", MB_COIL_312, 1, 1, 0,
     {{"无道闸", "No barrier", "Sin barrera"}, {"有道闸", "NO\nBarrier Gate", "Con barrera"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 其他设置 c8 */
    {"e2dcc7ab-06ba-4ac5-a7ef-5d6c6321364d", "8", MB_COIL_311, 1, 1, 0,
     {{"洗完倒车", "Reversing the car\n after washing", "Retroceder el coche\ndespués de lavar"}, {"洗完前行", "Wash and \nmove forward", "Avanzar después\n del lavado"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 水路选择 c9 */
    {"ec7a995e-7d3b-43bf-94a0-94216d91eb6c", "9", MB_COIL_284, 1, 1, 0,
     {{"RO水启动", "RO water ON", "Inicio del agua\n RO"}, {"RO水关闭", "RO water OFF", "Inicio del agua\n RO"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
    /* 刷组选择370 c8 */
    {"f638a1cf-64a4-473e-8c23-c754557638eb", "8", MB_COIL_257, 1, 1, 0,
     {{"侧刷开", "Side brush open", "Encender el \ncepillo lateral"}, {"侧刷关", "Side brush closed", "Encender el cepillo lateral"}},
     {{0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}, {0xFFFFFFU, 0xFFFFFFU, 0xFFFFFFU}},
     {{255, 255, 255}, {255, 255, 255}}},
};

extern char **environ;
static const char *languages[] = {"zh", "en", "es"};
static FILE *evidence;
static unsigned state_samples, screenshots;
static char operation_log_path[256];
static lv_indev_t *pointer;
static lv_point_t pointer_position;
static lv_indev_state_t pointer_state = LV_INDEV_STATE_RELEASED;
static mb_snapshot_t feedback;

static uint32_t test_ticks(void)
{
    struct timespec t;
    assert(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
    return (uint32_t)((uint64_t)t.tv_sec * 1000U + t.tv_nsec / 1000000U);
}

static void pump(unsigned milliseconds)
{
    uint32_t start = test_ticks();
    do {
        lv_timer_handler();
        struct timespec delay = {0, 5000000L};
        nanosleep(&delay, NULL);
    } while(test_ticks() - start < milliseconds);
    lv_refr_now(NULL);
}

static void json_string(FILE *file, const char *text)
{
    fputc('"', file);
    for(; *text; ++text) {
        if(*text == '"' || *text == '\\') fputc('\\', file);
        if(*text == '\n') fputs("\\n", file);
        else if(*text == '\r') fputs("\\r", file);
        else if(*text == '\t') fputs("\\t", file);
        else fputc(*text, file);
    }
    fputc('"', file);
}

static const ui_generated_widget_t *widget(const ui_generated_screen_t *model,
                                          const char *component)
{
    for(size_t i = 0; i < model->widget_count; ++i) {
        const ui_generated_widget_t *item = &model->widgets[i];
        if(item->kind == UI_WIDGET_BUTTON && strcmp(item->component_id, component) == 0)
            return item;
    }
    assert(!"original SwitchInfo widget missing");
    return NULL;
}

static lv_obj_t *first_label(lv_obj_t *object)
{
    if(lv_obj_check_type(object, &lv_label_class)) return object;
    for(uint32_t i = 0; i < lv_obj_get_child_count(object); ++i) {
        lv_obj_t *found = first_label(lv_obj_get_child(object, i));
        if(found) return found;
    }
    return NULL;
}

static lv_obj_t *first_image(lv_obj_t *object)
{
    if(lv_obj_check_type(object, &lv_image_class)) return object;
    for(uint32_t i = 0; i < lv_obj_get_child_count(object); ++i) {
        lv_obj_t *found = first_image(lv_obj_get_child(object, i));
        if(found) return found;
    }
    return NULL;
}

static void check_font_glyphs(lv_obj_t *label)
{
    const lv_font_t *font = lv_obj_get_style_text_font(label, LV_PART_MAIN);
    const unsigned char *cursor = (const unsigned char *)lv_label_get_text(label);
    while(*cursor) {
        uint32_t codepoint = *cursor++;
        unsigned remaining = 0;
        if(codepoint >= 0xF0) {codepoint &= 7; remaining = 3;}
        else if(codepoint >= 0xE0) {codepoint &= 15; remaining = 2;}
        else if(codepoint >= 0xC0) {codepoint &= 31; remaining = 1;}
        while(remaining--) {
            assert((*cursor & 0xC0) == 0x80);
            codepoint = (codepoint << 6) | (*cursor++ & 63);
        }
        if(codepoint < 32) continue;
        lv_font_glyph_dsc_t glyph = {0};
        int present = lv_font_get_glyph_dsc(font, &glyph, codepoint, 0);
        if(!present || glyph.is_placeholder) {
            fprintf(stderr, "missing rendered font glyph U+%04X in [%s]\n", codepoint, lv_label_get_text(label));
            assert(!"real LVGL label font must contain every visible glyph");
        }
    }
}

static void publish(unsigned state, mb_quality_t quality, mb_link_state_t link)
{
    feedback.link = link;
    feedback.data_valid = link == MB_LINK_ONLINE;
    for(size_t i = 0; i < ARRAY_SIZE(expected_states); ++i) {
        int id = expected_states[i].point_id;
        feedback.values[id] = state;
        feedback.quality[id] = quality;
    }
    ++feedback.seq;
    feedback.updated_ms = test_ticks();
    ui_test_driver_update_snapshot(&feedback);
    lv_refr_now(NULL);
}

static void show(const char *uuid, unsigned machine)
{
    const wash_setting_t setting = {100U, machine};
    assert(ui_test_driver_seed_settings(&setting, 1) == 0);
    refresh_condition_bindings();
    assert(ui_show_screen(uuid) == 0);
    pump(180);
    refresh_condition_bindings();
    assert(ui_navigation_popup_count() == 0 && ui_test_operations_state().worker == NULL);
}

static void check_state(const expected_state_t *expected, unsigned language,
                        unsigned state, const char *phase)
{
    const ui_generated_screen_t *model = ui_navigation_find(expected->uuid);
    assert(model != NULL);
    const ui_generated_widget_t *item = widget(model, expected->component);
    assert(item->read_point_id == expected->point_id && item->label_state_count == 2);
    lv_obj_t *object = bound_object_for_widget(item);
    if(object == NULL || !lv_obj_is_visible(object)) {
        fprintf(stderr, "missing visible %s c%s\n", model->title_en, expected->component);
        assert(object && lv_obj_is_visible(object));
    }
    lv_obj_t *label = first_label(object);
    assert(label && lv_obj_is_visible(label));
    const char *text = lv_label_get_text(label);
    check_font_glyphs(label);
    lv_color_t color = lv_obj_get_style_text_color(label, LV_PART_MAIN);
    uint32_t rgb = ((uint32_t)color.red << 16) | ((uint32_t)color.green << 8) | color.blue;
    uint8_t alpha = lv_obj_get_style_text_opa(label, LV_PART_MAIN);
    lv_obj_t *image = first_image(object);
    if(image && item->graph_asset_off != UI_FSTUDIO_ASSET_NONE) {
        unsigned asset = state ? item->graph_asset_on : item->graph_asset_off;
        assert(lv_image_get_src(image) == ui_fstudio_asset_image(asset));
    }
    else assert(strcmp(expected->uuid, "c5c9a9e2-f453-4568-b611-242d6f281ba4") == 0);
    if(strcmp(text, expected->text[state][language]) || rgb != expected->rgb[state][language] ||
       alpha != expected->alpha[state][language]) {
        fprintf(stderr, "%s c%s %s state=%u phase=%s: actual=[%s] #%06X/%u expected=[%s] #%06X/%u\n",
                model->title_en, expected->component, languages[language], state, phase,
                text, rgb, alpha, expected->text[state][language], expected->rgb[state][language],
                expected->alpha[state][language]);
        assert(!"visible label differs from original-state expectation");
    }
    fputs("{\"kind\":\"state\",\"screen\":", evidence); json_string(evidence, model->title_zh);
    fputs(",\"uuid\":", evidence); json_string(evidence, expected->uuid);
    fputs(",\"component\":", evidence); json_string(evidence, expected->component);
    fprintf(evidence, ",\"point_id\":%d,\"language\":\"%s\",\"retained_state\":%u,\"phase\":\"%s\",\"text\":",
            expected->point_id, languages[language], state, phase);
    json_string(evidence, text);
    fprintf(evidence, ",\"rgb\":\"%06X\",\"alpha\":%u,\"visible\":true,\"image_matches_state\":%s,\"passed\":true}\n", rgb, alpha, image ? "true" : "null");
    ++state_samples;
}

static void check_page(size_t first, size_t end, unsigned language,
                       unsigned state, const char *phase)
{
    for(size_t i = first; i < end; ++i) check_state(&expected_states[i], language, state, phase);
}

static void screenshot(const char *uuid, unsigned language, unsigned state)
{
    char path[256];
    pump(110);
    lv_draw_buf_t *image = lv_snapshot_take(lv_screen_active(), LV_COLOR_FORMAT_RGB888);
    assert(image && image->header.w == 1024 && image->header.h == 600);
    snprintf(path, sizeof(path), "build/ui-state-parity/%s-%s-%u.ppm", uuid, languages[language], state);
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
    ++screenshots;
}

static void state_cases(void)
{
    unsigned text_count = 0, color_count = 0;
    for(size_t i = 0; i < ARRAY_SIZE(expected_states); ++i) {
        text_count += expected_states[i].text_changes;
        color_count += expected_states[i].color_changes;
    }
    assert(ARRAY_SIZE(expected_states) == 24 && text_count == 21 && color_count == 4);
    for(size_t first = 0; first < ARRAY_SIZE(expected_states);) {
        size_t end = first + 1;
        while(end < ARRAY_SIZE(expected_states) &&
              strcmp(expected_states[first].uuid, expected_states[end].uuid) == 0) ++end;
        show(expected_states[first].uuid, expected_states[first].machine);
        for(unsigned state = 0; state < 2; ++state) {
            publish(state, MB_QUALITY_GOOD, MB_LINK_ONLINE);
            for(unsigned language = 0; language < 3; ++language) {
                /* Switching language itself must retain the known bit, with no new poll. */
                assert(ui_set_language(languages[language]) == 0);
                check_page(first, end, language, state, "language_change");
                publish(state, MB_QUALITY_GOOD, MB_LINK_ONLINE);
                check_page(first, end, language, state, "good");
                screenshot(expected_states[first].uuid, language, state);
                /* A zero/stale/offline payload must never look like a valid new state. */
                publish(!state, MB_QUALITY_BAD, MB_LINK_ONLINE);
                check_page(first, end, language, state, "bad_hold");
                publish(!state, MB_QUALITY_STALE, MB_LINK_ONLINE);
                check_page(first, end, language, state, "stale_hold");
                publish(!state, MB_QUALITY_GOOD, MB_LINK_DISCONNECTED);
                check_page(first, end, language, state, "offline_hold");
                assert(ui_set_language(languages[(language + 1) % 3]) == 0);
                check_page(first, end, (language + 1) % 3, state, "offline_language_change");
                assert(ui_set_language(languages[language]) == 0);
                publish(state, MB_QUALITY_GOOD, MB_LINK_ONLINE);
                check_page(first, end, language, state, "good_same_value_recovery");
            }
        }
        first = end;
    }
    assert(state_samples == 24U * 2U * 3U * 7U);
    assert(screenshots == 10U * 2U * 3U);
}

static lv_obj_t *visible_value_label(int point_id)
{
    lv_obj_t *result = NULL;
    for(size_t i = 0; i < ui_test_snapshot_count(); ++i) {
        ui_test_snapshot_binding_t binding;
        assert(ui_test_snapshot_at(i, &binding) == 0);
        if(binding.kind != UI_TEST_BIND_VALUE || binding.point_id != point_id ||
           !binding.object || !lv_obj_is_valid(binding.object) ||
           lv_obj_get_screen(binding.object) != lv_screen_active()) continue;
        assert(!result && lv_obj_check_type(binding.object, &lv_label_class));
        result = binding.object;
    }
    assert(result && lv_obj_is_visible(result));
    return result;
}

static unsigned visible_text_count(lv_obj_t *object, const char *text)
{
    unsigned count = lv_obj_check_type(object, &lv_label_class) &&
                     lv_obj_is_visible(object) && !strcmp(lv_label_get_text(object), text);
    for(uint32_t i = 0; i < lv_obj_get_child_count(object); ++i)
        count += visible_text_count(lv_obj_get_child(object, i), text);
    return count;
}

static void numeric_language_refresh(void)
{
    /* Real Side Brush Settings: HR258 is an integer, HR238 is tenths of a
     * second. This product renders translated units in separate static labels. */
    const char *unit[] = {"秒", "s", "s"};
    const char *phases[] = {"good", "bad", "same_value_recovery", "unchanged_good"};
    const int points[] = {MB_HR_258, MB_HR_238};
    const char *good[] = {"7", "1.3"};
    show("0725834a-42aa-4eff-8902-05641955b448", 1);
    lv_obj_t *labels[] = {visible_value_label(points[0]), visible_value_label(points[1])};
    for(unsigned phase = 0; phase < ARRAY_SIZE(phases); ++phase) {
        int valid = phase != 1;
        feedback.link = MB_LINK_ONLINE; feedback.data_valid = 1;
        feedback.values[points[0]] = valid ? 7 : 0;
        feedback.values[points[1]] = valid ? 13 : 0;
        feedback.quality[points[0]] = feedback.quality[points[1]] =
            valid ? MB_QUALITY_GOOD : MB_QUALITY_BAD;
        ++feedback.seq; feedback.updated_ms = test_ticks();
        ui_test_driver_update_snapshot(&feedback);
        /* No timer pump or second snapshot between these language changes. */
        for(unsigned language = 0; language < ARRAY_SIZE(languages); ++language) {
            assert(ui_set_language(languages[language]) == 0);
            for(unsigned i = 0; i < ARRAY_SIZE(labels); ++i) {
                assert(!strcmp(lv_label_get_text(labels[i]), valid ? good[i] : "--"));
                lv_color_t color = lv_obj_get_style_text_color(labels[i], LV_PART_MAIN);
                uint32_t rgb = ((uint32_t)color.red << 16) | ((uint32_t)color.green << 8) | color.blue;
                assert(rgb == (valid ? 0xB9F4FFU : 0x8AA6B8U));
                check_font_glyphs(labels[i]);
            }
            assert(visible_text_count(lv_screen_active(), unit[language]) == 2);
            fprintf(evidence, "{\"kind\":\"numeric_language_refresh\",\"language\":\"%s\",\"phase\":\"%s\",\"integer\":\"%s\",\"tenths\":\"%s\",\"unit\":",
                    languages[language], phases[phase], valid ? good[0] : "--", valid ? good[1] : "--");
            json_string(evidence, unit[language]);
            fputs(",\"without_new_snapshot\":true,\"passed\":true}\n", evidence);
        }
    }
}

static void deferred_default_mode_case(void)
{
    const char *uuid = "4084ec9c-8581-4317-b2ad-b9b519dda7d2";
    const char *unchanged[] = {"无", "NULL", "Ninguno"};
    show(uuid, 1);
    const ui_generated_widget_t *item = widget(ui_navigation_find(uuid), "2");
    assert(item->label_state_count == 0 && item->read_point_id == MB_HR_202);
    lv_obj_t *object = bound_object_for_widget(item);
    assert(object);
    lv_obj_t *label = first_label(object);
    assert(label);
    for(unsigned language = 0; language < 3; ++language) {
        assert(ui_set_language(languages[language]) == 0);
        for(unsigned value = 0; value < 4; ++value) {
            feedback.values[MB_HR_202] = value;
            publish(0, MB_QUALITY_GOOD, MB_LINK_ONLINE);
            assert(strcmp(lv_label_get_text(label), unchanged[language]) == 0);
        }
    }
    fputs("{\"kind\":\"deferred_default_mode_c2\",\"samples\":12,\"unchanged\":true,\"passed\":true}\n", evidence);
}

static void home_run_labels(void)
{
    const int points[] = {MB_COIL_207, MB_COIL_208, MB_COIL_209};
    const char *active[3][3] = {
        {"启动中", "Start", "Iniciar"},
        {"暂停中", "Pause", "Pausar"},
        {"复位中", "Reset", "Reiniciar"},
    };
    const unsigned cycle[] = {0, 1, 2, 0};
    show("c5c9a9e2-f453-4568-b611-242d6f281ba4", 1);
    for(unsigned i = 0; i < 3; ++i) {
        feedback.values[points[i]] = 1;
        feedback.quality[points[i]] = MB_QUALITY_GOOD;
    }
    publish(0, MB_QUALITY_GOOD, MB_LINK_ONLINE);
    for(unsigned phase = 0; phase < 3; ++phase) {
        for(unsigned i = 0; i < 3; ++i) {
            feedback.values[points[i]] = phase == 2 ? 1 : 0;
            feedback.quality[points[i]] = phase == 0 ? MB_QUALITY_BAD : MB_QUALITY_GOOD;
        }
        publish(0, MB_QUALITY_GOOD, phase == 1 ? MB_LINK_DISCONNECTED : MB_LINK_ONLINE);
        for(unsigned lang = 0; lang < ARRAY_SIZE(cycle); ++lang) {
            unsigned li = cycle[lang];
            assert(ui_set_language(languages[li]) == 0);
            for(unsigned i = 0; i < 3; ++i) {
                lv_obj_t *match = NULL;
                for(size_t b = 0; b < ui_test_snapshot_count(); ++b) {
                    ui_test_snapshot_binding_t candidate;
                    assert(ui_test_snapshot_at(b, &candidate) == 0);
                    if(candidate.kind == UI_TEST_BIND_HOME_RUN_LABEL &&
                       candidate.point_id == points[i] && lv_obj_is_valid(candidate.object) &&
                       lv_obj_is_visible(candidate.object)) match = candidate.object;
                }
                assert(match && strcmp(lv_label_get_text(match), active[i][li]) == 0);
                check_font_glyphs(match);
                lv_color_t color = lv_obj_get_style_text_color(match, LV_PART_MAIN);
                assert(color.red == 255 && color.green == 255 && color.blue == 0);
                fprintf(evidence, "{\"kind\":\"home_run_label\",\"point_id\":%d,\"language\":\"%s\",\"phase\":%u,\"text\":",
                        points[i], languages[li], phase);
                json_string(evidence, lv_label_get_text(match));
                fputs(",\"rgb\":\"FFFF00\",\"passed\":true}\n", evidence);
            }
        }
    }
}

static void pointer_read(lv_indev_t *indev, lv_indev_data_t *data)
{
    (void)indev;
    data->point = pointer_position;
    data->state = pointer_state;
}

static void pointer_click(lv_obj_t *object)
{
    assert(object && lv_obj_is_visible(object) && !lv_obj_has_state(object, LV_STATE_DISABLED));
    lv_obj_update_layout(object);
    lv_area_t bounds;
    lv_obj_get_coords(object, &bounds);
    pointer_position.x = (bounds.x1 + bounds.x2) / 2;
    pointer_position.y = (bounds.y1 + bounds.y2) / 2;
    pointer_state = LV_INDEV_STATE_PRESSED;
    lv_indev_read(pointer);
    pump(90);
    pointer_state = LV_INDEV_STATE_RELEASED;
    lv_indev_read(pointer);
    pump(180);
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

static unsigned language_log_count(void)
{
    char line[4096];
    unsigned count = 0;
    wait_log();
    FILE *file = fopen(operation_log_path, "r");
    if(file == NULL && errno == ENOENT) return 0; /* Logger creates on first event. */
    assert(file != NULL);
    while(fgets(line, sizeof(line), file)) {
        /* An explicit UI guard test can log rejection, but must submit no request. */
        if(strstr(line, "\"category\":\"modbus\"")) {
            assert(strstr(line, "\"result\":\"rejected\""));
            assert(strstr(line, "\"reason\":\"condition_not_met\""));
            assert(strstr(line, "\"request_id\":0,"));
        }
        if(strstr(line, "\"target\":\"SRW10050\"")) {
            assert(strstr(line, "\"result\":\"completed\""));
            assert(strstr(line, "\"request_id\":0,"));
            ++count;
        }
    }
    fclose(file);
    return count;
}

static void language_pointer_cases(void)
{
    const char *parameters = "7829bd7e-090e-44b6-acc4-034e9ec67f88";
    const char *water = "ec7a995e-7d3b-43bf-94a0-94216d91eb6c";
    const int expected_language[] = {UI_TEST_LANGUAGE_EN, UI_TEST_LANGUAGE_ES, UI_TEST_LANGUAGE_ZH};
    const char *names[] = {"en", "es", "zh"};
    assert(ui_set_language("zh") == 0);
    show(parameters, 1);
    publish(1, MB_QUALITY_GOOD, MB_LINK_ONLINE);
    unsigned baseline = language_log_count();
    for(unsigned click = 0; click < 3; ++click) {
        const ui_generated_widget_t *button = widget(ui_navigation_find(parameters), "6");
        wash_operation_log_status_t before, after;
        wait_log();
        wash_operation_log_status(&before);
        pointer_click(bound_object_for_widget(button));
        assert(ui_current_language() == expected_language[click]);
        assert(language_log_count() == baseline + click + 1);
        wash_operation_log_status(&after);
        assert(after.accepted == before.accepted + 1);
        assert(!ui_test_operations_state().write_pending && ui_test_operations_state().pending_requests.count == 0 && ui_test_operations_state().worker == NULL);
        show(water, 1);
        assert(ui_current_language() == expected_language[click]);
        show(parameters, 1);
        assert(ui_current_language() == expected_language[click]);
        fprintf(evidence, "{\"kind\":\"language_pointer\",\"click\":%u,\"language\":\"%s\",\"new_local_events\":1,\"modbus_events\":0,\"navigation_retains_language\":true,\"passed\":true}\n", click + 1, names[click]);
    }
}

static void visibility_cases(void)
{
    /* Original DisplaySettings/Settings/ConditionControl RW100 conditions. */
    static const struct {const char *uuid, *component; unsigned mask;} cases[] = {
        {"7829bd7e-090e-44b6-acc4-034e9ec67f88", "14", (1U << 1) | (1U << 3) | (1U << 4)},
        {"d7e8267c-ca21-4fd1-beb3-6de8882dfcd4", "1", (1U << 3) | (1U << 4)},
        {"ec7a995e-7d3b-43bf-94a0-94216d91eb6c", "2", 1U << 1},
        {"d2518794-d1a8-417e-93d8-196bba4995bf", "10", 1U << 1},
    };
    for(size_t i = 0; i < ARRAY_SIZE(cases); ++i) {
        show(cases[i].uuid, 1);
        const ui_generated_widget_t *item = widget(ui_navigation_find(cases[i].uuid), cases[i].component);
        lv_obj_t *original = bound_object_for_widget(item);
        assert(original);
        for(unsigned machine = 1; machine <= 4; ++machine) {
            show(cases[i].uuid, machine);
            lv_obj_t *object = bound_object_for_widget(item);
            assert(object == original); /* Same live widget: no rebuild masks refresh bugs. */
            int visible = lv_obj_is_visible(object);
            assert(visible == !!(cases[i].mask & (1U << machine)));
            if(!visible) {
                assert(lv_obj_has_flag(object, LV_OBJ_FLAG_HIDDEN));
                assert(!ui_test_activation_allowed(item, NULL, 0, 1));
                assert(ui_test_operations_state().worker == NULL && ui_test_operations_state().pending_requests.count == 0);
            }
            fprintf(evidence, "{\"kind\":\"visibility\",\"uuid\":\"%s\",\"component\":\"%s\",\"RW100\":%u,\"visible\":%s,\"passed\":true}\n", cases[i].uuid, cases[i].component, machine, visible ? "true" : "false");
        }
        unsigned restore_machine = i == 1 ? 3 : 1;
        show(cases[i].uuid, restore_machine);
        assert(bound_object_for_widget(item) == original && lv_obj_is_visible(original));
    }
}

static void maintenance_routes(void)
{
    /* Same-position source routes: brush c4/c9/c7; blower c6/c8. */
    const char *maintenance = "f5bf1894-608d-4bc1-94a6-b539925f3a82";
    const char *brush_component[] = {"4", "9", "7", "7"};
    const char *brush_target[] = {"f638a1cf-64a4-473e-8c23-c754557638eb", "7ed13fb9-a3f0-4e60-9f08-8b564e6d8028", "0106a886-646d-4638-ba91-074ddb200c88", "0106a886-646d-4638-ba91-074ddb200c88"};
    const char *blower_component[] = {"6", "6", "8", "8"};
    const char *blower_target[] = {"40950e88-e51e-4a83-83be-0704a7246a35", "40950e88-e51e-4a83-83be-0704a7246a35", "1b3690cf-dd5f-446b-ae32-c409b71a59d6"};
    const ui_generated_screen_t *model = ui_navigation_find(maintenance);
    for(unsigned machine = 1; machine <= 4; ++machine) {
        show(maintenance, machine);
        const ui_generated_widget_t *brush = widget(model, brush_component[machine - 1]);
        pointer_click(bound_object_for_widget(brush));
        assert(ui_navigation_current_index() == ui_navigation_index(ui_navigation_find(brush_target[machine - 1])));
        show(maintenance, machine);
        const ui_generated_widget_t *blower = widget(model, blower_component[machine - 1]);
        lv_obj_t *object = bound_object_for_widget(blower);
        assert(object && lv_obj_is_visible(object));
        if(machine < 4) {
            pointer_click(object);
            assert(ui_navigation_current_index() == ui_navigation_index(ui_navigation_find(blower_target[machine - 1])));
        }
        else assert(lv_obj_has_state(object, LV_STATE_DISABLED));
        fprintf(evidence, "{\"kind\":\"maintenance_route\",\"RW100\":%u,\"brush_component\":\"%s\",\"blower_component\":\"%s\",\"blower_enabled\":%s,\"passed\":true}\n", machine, brush_component[machine - 1], blower_component[machine - 1], machine < 4 ? "true" : "false");
    }
}

int main(void)
{
    /* Do not inherit seeds, database paths, password paths, or serial settings. */
    for(size_t i = 0; environ[i] != NULL;) {
        if(strncmp(environ[i], "WASH_", 11) == 0) {
            char *name = strdup(environ[i]);
            assert(name); *strchr(name, '=') = '\0';
            assert(unsetenv(name) == 0); free(name); i = 0;
        }
        else ++i;
    }
    assert(setenv("SDL_VIDEODRIVER", "dummy", 1) == 0);
    assert(setenv("SDL_AUDIODRIVER", "dummy", 1) == 0);
    assert(setenv("WASH_DATABASE_FILE", ":memory:", 1) == 0);
    assert(setenv("WASH_LOCAL_STATE_FILE", "", 1) == 0);
    assert(setenv("WASH_ALARM_HISTORY_FILE", "", 1) == 0);
    assert(setenv("WASH_PASSWORD_HASH_FILE", "", 1) == 0);
    char log_directory[] = "/tmp/wash-ui-state-XXXXXX";
    assert(mkdtemp(log_directory));
    snprintf(operation_log_path, sizeof(operation_log_path), "%s/operations.jsonl", log_directory);
    assert(wash_operation_log_start(operation_log_path) == 0);
    assert(mkdir("build/ui-state-parity", 0700) == 0 || errno == EEXIST);
    evidence = fopen("build/ui-state-parity/results.jsonl", "w");
    assert(evidence);
    lv_init(); lv_tick_set_cb(test_ticks);
    assert(lv_sdl_window_create(1024, 600));
    pointer = lv_indev_create(); assert(pointer);
    lv_indev_set_type(pointer, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(pointer, pointer_read);
    assert(ui_test_driver_start("isolated-state-fixture", 0) == 0 && !wash_app_storage_error(ui_test_driver_app()));
    assert(ui_test_operations_state().worker == NULL && ui_set_access_level(4) == 0);
    for(size_t i = 0; i < MB_POINT_COUNT; ++i) feedback.quality[i] = MB_QUALITY_GOOD;
    for(size_t i = 0; i < ui_generated_alarm_count; ++i) {
        const ui_generated_alarm_t *alarm = &ui_generated_alarms[i];
        int id = mb_point_find(alarm->station, (mb_area_t)alarm->area, alarm->main_addr);
        assert(id >= 0); feedback.values[id] = alarm->trigger_value ? 0 : 1;
    }
    state_cases();
    deferred_default_mode_case();
    home_run_labels();
    numeric_language_refresh();
    language_pointer_cases();
    visibility_cases();
    maintenance_routes();
    assert(ui_test_operations_state().worker == NULL && language_log_count() == 3);
    assert(fclose(evidence) == 0);
    ui_test_driver_stop();
    wait_log();
    assert(wash_operation_log_stop(2000) == 0);
    FILE *source = fopen(operation_log_path, "r");
    FILE *copy = fopen("build/ui-state-parity/operations.jsonl", "w");
    assert(source && copy);
    char buffer[4096]; size_t count;
    while((count = fread(buffer, 1, sizeof(buffer), source)) > 0)
        assert(fwrite(buffer, 1, count, copy) == count);
    fclose(source); fclose(copy);
    assert(unlink(operation_log_path) == 0);
    char lock_path[280]; snprintf(lock_path, sizeof(lock_path), "%s.lock", operation_log_path);
    assert(unlink(lock_path) == 0); assert(rmdir(log_directory) == 0);
    lv_deinit();
    printf("PASS: 21 text + 4 color changes across 24 controls, %u rendered state samples, %u page screenshots; real language pointer cycle and 16 visibility + 4 route cases; isolated SQLite, no worker/RTU.\n", state_samples, screenshots);
    return 0;
}
