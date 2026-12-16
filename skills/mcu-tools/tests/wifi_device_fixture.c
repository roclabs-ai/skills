/* Manual device acceptance helper. This is never linked into wash-panel.
 * Capture the actual framebuffer and inject an explicit tap into an inspected
 * input device. It does not read credentials or submit any machine command. */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

static int inspect(const char *path)
{
    int fd = open(path, O_RDONLY); if(fd < 0) return 1;
    char name[128] = {0}; ioctl(fd, EVIOCGNAME(sizeof(name)), name); printf("input=%s name=%s\n", path, name);
    unsigned codes[] = {ABS_X, ABS_Y, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_SLOT, ABS_MT_TRACKING_ID};
    for(unsigned i = 0; i < sizeof(codes)/sizeof(codes[0]); ++i) {
        struct input_absinfo info;
        if(!ioctl(fd, EVIOCGABS(codes[i]), &info)) printf("axis=%u min=%d max=%d value=%d\n", codes[i], info.minimum, info.maximum, info.value);
    }
    close(fd); return 0;
}
static int capture(const char *path)
{
    int fd = open("/dev/fb0", O_RDONLY); if(fd < 0) return 1;
    struct fb_var_screeninfo v; struct fb_fix_screeninfo f;
    if(ioctl(fd, FBIOGET_VSCREENINFO, &v) || ioctl(fd, FBIOGET_FSCREENINFO, &f)) { close(fd); return 1; }
    if(v.xres != 1024 || v.yres != 600 || (v.bits_per_pixel != 32 && v.bits_per_pixel != 16)) { close(fd); return 1; }
    unsigned char *pixels = mmap(NULL, f.smem_len, PROT_READ, MAP_SHARED, fd, 0);
    if(pixels == MAP_FAILED) { close(fd); return 1; }
    FILE *file = fopen(path, "wb"); if(!file) { munmap(pixels, f.smem_len); close(fd); return 1; }
    fprintf(file, "P6\n%u %u\n255\n", v.xres, v.yres);
    unsigned bytes = v.bits_per_pixel / 8;
    for(unsigned y = 0; y < v.yres; ++y) for(unsigned x = 0; x < v.xres; ++x) {
        size_t offset = (y + v.yoffset) * f.line_length + (x + v.xoffset) * bytes;
        if(offset + bytes > f.smem_len) { fclose(file); munmap(pixels, f.smem_len); close(fd); return 1; }
        uint32_t value = 0; memcpy(&value, pixels + offset, bytes);
        unsigned char rgb[] = {
            (unsigned char)(((value >> v.red.offset) & ((1u << v.red.length)-1)) * 255 / ((1u << v.red.length)-1)),
            (unsigned char)(((value >> v.green.offset) & ((1u << v.green.length)-1)) * 255 / ((1u << v.green.length)-1)),
            (unsigned char)(((value >> v.blue.offset) & ((1u << v.blue.length)-1)) * 255 / ((1u << v.blue.length)-1))};
        if(fwrite(rgb, 1, 3, file) != 3) { fclose(file); munmap(pixels, f.smem_len); close(fd); return 1; }
    }
    int rc = fclose(file); munmap(pixels, f.smem_len); close(fd);
    printf("framebuffer=%ux%u depth=%u captured\n", v.xres, v.yres, v.bits_per_pixel); return rc ? 1 : 0;
}
static void pause_ms(long ms) { struct timespec ts = {ms / 1000, ms % 1000 * 1000000L}; nanosleep(&ts, NULL); }
static int send_event(int fd, unsigned type, unsigned code, int value)
{
    struct input_event event = {0}; event.type = (uint16_t)type; event.code = (uint16_t)code; event.value = value;
    return write(fd, &event, sizeof(event)) == (ssize_t)sizeof(event) ? 0 : -1;
}
static int tap(const char *path, int x, int y)
{
    if(x < 0 || x >= 1024 || y < 0 || y >= 600) return 1;
    int fd = open(path, O_WRONLY); if(fd < 0) return 1;
    struct input_absinfo ax, ay;
    int multi = ioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), &ax) == 0 && ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), &ay) == 0;
    if(!multi && (ioctl(fd, EVIOCGABS(ABS_X), &ax) || ioctl(fd, EVIOCGABS(ABS_Y), &ay))) { close(fd); return 1; }
    int raw_x = ax.minimum + (int)((int64_t)x * (ax.maximum - ax.minimum) / 1023);
    int raw_y = ay.minimum + (int)((int64_t)y * (ay.maximum - ay.minimum) / 599);
    int rc = 0;
    if(multi) { rc |= send_event(fd, EV_ABS, ABS_MT_SLOT, 0); rc |= send_event(fd, EV_ABS, ABS_MT_TRACKING_ID, 1); }
    rc |= send_event(fd, EV_ABS, multi ? ABS_MT_POSITION_X : ABS_X, raw_x);
    rc |= send_event(fd, EV_ABS, multi ? ABS_MT_POSITION_Y : ABS_Y, raw_y);
    rc |= send_event(fd, EV_KEY, BTN_TOUCH, 1); rc |= send_event(fd, EV_SYN, SYN_REPORT, 0);
    pause_ms(200);
    if(multi) rc |= send_event(fd, EV_ABS, ABS_MT_TRACKING_ID, -1);
    rc |= send_event(fd, EV_KEY, BTN_TOUCH, 0); rc |= send_event(fd, EV_SYN, SYN_REPORT, 0);
    pause_ms(160); close(fd); return rc ? 1 : 0;
}
int main(int argc, char **argv)
{
    if(argc == 3 && !strcmp(argv[1], "inspect")) return inspect(argv[2]);
    if(argc == 3 && !strcmp(argv[1], "capture")) return capture(argv[2]);
    if(argc == 5 && !strcmp(argv[1], "tap")) return tap(argv[2], atoi(argv[3]), atoi(argv[4]));
    fputs("usage: wifi-device-fixture inspect INPUT | capture FILE.ppm | tap INPUT X Y\n", stderr); return 2;
}
