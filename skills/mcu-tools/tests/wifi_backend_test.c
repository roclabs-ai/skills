/* Exercise the production Linux backend with isolated files and fake interface
 * addresses. No host network command is run, including on macOS. */
#include "network/wash_wifi_backend.h"
#include <arpa/inet.h>
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static char fixture_dir[] = "/tmp/wash-wifi-backend-XXXXXX";
static const char *mapped_path(const char *path, char out[512])
{
    const char *suffix = NULL;
    if(!strncmp(path, "/tmp/wash-panel-wifi/", 21)) suffix = path + 21;
    if(suffix) snprintf(out, 512, "%s/runtime/%s", fixture_dir, suffix);
    else if(!strncmp(path, "/proc", 5)) snprintf(out, 512, "%s%s", fixture_dir, path);
    else if(!strcmp(path, "/etc/resolv.conf")) snprintf(out, 512, "%s/resolv", fixture_dir);
    else if(!strcmp(path, "/sys/class/net/eth0/carrier")) snprintf(out, 512, "%s/carrier", fixture_dir);
    else { fprintf(stderr, "Unexpected backend path: %s\n", path); abort(); }
    return out;
}
static FILE *fixture_fopen(const char *path, const char *mode)
{ char out[512]; return fopen(mapped_path(path, out), mode); }
static int fixture_open(const char *path, int flags, ...)
{
    mode_t mode = 0;
    if(flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = (mode_t)va_arg(ap, int); va_end(ap); }
    char out[512]; return open(mapped_path(path, out), flags, mode);
}
static DIR *fixture_opendir(const char *path)
{ char out[512]; return opendir(mapped_path(path, out)); }
static int fixture_getifaddrs(struct ifaddrs **out)
{
    static struct sockaddr_in address;
    static struct ifaddrs interface;
    memset(&address, 0, sizeof(address)); memset(&interface, 0, sizeof(interface));
    address.sin_family = AF_INET; assert(inet_pton(AF_INET, "192.168.4.10", &address.sin_addr) == 1);
    interface.ifa_name = "wlan0"; interface.ifa_addr = (struct sockaddr *)&address;
    *out = &interface; return 0;
}
static void fixture_freeifaddrs(struct ifaddrs *head) { (void)head; }
static int kill_calls, kill_signal; static pid_t kill_pid;
static int fixture_kill(pid_t pid, int sig)
{ ++kill_calls; kill_pid = pid; kill_signal = sig; return 0; }

/* macOS lacks this flag; socket creation is outside these DHCP probes. */
#ifndef SOCK_CLOEXEC
#define SOCK_CLOEXEC 0
#endif
#define WASH_WIFI_DEVICE_TESTING
#define fopen(...) fixture_fopen(__VA_ARGS__)
#define open(...) fixture_open(__VA_ARGS__)
#define opendir(...) fixture_opendir(__VA_ARGS__)
#define getifaddrs(...) fixture_getifaddrs(__VA_ARGS__)
#define freeifaddrs(...) fixture_freeifaddrs(__VA_ARGS__)
#define kill(...) fixture_kill(__VA_ARGS__)
#include "network/wash_wifi_device.c"
#undef fopen
#undef open
#undef opendir
#undef getifaddrs
#undef freeifaddrs
#undef kill

static void put(const char *relative, const void *data, size_t length)
{
    char path[512]; snprintf(path, sizeof(path), "%s/%s", fixture_dir, relative);
    FILE *file = fopen(path, "w"); assert(file);
    assert(fwrite(data, 1, length, file) == length); assert(!fclose(file));
}
static void remove_file(const char *relative)
{ char path[512]; snprintf(path, sizeof(path), "%s/%s", fixture_dir, relative); assert(!unlink(path)); }
static void pause_briefly(void)
{ struct timespec delay = {0, 5000000}; nanosleep(&delay, NULL); }
static void collect_exit(device_t *device, int through_status)
{
    for(int i = 0; i < 200 && device->dhcp_child; ++i) {
        if(through_status) { wash_wifi_snapshot_t status = {0}; addresses(device, &status); }
        else (void)dhcp_ready(device);
        if(device->dhcp_child) pause_briefly();
    }
    assert(!device->dhcp_child);
}
int main(void)
{
    assert(mkdtemp(fixture_dir));
    const char *dirs[] = {"runtime", "proc", "proc/8001", "proc/net"};
    for(size_t i = 0; i < sizeof(dirs)/sizeof(dirs[0]); ++i) {
        char path[512]; snprintf(path, sizeof(path), "%s/%s", fixture_dir, dirs[i]); assert(!mkdir(path, 0700));
    }
    device_t device = {.monitor = -1, .lock = -1};
    assert(dhcp_ready(&device) == -1); /* No process and no lease. */

    int pipefd[2]; assert(!pipe(pipefd));
    device.dhcp_child = fork(); assert(device.dhcp_child >= 0);
    if(!device.dhcp_child) {
        close(pipefd[1]); char byte; (void)read(pipefd[0], &byte, 1); close(pipefd[0]); _exit(0);
    }
    close(pipefd[0]);
    assert(dhcp_ready(&device) == 0); /* Live launcher, not yet a daemon. */
    const char wlan_args[] = "udhcpc\0-i\0wlan0\0";
    put("proc/8001/cmdline", wlan_args, sizeof(wlan_args) - 1);
    close(pipefd[1]); collect_exit(&device, 1);
    assert(!device.dhcp_failed && dhcp_ready(&device) == 0); /* Daemon handoff before PID file. */
    put("runtime/udhcpc.pid", "8001\n", 5);
    assert(dhcp_ready(&device) == 0); /* Live daemon is still acquiring a lease. */
    const char lease[] = "192.168.4.10 192.168.4.1 192.168.4.1\n";
    put("runtime/lease", lease, sizeof(lease) - 1);
    const char dns[] = "nameserver 192.168.4.1\n";
    put("resolv", dns, sizeof(dns) - 1);
    struct in_addr gateway; assert(inet_pton(AF_INET, "192.168.4.1", &gateway) == 1);
    char route[80]; int n = snprintf(route, sizeof(route), "wlan0 00000000 %08lx 0003\n", (unsigned long)gateway.s_addr);
    put("proc/net/route", route, (size_t)n);
    assert(dhcp_ready(&device) == 1 && gateway_state(&device) == 1);
    const char other_route[] = "eth0 00000000 01020304 0003\n";
    put("proc/net/route", other_route, sizeof(other_route) - 1);
    assert(gateway_state(&device) == -1 && dhcp_renew(&device) == -1 && !kill_calls);
    const char no_route[] = "wlan0 00000001 00000000 0001\n";
    put("proc/net/route", no_route, sizeof(no_route) - 1);
    assert(gateway_state(&device) == 0 && dhcp_renew(&device) == 1 && !kill_calls);
    const char managed_args[] = "udhcpc\0-i\0wlan0\0-s\0/tmp/wash-panel-wifi/lease.sh\0";
    put("proc/8001/cmdline", managed_args, sizeof(managed_args) - 1);
    assert(dhcp_renew(&device) == 0 && kill_calls == 1 && kill_pid == 8001 && kill_signal == SIGUSR1);
    put("proc/net/route", route, (size_t)n);
    remove_file("proc/8001/cmdline");
    assert(dhcp_ready(&device) == -1); /* A stale PID and lease do not keep a dead daemon alive. */
    const char wired_args[] = "udhcpc\0-i\0eth0\0";
    put("proc/8001/cmdline", wired_args, sizeof(wired_args) - 1);
    assert(dhcp_ready(&device) == -1);
    remove_file("proc/8001/cmdline");
    remove_file("runtime/udhcpc.pid"); remove_file("runtime/lease");

    for(int status_first = 0; status_first < 2; ++status_first) {
        device.dhcp_failed = 0;
        device.dhcp_child = fork(); assert(device.dhcp_child >= 0);
        if(!device.dhcp_child) _exit(23);
        collect_exit(&device, status_first);
        assert(device.dhcp_failed && dhcp_ready(&device) == -1);
        device_close(&device); assert(device.dhcp_failed && dhcp_ready(&device) == -1);
    }
    remove_file("resolv"); remove_file("proc/net/route");
    for(size_t i = sizeof(dirs)/sizeof(dirs[0]); i > 0; --i) {
        char path[512]; snprintf(path, sizeof(path), "%s/%s", fixture_dir, dirs[i - 1]); assert(!rmdir(path));
    }
    assert(!rmdir(fixture_dir));
    puts("wifi backend: DHCP liveness, route ownership, safe renewal and stale lease checks PASS");
    return 0;
}
