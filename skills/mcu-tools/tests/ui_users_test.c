#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "wifi_fake.h"
#include "ui_test_driver.h"
#include "ui/ui.h"
#include "ui/ui_navigation.h"
#include "ui/ui_operations.h"
#include "ui/ui_test_api.h"
#include "ui/ui_users.h"
#include "ui/ui_wifi.h"
#include "ui/ui_input_view.h"
#include "security/wash_crypto.h"
#include "security/wash_auth.h"
#include "platform/wash_cond.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static unsigned char framebuffer[1024 * 600 * 3];
static char fixture_dir[]="/tmp/wash-users-ui-XXXXXX", fixture_db[256], fixture_auth[256];
static uint32_t ticks(void) { return (uint32_t)wash_monotonic_ms(); }
static void pump(unsigned ms)
{ uint64_t end=wash_monotonic_ms()+ms; do { lv_timer_handler(); wifi_fake_pause(5); } while(wash_monotonic_ms()<end); }
static void flush(lv_display_t *display,const lv_area_t *area,uint8_t *pixels)
{
    int width=area->x2-area->x1+1;
    for(int y=area->y1;y<=area->y2;++y)
        memcpy(framebuffer+(y*1024+area->x1)*3,pixels+(y-area->y1)*width*3,(size_t)width*3);
    lv_display_flush_ready(display);
}
static lv_obj_t *find_label(lv_obj_t *root,const char *text)
{
    if(!root || lv_obj_has_flag(root,LV_OBJ_FLAG_HIDDEN)) return NULL;
    if(lv_obj_check_type(root,&lv_label_class) && !strcmp(lv_label_get_text(root),text)) return root;
    for(uint32_t i=0;i<lv_obj_get_child_count(root);++i) {
        lv_obj_t *found=find_label(lv_obj_get_child(root,i),text); if(found) return found;
    }
    return NULL;
}
static lv_obj_t *visible(const char *text)
{ lv_obj_t *p=find_label(lv_layer_top(),text); return p?p:find_label(lv_screen_active(),text); }
static void click(const char *text)
{
    pump(50); lv_obj_t *label=visible(text);
    if(!label) fprintf(stderr,"missing label: %s\n",text);
    assert(label); lv_obj_t *obj=lv_obj_get_parent(label);
    assert(!lv_obj_has_state(obj,LV_STATE_DISABLED));
    lv_obj_send_event(obj,LV_EVENT_CLICKED,NULL); pump(50);
}
static void field(unsigned which,const char *text)
{
    lv_obj_t *obj=ui_users_test_field(which); assert(obj && !lv_obj_has_flag(obj,LV_OBJ_FLAG_HIDDEN));
    lv_obj_send_event(obj,LV_EVENT_CLICKED,NULL); pump(30);
    uint64_t id=ui_users_test_input_id(); assert(id);
    ui_view_objects_t input=ui_input_view_objects(id); assert(input.textarea && input.submit);
    lv_textarea_set_text(input.textarea,text); lv_obj_send_event(input.submit,LV_EVENT_CLICKED,NULL); pump(60);
    assert(!ui_input_view_visible(id));
}
static wash_users_snapshot_t wait_users(size_t count,const char *name)
{
    uint64_t end=wash_monotonic_ms()+7000;
    do { pump(30); wash_users_snapshot_t s=ui_users_test_snapshot();
         if(s.ready && !s.busy && s.count==count && (!name || !strcmp(s.signed_in,name))) { pump(200); return s; }
    } while(wash_monotonic_ms()<end);
    wash_users_snapshot_t s=ui_users_test_snapshot();
    fprintf(stderr,"user wait: ready=%d busy=%d count=%zu user=%s error=%d\n",s.ready,s.busy,s.count,s.signed_in,s.storage_error); abort();
}
static void fixture(void)
{
    assert(mkdtemp(fixture_dir));
    snprintf(fixture_db,sizeof(fixture_db),"%s/wash.db",fixture_dir);
    snprintf(fixture_auth,sizeof(fixture_auth),"%s/auth",fixture_dir);
    int fd=open(fixture_auth,O_WRONLY|O_CREAT|O_EXCL,0600); assert(fd>=0); FILE *file=fdopen(fd,"w"); assert(file);
    const char *values[]={"00123456","23456789","34567890","45678901"};
    uint8_t salt[16]={0},hash[32]; fprintf(file,"THP1,%u,00000000000000000000000000000000\n",WASH_AUTH_MIN_ITERATIONS);
    for(unsigned i=0;i<4;++i) {
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)values[i],8,salt,16,WASH_AUTH_MIN_ITERATIONS,hash));
        fprintf(file,"%u,",i+1); for(unsigned j=0;j<32;++j) fprintf(file,"%02x",hash[j]); fputc('\n',file);
    }
    fclose(file);
    assert(!setenv("WASH_DATABASE_FILE",fixture_db,1)); assert(!setenv("WASH_PASSWORD_HASH_FILE",fixture_auth,1));
    assert(!setenv("WASH_LOCAL_STATE_FILE","",1)); assert(!setenv("WASH_ALARM_HISTORY_FILE","",1));
}
static void assert_glyphs(lv_obj_t *root)
{
    if(!root || lv_obj_has_flag(root, LV_OBJ_FLAG_HIDDEN)) return;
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
            if(!lv_font_get_glyph_dsc(font, &glyph, c, 0) || glyph.is_placeholder) {
                fprintf(stderr, "Missing user page glyph U+%04x in %s\n", c, lv_label_get_text(root)); abort();
            }
        }
    }
    for(uint32_t i = 0; i < lv_obj_get_child_count(root); ++i) assert_glyphs(lv_obj_get_child(root, i));
}
static void capture(const char *path)
{
    pump(200); lv_refr_now(NULL); FILE *f=fopen(path,"wb"); assert(f); fputs("P6\n1024 600\n255\n",f);
    for(size_t i=0;i<sizeof(framebuffer);i+=3) { uint8_t rgb[]={framebuffer[i+2],framebuffer[i+1],framebuffer[i]}; assert(fwrite(rgb,1,3,f)==3); }
    assert(!fclose(f));
}
int main(void)
{
    fixture(); lv_init(); lv_tick_set_cb(ticks);
    lv_display_t *display=lv_display_create(1024,600); assert(display);
    static _Alignas(LV_DRAW_BUF_ALIGN) uint8_t pixels[1024*20*3];
    lv_display_set_color_format(display,LV_COLOR_FORMAT_RGB888);
    lv_display_set_buffers(display,pixels,NULL,sizeof(pixels),LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(display,flush);
    wifi_fake_t fake; wash_wifi_backend_t backend=wifi_fake_init(&fake,WIFI_FAKE_GOOD);
    wifi_fake_mode(&fake,WIFI_FAKE_GOOD); ui_wifi_test_backend(&backend);
    assert(!ui_test_driver_start("test",0)); assert(!ui_set_language("zh"));
    assert(!ui_set_access_level(2)); assert(!ui_show_screen("parameters")); pump(180);
    click("用户管理"); wait_users(0,"");
    assert(!ui_set_access_level(0));
    click("新增用户"); field(0,"admin"); field(1,"1234"); field(2,"1234");
    if(visible("Text")) { lv_area_t a; lv_obj_get_coords(visible("Text"),&a); fprintf(stderr,"unexpected Text at %d,%d\n",a.x1,a.y1); }
    assert(!visible("Text"));
    assert_glyphs(lv_screen_active());
    capture("/private/tmp/wash-users-add-zh.ppm");
    click("确定"); assert(ui_operations_access_visible());
    ui_test_auth_state_t auth=ui_test_auth_state(); assert(auth.textarea);
    lv_textarea_set_text(auth.textarea,"45678901"); ui_test_submit_access();
    wait_users(1,""); assert(!ui_operations_access_visible());
    click("登录"); field(0,"admin"); field(1,"1234"); click("确定"); wait_users(1,"admin");
    click("新增用户"); field(0,"operator"); field(1,"5678"); field(2,"5678"); field(3,"1"); field(4,"0"); click("确定"); wait_users(2,"admin");
    click("退出登录"); wait_users(2,"");
    click("登录"); field(0,"operator"); field(1,"5678"); click("确定"); wait_users(2,"operator");
    click("新增用户"); assert(visible("请先登录管理员。"));
    click("修改密码"); field(1,"5678"); field(5,"9876"); field(2,"9876"); click("确定"); wait_users(2,"");
    click("登录"); field(0,"operator"); field(1,"9876"); click("确定"); wait_users(2,"operator");
    click("退出登录"); wait_users(2,"");
    click("登录"); field(0,"admin"); field(1,"1234"); click("确定"); wait_users(2,"admin");
    click("删除用户"); field(0,"operator"); click("确定"); wait_users(1,"admin");
    assert(!ui_set_language("en")); pump(200); assert(visible("User management") && visible("Done.")); assert_glyphs(lv_screen_active());
    assert(!ui_set_language("es")); pump(200); assert(visible("Gestión de usuarios") && visible("Completado.")); assert_glyphs(lv_screen_active());
    capture("/private/tmp/wash-users-es.ppm");
    ui_test_driver_stop();
    assert(!unlink(fixture_db)); assert(!unlink(fixture_auth)); assert(!rmdir(fixture_dir));
    puts("user UI: bootstrap authorization, accounts, password changes, administrator checks and languages PASS");
    return 0;
}
