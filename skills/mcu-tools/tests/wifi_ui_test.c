#include "wifi_fake.h"
#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_navigation.h"
#include "ui/ui_policy.h"
#include "ui/ui_operations.h"
#include "ui/ui_test_api.h"
#include "ui/ui_wifi.h"
#include "ui/ui_input_view.h"
#include "security/wash_crypto.h"
#include "security/wash_auth.h"
#include "platform/wash_cond.h"
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

static unsigned char framebuffer[1024 * 600 * 3];
static uint32_t ticks(void) { return (uint32_t)wash_monotonic_ms(); }
static void pump(unsigned ms)
{
    uint64_t end = wash_monotonic_ms() + ms;
    do { lv_timer_handler(); wifi_fake_pause(5); } while(wash_monotonic_ms() < end);
}
static void flush(lv_display_t *display, const lv_area_t *area, uint8_t *pixels)
{
    int width = area->x2 - area->x1 + 1;
    for(int y = area->y1; y <= area->y2; ++y)
        memcpy(framebuffer + (y * 1024 + area->x1) * 3, pixels + (y - area->y1) * width * 3, (size_t)width * 3);
    lv_display_flush_ready(display);
}
static lv_obj_t *find_label(lv_obj_t *root, const char *text)
{
    if(!root || lv_obj_has_flag(root, LV_OBJ_FLAG_HIDDEN)) return NULL;
    if(lv_obj_check_type(root, &lv_label_class) && !strcmp(lv_label_get_text(root), text)) return root;
    for(uint32_t i = 0; i < lv_obj_get_child_count(root); ++i) {
        lv_obj_t *found = find_label(lv_obj_get_child(root, i), text); if(found) return found;
    }
    return NULL;
}
static lv_obj_t *visible_label(const char *text)
{
    lv_obj_t *result = find_label(lv_layer_top(), text);
    if(!result) result = find_label(lv_screen_active(), text); return result;
}
static void click(const char *text)
{
    pump(30); lv_obj_t *label = visible_label(text);
    if(!label) fprintf(stderr, "Missing button: %s\n", text);
    assert(label); lv_obj_t *object = lv_obj_get_parent(label);
    assert(!lv_obj_has_state(object, LV_STATE_DISABLED));
    lv_obj_send_event(object, LV_EVENT_CLICKED, NULL); pump(30);
}
static void assert_glyphs(lv_obj_t *root)
{
    if(lv_obj_has_flag(root, LV_OBJ_FLAG_HIDDEN)) return;
    if(lv_obj_check_type(root, &lv_label_class)) {
        const lv_font_t *font = lv_obj_get_style_text_font(root, LV_PART_MAIN);
        const unsigned char *p = (const unsigned char *)lv_label_get_text(root);
        while(*p) {
            uint32_t c = *p++; unsigned n = 0;
            if(c < 128) continue;
            if((c & 0xe0) == 0xc0) { c &= 31; n = 1; }
            else if((c & 0xf0) == 0xe0) { c &= 15; n = 2; }
            else { c &= 7; n = 3; }
            while(n--) { assert((*p & 0xc0) == 0x80); c = (c << 6) | (*p++ & 63); }
            lv_font_glyph_dsc_t glyph = {0};
            int found = lv_font_get_glyph_dsc(font, &glyph, c, 0);
            if(!found || glyph.is_placeholder) fprintf(stderr, "Wi-Fi missing glyph U+%04x in %s\n", c, lv_label_get_text(root));
            assert(found && !glyph.is_placeholder);
        }
    }
    for(uint32_t i = 0; i < lv_obj_get_child_count(root); ++i) assert_glyphs(lv_obj_get_child(root, i));
}
static void capture(const char *language, const char *state)
{
    assert(!mkdir("build/wifi-ui", 0700) || errno == EEXIST);
    pump(180); lv_refr_now(NULL);
    lv_obj_t *panel = ui_navigation_top_popup_panel(); if(panel) assert_glyphs(panel);
    assert_glyphs(lv_layer_top());
    char path[160]; snprintf(path, sizeof(path), "build/wifi-ui/%s-%s.ppm", language, state);
    FILE *file = fopen(path, "wb"); assert(file); fputs("P6\n1024 600\n255\n", file);
    for(size_t i = 0; i < sizeof(framebuffer); i += 3) {
        uint8_t rgb[] = {framebuffer[i + 2], framebuffer[i + 1], framebuffer[i]}; assert(fwrite(rgb, 1, 3, file) == 3);
    }
    assert(!fclose(file));
}
static void wait_phase(wash_wifi_phase_t phase)
{
    uint64_t end = wash_monotonic_ms() + 4000;
    do {
        wash_wifi_snapshot_t s = ui_wifi_test_snapshot();
        if(!s.busy && s.phase == phase) { pump(180); return; }
        pump(20);
    } while(wash_monotonic_ms() < end);
    wash_wifi_snapshot_t s = ui_wifi_test_snapshot();
    fprintf(stderr, "Wi-Fi UI waiting for %d, got %d/%d (busy %d)\n", phase, s.phase, s.error, s.busy); abort();
}
static void keyboard_key(lv_obj_t *keyboard, const char *key)
{
    for(uint32_t i = 0;; ++i) {
        const char *text = lv_buttonmatrix_get_button_text(keyboard, i); if(!text) break;
        if(!strcmp(text, key)) {
            lv_buttonmatrix_set_selected_button(keyboard, i);
            lv_obj_send_event(keyboard, LV_EVENT_VALUE_CHANGED, NULL); return;
        }
    }
    fprintf(stderr, "Missing Wi-Fi keyboard key: %s\n", key); abort();
}
static void finish_login(void)
{
    ui_test_auth_state_t auth = ui_test_auth_state();
    assert(auth.overlay && lv_obj_get_parent(auth.overlay) == lv_layer_top());
    const char *digits[] = {"3", "4", "5", "6", "7", "8", "9", "0"};
    for(size_t i = 0; i < sizeof(digits)/sizeof(digits[0]); ++i)
        keyboard_key(auth.keyboard, digits[i]);
    keyboard_key(auth.keyboard, LV_SYMBOL_OK);
    uint64_t end = wash_monotonic_ms() + 4000;
    while(ui_operations_access_visible() && wash_monotonic_ms() < end) pump(20);
    assert(!ui_operations_access_visible() && ui_operations_access_level() == 3);
}
static void enter_password(const char *confirm, const char *show, const char *hide)
{
    uint64_t id = ui_wifi_test_input_id(); assert(id);
    ui_view_objects_t view = ui_input_view_objects(id);
    assert(lv_keyboard_get_mode(view.keyboard) == LV_KEYBOARD_MODE_TEXT_LOWER);
    assert(lv_textarea_get_password_mode(view.textarea));
    const char *secret = "aB1!#\\\"xy";
    const char *keys[] = {"a", "ABC", "B", "1#", "1", "!", "#", "\\", "\"", "abc", "x", "y"};
    for(size_t i = 0; i < sizeof(keys)/sizeof(keys[0]); ++i) keyboard_key(view.keyboard, keys[i]);
    assert(!strcmp(lv_textarea_get_text(view.textarea), secret));
    int printable[128] = {0};
    lv_keyboard_mode_t modes[] = {LV_KEYBOARD_MODE_TEXT_LOWER, LV_KEYBOARD_MODE_TEXT_UPPER, LV_KEYBOARD_MODE_SPECIAL};
    for(size_t m = 0; m < 3; ++m) {
        lv_keyboard_set_mode(view.keyboard, modes[m]);
        for(uint32_t i = 0;; ++i) {
            const char *key = lv_buttonmatrix_get_button_text(view.keyboard, i); if(!key) break;
            if(strlen(key) == 1 && (unsigned char)key[0] < 128) printable[(unsigned char)key[0]] = 1;
        }
    }
    for(unsigned i = 32; i <= 126; ++i) assert(printable[i]);
    lv_keyboard_set_mode(view.keyboard, LV_KEYBOARD_MODE_TEXT_LOWER);
    click(show); assert(!lv_textarea_get_password_mode(view.textarea));
    click(hide); assert(lv_textarea_get_password_mode(view.textarea));
    click(confirm); assert(!ui_input_view_visible(id));
}
static char directory[] = "/tmp/wash-wifi-ui-XXXXXX";
static char database[256], passwords[256];
static void fixture(void)
{
    assert(mkdtemp(directory)); snprintf(database, sizeof(database), "%s/wash.db", directory); snprintf(passwords, sizeof(passwords), "%s/passwords", directory);
    int fd = open(passwords, O_WRONLY | O_CREAT | O_EXCL, 0600); assert(fd >= 0);
    FILE *file = fdopen(fd, "w"); assert(file);
    const char *values[] = {"00123456", "23456789", "34567890", "45678901"};
    uint8_t salt[16] = {0}, hash[32]; fprintf(file, "THP1,%u,00000000000000000000000000000000\n", WASH_AUTH_MIN_ITERATIONS);
    for(unsigned i = 0; i < 4; ++i) {
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)values[i], 8, salt, sizeof(salt), WASH_AUTH_MIN_ITERATIONS, hash));
        fprintf(file, "%u,", i + 1); for(unsigned j = 0; j < sizeof(hash); ++j) fprintf(file, "%02x", hash[j]); fputc('\n', file);
    }
    fclose(file);
    assert(!setenv("WASH_DATABASE_FILE", database, 1));
    assert(!setenv("WASH_PASSWORD_HASH_FILE", passwords, 1));
    assert(!setenv("WASH_LOCAL_STATE_FILE", "", 1)); assert(!setenv("WASH_ALARM_HISTORY_FILE", "", 1));
}
int main(void)
{
    fixture(); lv_init(); lv_tick_set_cb(ticks);
    lv_display_t *display = lv_display_create(1024, 600); assert(display);
    static _Alignas(LV_DRAW_BUF_ALIGN) uint8_t pixels[1024 * 20 * 3];
    lv_display_set_color_format(display, LV_COLOR_FORMAT_RGB888);
    lv_display_set_buffers(display, pixels, NULL, sizeof(pixels), LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display, flush);
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    backend.connect_timeout_ms = 1200;
    fake.journal = 1; fake.saved = 1; fake.id = 1;
    ui_wifi_test_backend(&backend);
    assert(!ui_test_driver_start("test", 0)); assert(!ui_set_language("zh"));
    assert(!ui_show_initial_screen("Welcome"));
    wait_phase(WASH_WIFI_RESTORED);
    assert(!fake.journal && fake.restores == 1 && fake.opens == 1);
    assert(!ui_navigation_top_popup_model() && !ui_wifi_test_snapshot().ap_count);
    assert(!ui_show_initial_screen("home")); pump(180);
    assert(fake.opens == 1 && fake.restores == 1);
    puts("wifi UI: interrupted recovery starts on welcome/home without opening settings PASS");
    assert(!ui_set_access_level(2)); assert(!ui_show_screen("parameters")); pump(150);
    click("联网设置"); assert(ui_operations_access_visible());
    ui_test_auth_state_t auth = ui_test_auth_state(); lv_textarea_set_text(auth.textarea, "34567890"); ui_test_submit_access();
    uint64_t end = wash_monotonic_ms() + 4000;
    while(ui_operations_access_visible() && wash_monotonic_ms() < end) pump(20);
    assert(!ui_operations_access_visible() && ui_operations_access_level() == 3);
    assert(ui_navigation_top_popup_model() && !strcmp(ui_navigation_top_popup_model()->uuid, WASH_CATALOG_NET_SETTINGS_UUID));
    wait_phase(WASH_WIFI_IDLE); pump(300); assert(ui_wifi_test_snapshot().ap_count == 5);
    const char *langs[] = {"zh", "en", "es"};
    const char *password[] = {"输入 Wi-Fi 密码", "Enter Wi-Fi password", "Escriba la contraseña Wi-Fi"};
    const char *confirm[] = {"确认", "Confirm", "Confirmar"};
    const char *show[] = {"显示", "Show", "Mostrar"}; const char *hide[] = {"隐藏", "Hide", "Ocultar"};
    const char *connect[] = {"连接并保存", "Connect and save", "Conectar y guardar"};
    for(unsigned i = 0; i < 3; ++i) {
        assert(!ui_set_language(langs[i])); pump(200); click("Workshop WiFi"); capture(langs[i], "networks");
        click(password[i]); capture(langs[i], "keyboard"); enter_password(confirm[i], show[i], hide[i]);
        /* Login expiry must preserve the draft and continue the same click once. */
        uint64_t generation = ui_navigation_generation();
        lv_obj_t *panel = ui_navigation_top_popup_panel();
        int backups_before = fake.backups;
        ui_test_expire_access(); click(connect[i]);
        assert(ui_operations_access_visible() && !ui_wifi_test_snapshot().busy);
        assert(fake.backups == backups_before);
        capture(langs[i], "expired-login");
        if(i == 0) {
            ui_test_auth_state_t denied = ui_test_auth_state();
            lv_textarea_set_text(denied.textarea, "23456789"); ui_test_submit_access();
            uint64_t until = wash_monotonic_ms() + 4000;
            while(ui_test_auth_state().busy && wash_monotonic_ms() < until) pump(20);
            assert(ui_operations_access_visible() && ui_test_auth_state().retry_ms);
            assert(fake.backups == backups_before);
            pump(1100);
        }
        keyboard_key(ui_test_auth_state().keyboard, LV_SYMBOL_KEYBOARD); pump(60);
        assert(!ui_operations_access_visible());
        assert(ui_navigation_top_popup_panel() == panel);
        assert(ui_navigation_generation() == generation && fake.backups == backups_before);
        click(connect[i]); assert(ui_operations_access_visible());
        finish_login(); wait_phase(WASH_WIFI_SAVED);
        assert(fake.backups == backups_before + 1);
        assert(ui_navigation_top_popup_panel() == panel && ui_navigation_generation() == generation);
        capture(langs[i], "saved");

        /* Expiry while typing keeps the same keyboard and its unsaved text. */
        click("Workshop WiFi"); click(password[i]);
        uint64_t input_id = ui_wifi_test_input_id();
        ui_view_objects_t input = ui_input_view_objects(input_id);
        const char *draft = "keepThis!9";
        lv_textarea_set_text(input.textarea, draft);
        ui_test_expire_access(); click(confirm[i]);
        assert(ui_operations_access_visible() && ui_input_view_visible(input_id));
        assert(!strcmp(lv_textarea_get_text(input.textarea), draft));
        capture(langs[i], "expired-in-keyboard");
        keyboard_key(ui_test_auth_state().keyboard, LV_SYMBOL_KEYBOARD); pump(60);
        assert(ui_wifi_test_input_id() == input_id && ui_input_view_visible(input_id));
        assert(!strcmp(lv_textarea_get_text(input.textarea), draft));
        click(confirm[i]); finish_login();
        assert(!ui_input_view_visible(input_id) && !ui_wifi_test_snapshot().busy);
        backups_before = fake.backups;
        click(connect[i]); wait_phase(WASH_WIFI_SAVED);
        assert(fake.backups == backups_before + 1);
    }
    assert(!ui_set_language("zh")); pump(200);
    wifi_fake_mode(&fake, WIFI_FAKE_DELAY);
    click("Workshop WiFi"); click(password[0]); enter_password(confirm[0], show[0], hide[0]);
    click(connect[0]);
    /* Duplicate real button events cannot submit a second operation. */
    int backups = fake.backups;
    click("返回"); assert(ui_navigation_popup_count() == 0);
    wait_phase(WASH_WIFI_RESTORED); assert(fake.backups == backups && !fake.journal);
    click("联网设置"); pump(250); capture("zh", "cancelled-and-reopened");
    wifi_fake_mode(&fake, WIFI_FAKE_RECOVERY_FAIL);
    click("Workshop WiFi"); click(password[0]); enter_password(confirm[0], show[0], hide[0]); click(connect[0]);
    wait_phase(WASH_WIFI_RECOVERY_FAILED);
    for(unsigned i = 0; i < 3; ++i) { assert(!ui_set_language(langs[i])); pump(160); capture(langs[i], "recovery-failed"); }
    wifi_fake_mode(&fake, WIFI_FAKE_GOOD); click("Reintentar recuperación"); wait_phase(WASH_WIFI_RESTORED);
    assert(!ui_set_language("zh")); pump(160);
    click("手动输入");
    uint64_t input_id = ui_wifi_test_input_id();
    lv_textarea_set_text(ui_input_view_objects(input_id).textarea, "Manual Test");
    ui_test_expire_access(); click("确认"); finish_login();
    assert(!ui_input_view_visible(input_id) && visible_label("Manual Test"));

    /* Leaving during login cannot apply the old selection to a new page. */
    assert(!ui_set_access_level(2));
    int backups_before = fake.backups;
    click("Workshop WiFi"); assert(ui_operations_access_visible());
    auth = ui_test_auth_state(); lv_textarea_set_text(auth.textarea, "34567890");
    ui_test_submit_access();
    assert(ui_navigation_back().status == UI_NAVIGATION_DONE); pump(200);
    assert(ui_navigation_popup_count() == 0 && !ui_operations_access_visible());
    assert(ui_operations_access_level() == 2 && fake.backups == backups_before);
    assert(!ui_set_access_level(3)); click("联网设置"); pump(250);
    assert(visible_label("选择或输入网络名称"));
    assert(!ui_wifi_test_snapshot().busy && fake.backups == backups_before);
    ui_test_driver_stop();
    lv_display_delete(display); lv_deinit(); pthread_mutex_destroy(&fake.mutex);
    unlink(database); unlink(passwords); char path[272]; snprintf(path, sizeof(path), "%s-wal", database); unlink(path); snprintf(path, sizeof(path), "%s-shm", database); unlink(path); assert(!rmdir(directory));
    puts("wifi UI: original entry, level-3 login, trilingual screen and keyboard, save, close/reopen rollback, recovery retry, expiry reauthentication/draft preservation/cancel/stale login PASS");
    return 0;
}
