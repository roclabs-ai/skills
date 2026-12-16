#ifndef WIFI_FAKE_H
#define WIFI_FAKE_H
#include "network/wash_wifi_backend.h"
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

enum { WIFI_FAKE_GOOD, WIFI_FAKE_WRONG_KEY, WIFI_FAKE_TIMEOUT, WIFI_FAKE_OLD_IP,
       WIFI_FAKE_SAVE_FAIL, WIFI_FAKE_VERIFY_FAIL, WIFI_FAKE_BACKUP_FAIL,
       WIFI_FAKE_RECOVERY_FAIL, WIFI_FAKE_OLD_UNAVAILABLE, WIFI_FAKE_DELAY };
typedef struct {
    pthread_mutex_t mutex;
    int mode, id, journal, saved, scan_event, wrong_event, dhcp_calls, restores;
    int backups, selects, save_calls, verify_calls, remove_calls, new_dhcp_ready;
    int adds, managed, backup_managed, managed_security;
    int status_failures, has_address, dhcp_stop_calls;
    int recovery_address_blocked, reconfigures, remove_failures;
    int opens, closes, dhcp_dead, dhcp_missing, dhcp_start_failures, scan_failure, scan_blocked;
    int gateway_missing, gateway_other, renew_calls, renew_requires_takeover;
    char target[33], marker[64], psk[65], base_network[33], backup_network[33];
} wifi_fake_t;
static void wifi_fake_pause(unsigned ms)
{ struct timespec pause = {(time_t)(ms / 1000), (long)(ms % 1000) * 1000000L}; nanosleep(&pause, NULL); }
static int fake_open(void *ctx)
{ wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex); ++f->opens; pthread_mutex_unlock(&f->mutex); return 0; }
static void fake_close(void *ctx)
{ wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex); ++f->closes; pthread_mutex_unlock(&f->mutex); }
static int fake_connected(wifi_fake_t *f)
{
    if(f->id == 4) return 0; /* Disabled, stale credentials for the same SSID. */
    return f->id == 1 ? f->mode != WIFI_FAKE_WRONG_KEY && f->mode != WIFI_FAKE_TIMEOUT && f->mode != WIFI_FAKE_DELAY :
        !(f->restores && f->mode == WIFI_FAKE_OLD_UNAVAILABLE);
}
static int fake_request(void *ctx, const char *cmd, char *out, size_t size)
{
    wifi_fake_t *f = ctx;
    pthread_mutex_lock(&f->mutex);
    snprintf(out, size, "OK\n");
    if(!strcmp(cmd, "STATUS")) {
        if(f->status_failures) { --f->status_failures; pthread_mutex_unlock(&f->mutex); return -1; }
        snprintf(out, size, "wpa_state=%s\nid=%d\nssid=%s\nip_address=%s\n",
            fake_connected(f) ? "COMPLETED" : "SCANNING", f->id,
            f->id == 1 ? f->target : f->base_network, f->has_address ? "192.168.1.9" : "");
    }
    else if(!strcmp(cmd, "PING")) snprintf(out, size, "PONG\n");
    else if(!strcmp(cmd, "SCAN")) {
        if(f->scan_failure == 1) snprintf(out, size, "FAIL\n");
        else if(!f->scan_blocked) f->scan_event = 1;
    }
    else if(!strcmp(cmd, "SCAN_RESULTS") && f->scan_failure == 2) {
        pthread_mutex_unlock(&f->mutex); return -1;
    }
    else if(!strcmp(cmd, "SCAN_RESULTS")) snprintf(out, size,
        "bssid / frequency / signal level / flags / ssid\n"
        "00:11:22:33:44:55\t2412\t68\t[WPA2-PSK-CCMP][ESS]\tWorkshop WiFi\n"
        "00:11:22:33:44:66\t2412\t38\t[WPA2-PSK-CCMP][ESS]\tWorkshop WiFi\n"
        "00:11:22:33:44:77\t2412\t52\t[ESS]\tGuest\n"
        "00:11:22:33:44:88\t2412\t60\t[WPA2-EAP-CCMP][ESS]\tOffice Enterprise\n"
        "00:11:22:33:44:99\t2412\t50\t[WPA3-SAE-CCMP][ESS]\tSAE only\n"
        "00:11:22:33:44:aa\t2412\t45\t[WPA2-PSK-CCMP][ESS]\tA\\x20B\\\\C\n");
    else if(!strcmp(cmd, "ADD_NETWORK")) { ++f->adds; f->managed = 1; snprintf(out, size, "1\n"); }
    else if(!strcmp(cmd, "GET_NETWORK 1 id_str")) snprintf(out, size, "\"%s\"\n", f->marker);
    else if(!strcmp(cmd, "GET_NETWORK 1 key_mgmt")) snprintf(out, size, "%s\n", f->managed_security == WASH_WIFI_PSK ? "WPA-PSK" : "NONE");
    else if(!strncmp(cmd, "GET_NETWORK ", 12)) snprintf(out, size, "FAIL\n");
    else if(!strncmp(cmd, "SET_NETWORK 1 key_mgmt ", 23)) f->managed_security = strstr(cmd, "WPA-PSK") ? WASH_WIFI_PSK : WASH_WIFI_OPEN;
    else if(!strncmp(cmd, "SET_NETWORK 1 ssid ", 19)) {
        const char *hex = cmd + 19; size_t i;
        for(i = 0; hex[i * 2] && i < 32; ++i) { unsigned value; assert(sscanf(hex + i * 2, "%2x", &value) == 1); f->target[i] = (char)value; }
        f->target[i] = 0;
    } else if(!strncmp(cmd, "SET_NETWORK 1 psk ", 18)) {
        const char *value = cmd + 18; size_t n = strlen(value);
        if(value[0] == '"') { ++value; n -= 2; }
        assert(n <= 64); memcpy(f->psk, value, n); f->psk[n] = 0;
    } else if(!strncmp(cmd, "SET_NETWORK 1 id_str \"", 22)) {
        snprintf(f->marker, sizeof(f->marker), "%s", cmd + 22); size_t n = strlen(f->marker); if(n) f->marker[n - 1] = 0;
    } else if(!strncmp(cmd, "SELECT_NETWORK ", 15)) {
        assert(sscanf(cmd + 15, "%d", &f->id) == 1); ++f->selects;
    } else if(!strcmp(cmd, "SAVE_CONFIG")) {
        ++f->save_calls; f->saved = 1;
        if(f->mode == WIFI_FAKE_SAVE_FAIL || f->mode == WIFI_FAKE_RECOVERY_FAIL || f->mode == WIFI_FAKE_OLD_UNAVAILABLE) snprintf(out, size, "FAIL\n");
    } else if(!strcmp(cmd, "RECONFIGURE")) { f->id = 5; ++f->reconfigures; }
    else if(!strcmp(cmd, "LIST_NETWORKS")) {
        int n = snprintf(out, size, "network id / ssid / bssid / flags\n4\t%s\tany\t[DISABLED]\n5\t%s\tany\t[CURRENT]\n", f->base_network, f->base_network);
        if(f->managed && n > 0 && (size_t)n < size)
            snprintf(out + n, size - (size_t)n, "1\t%s\tany\t%s\n", f->target, f->id == 1 ? "[CURRENT]" : "[DISABLED]");
    }
    pthread_mutex_unlock(&f->mutex); return 0;
}
static int fake_event(void *ctx, char *out, size_t size, unsigned wait)
{
    wifi_fake_t *f = ctx; int got = 0;
    pthread_mutex_lock(&f->mutex);
    if(f->scan_event) { snprintf(out, size, "<3>CTRL-EVENT-SCAN-RESULTS"); f->scan_event = 0; got = 1; }
    else if(f->id == 1 && f->mode == WIFI_FAKE_WRONG_KEY && !f->wrong_event) {
        f->wrong_event = 1; snprintf(out, size, "<3>CTRL-EVENT-SSID-TEMP-DISABLED id=1 ssid=\"Workshop WiFi\" auth_failures=1 duration=10 reason=WRONG_KEY"); got = 1;
    }
    pthread_mutex_unlock(&f->mutex);
    if(!got && wait) wifi_fake_pause(wait > 10 ? 10 : wait);
    return got;
}
static int fake_journal(void *ctx, int op)
{
    wifi_fake_t *f = ctx; int rc = 0;
    pthread_mutex_lock(&f->mutex);
    if(op == 0) rc = f->journal;
    if(op == 1) { ++f->backups; if(f->mode == WIFI_FAKE_BACKUP_FAIL || f->journal) rc = -1; else { f->journal = 1; f->backup_managed = f->managed; snprintf(f->backup_network, sizeof(f->backup_network), "%s", f->base_network); } }
    if(op == 2) { ++f->restores; if(f->mode == WIFI_FAKE_RECOVERY_FAIL || !f->journal) rc = -1; else { f->saved = 0; f->managed = f->backup_managed; snprintf(f->base_network, sizeof(f->base_network), "%s", f->backup_network); } }
    if(op == 3) {
        assert(f->journal);
        if(f->remove_failures) { --f->remove_failures; rc = -1; }
        else { f->journal = 0; ++f->remove_calls; if(f->saved) snprintf(f->base_network, sizeof(f->base_network), "%s", f->target); }
    }
    pthread_mutex_unlock(&f->mutex); return rc;
}
static int fake_verify(void *ctx, const char *marker, const char *ssid, const char *psk, wash_wifi_security_t security)
{
    wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex);
    assert(f->saved && f->journal && !strcmp(f->target, ssid));
    assert(!strcmp(f->marker, marker));
    if(security == WASH_WIFI_PSK) assert(!strcmp(psk, f->psk));
    ++f->verify_calls; int rc = f->mode == WIFI_FAKE_VERIFY_FAIL ? -1 : 0;
    pthread_mutex_unlock(&f->mutex); return rc;
}
static int fake_dhcp_stop(void *ctx)
{ wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex); ++f->dhcp_stop_calls; f->has_address = 0; f->dhcp_missing = 1; pthread_mutex_unlock(&f->mutex); return 0; }
static int fake_dhcp(void *ctx)
{
    wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex); ++f->dhcp_calls;
    int failed = f->dhcp_start_failures > 0;
    if(failed) --f->dhcp_start_failures;
    else { f->has_address = 1; f->dhcp_dead = 0; f->dhcp_missing = 0; f->gateway_missing = 0; }
    pthread_mutex_unlock(&f->mutex); return failed ? -1 : 0;
}
static int fake_ready(void *ctx)
{
    wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex);
    int ready = f->has_address && f->dhcp_calls > 0 && !(f->id == 1 && f->mode == WIFI_FAKE_OLD_IP);
    if(f->restores && f->id != 1 && f->recovery_address_blocked) ready = 0;
    if(f->dhcp_dead) ready = -1;
    if(ready > 0 && f->id == 1) ++f->new_dhcp_ready;
    pthread_mutex_unlock(&f->mutex); return ready;
}
static int fake_running(void *ctx)
{
    wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex);
    int running = !f->dhcp_missing && !f->dhcp_dead;
    pthread_mutex_unlock(&f->mutex); return running;
}
static int fake_gateway(void *ctx)
{
    wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex);
    int state = !f->gateway_missing ? 1 : f->gateway_other ? -1 : 0;
    pthread_mutex_unlock(&f->mutex); return state;
}
static int fake_renew(void *ctx)
{
    wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex);
    ++f->renew_calls; int takeover = f->renew_requires_takeover;
    if(!takeover) f->gateway_missing = 0;
    pthread_mutex_unlock(&f->mutex); return takeover ? 1 : 0;
}
static void fake_addresses(void *ctx, wash_wifi_snapshot_t *s)
{ wifi_fake_t *f = ctx; pthread_mutex_lock(&f->mutex); snprintf(s->ip, sizeof(s->ip), "%s", f->has_address ? "192.168.1.9" : ""); s->wired = 0; pthread_mutex_unlock(&f->mutex); }
static wash_wifi_backend_t wifi_fake_init(wifi_fake_t *f, int mode)
{
    memset(f, 0, sizeof(*f)); pthread_mutex_init(&f->mutex, NULL); f->mode = mode; snprintf(f->base_network, sizeof(f->base_network), "Original WiFi"); snprintf(f->backup_network, sizeof(f->backup_network), "Original WiFi");
    f->has_address = 1;
    return (wash_wifi_backend_t){.context=f, .open=fake_open, .close=fake_close,
        .request=fake_request, .event=fake_event, .journal=fake_journal, .verify_saved=fake_verify,
        .dhcp_stop=fake_dhcp_stop, .dhcp_start=fake_dhcp, .dhcp_ready=fake_ready, .dhcp_running=fake_running,
        .gateway_state=fake_gateway, .dhcp_renew=fake_renew, .read_addresses=fake_addresses,
        .connect_timeout_ms=300, .address_timeout_ms=250, .scan_timeout_ms=200, .idle_address_grace_ms=100};
}
static void wifi_fake_mode(wifi_fake_t *f, int mode)
{ pthread_mutex_lock(&f->mutex); f->mode = mode; f->wrong_event = 0; pthread_mutex_unlock(&f->mutex); }
#endif
