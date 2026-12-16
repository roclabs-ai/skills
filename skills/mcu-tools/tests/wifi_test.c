#include "wifi_fake.h"
#include "platform/wash_cond.h"
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>
#include <signal.h>
#include "network/wash_wifi_config.h"

static wash_wifi_snapshot_t wait_idle(wash_wifi_t *wifi)
{
    wash_wifi_snapshot_t s; uint64_t end = wash_monotonic_ms() + 2500;
    do { wash_wifi_snapshot(wifi, &s); if(!s.busy) return s; wifi_fake_pause(5); } while(wash_monotonic_ms() < end);
    fprintf(stderr, "Wi-Fi did not finish: phase %d\n", s.phase); abort();
}
static void credentials(void)
{
    assert(wash_wifi_valid_credentials("A \\\" $() B", "aB1!#\\\"xy", WASH_WIFI_PSK));
    assert(!wash_wifi_valid_credentials("network", "1234567", WASH_WIFI_PSK));
    assert(!wash_wifi_valid_credentials("network", "12345678\n", WASH_WIFI_PSK));
    assert(!wash_wifi_valid_credentials("network\nX", "12345678", WASH_WIFI_PSK));
    assert(wash_wifi_valid_credentials("network", "", WASH_WIFI_OPEN));
    assert(!wash_wifi_valid_credentials("network", "12345678", WASH_WIFI_OPEN));
    assert(wash_wifi_valid_credentials("network", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", WASH_WIFI_PSK));
    assert(!wash_wifi_valid_credentials("network", "x123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef", WASH_WIFI_PSK));
    char out[33]; assert(!wash_wifi_decode_ssid("A\\x20B\\\\C", out) && !strcmp(out, "A B\\C"));
    assert(wash_wifi_decode_ssid("A\\x00B", out)); assert(wash_wifi_decode_ssid("A\\x", out));
}
static void scenario(int mode, wash_wifi_phase_t expected, wash_wifi_error_t error)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, mode);
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_scan(wifi)); wash_wifi_snapshot_t s = wait_idle(wifi);
    assert(s.ap_count == 5 && s.scan_revision == 1);
    assert(!strcmp(s.aps[0].ssid, "Workshop WiFi") && s.aps[0].signal == 68);
    assert(s.aps[1].security == WASH_WIFI_UNSUPPORTED);
    /* Keep the first operation in flight while checking busy rejection.
     * An immediate fake result may otherwise finish before the second call. */
    pthread_mutex_lock(&fake.mutex);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "aB1!#\\\"xy", WASH_WIFI_PSK));
    wash_wifi_snapshot(wifi, &s); assert(s.busy);
    assert(wash_wifi_connect(wifi, "Other network", "12345678", WASH_WIFI_PSK));
    pthread_mutex_unlock(&fake.mutex);
    if(mode == WIFI_FAKE_DELAY) { wifi_fake_pause(40); wash_wifi_cancel(wifi); }
    s = wait_idle(wifi);
    if(s.phase != expected || s.error != error) fprintf(stderr, "mode=%d phase=%d error=%d\n", mode, s.phase, s.error);
    assert(s.phase == expected && s.error == error);
    assert(fake.backups == 1);
    if(expected == WASH_WIFI_SAVED) {
        assert(fake.saved && !fake.journal && fake.verify_calls == 1 && fake.dhcp_calls == 1 && fake.new_dhcp_ready);
    } else if(expected == WASH_WIFI_RESTORED) {
        assert(!fake.saved && !fake.journal && fake.restores == 1 && s.connected && !strcmp(s.ssid, "Original WiFi"));
        assert(fake.id == 5); /* Restored profile IDs may change. */
    } else if(expected == WASH_WIFI_RECOVERY_FAILED) {
        assert(fake.journal && fake.restores == 1);
        wifi_fake_mode(&fake, WIFI_FAKE_GOOD);
        if(mode == WIFI_FAKE_OLD_UNAVAILABLE) {
            assert(s.recovery_error == WASH_WIFI_TIMEOUT);
            assert(!wash_wifi_scan(wifi)); s = wait_idle(wifi);
            assert(s.recovery_pending && fake.backups == 1);
            assert(!wash_wifi_connect(wifi, "Another WiFi", "12345678", WASH_WIFI_PSK));
            s = wait_idle(wifi);
            assert(s.phase == WASH_WIFI_SAVED && !fake.journal && fake.backups == 1);
        } else {
            assert(!wash_wifi_recover(wifi)); s = wait_idle(wifi);
            assert(s.phase == WASH_WIFI_RESTORED && !fake.journal);
        }
    } else { assert(!fake.selects && !fake.journal && !fake.save_calls); }
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
}
static void interrupted_start_and_stop(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    fake.journal = 1; fake.saved = 1; fake.id = 1;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend));
    wash_wifi_snapshot_t s = wait_idle(wifi);
    assert(s.phase == WASH_WIFI_RESTORED && !fake.saved && !fake.journal);
    wifi_fake_mode(&fake, WIFI_FAKE_DELAY);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
    wifi_fake_pause(30);
    assert(!wash_wifi_stop(wifi)); assert(!fake.saved && !fake.journal && fake.restores == 2);
    pthread_mutex_destroy(&fake.mutex);
}

static void repeated_save(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    for(int i = 0; i < 3; ++i) {
        assert(!wash_wifi_connect(wifi, "Workshop WiFi", i ? "new-password" : "12345678", WASH_WIFI_PSK));
        assert(wait_idle(wifi).phase == WASH_WIFI_SAVED);
        assert(fake.adds == 1 && fake.backups == i + 1 && !fake.journal);
    }
    /* Same name with different security must get its own profile. */
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "", WASH_WIFI_OPEN));
    assert(wait_idle(wifi).phase == WASH_WIFI_SAVED && fake.adds == 2);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
}

static void status_failure_before_switch(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_WRONG_KEY);
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend));
    wash_wifi_snapshot_t before = wait_idle(wifi);
    assert(before.connected && before.ip[0]);
    pthread_mutex_lock(&fake.mutex);
    fake.status_failures = 1;
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
    pthread_mutex_unlock(&fake.mutex);
    wash_wifi_snapshot_t after = wait_idle(wifi);
    assert(after.phase == WASH_WIFI_FAILED && after.error == WASH_WIFI_CONTROL_ERROR);
    assert(after.connected && !strcmp(after.ssid, before.ssid) && !strcmp(after.ip, before.ip));
    assert(!after.recovery_pending && !fake.journal && !fake.backups && !fake.restores);
    assert(!fake.adds && !fake.selects && !fake.save_calls && !fake.remove_calls);
    assert(!fake.dhcp_stop_calls && !fake.dhcp_calls);

    /* Once STATUS is available, a failed connection must restore the original
     * network AND its address before discarding the recovery journal. */
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
    after = wait_idle(wifi);
    assert(after.phase == WASH_WIFI_RESTORED && after.error == WASH_WIFI_AUTH_ERROR);
    assert(after.connected && !strcmp(after.ssid, before.ssid) && !strcmp(after.ip, before.ip));
    assert(!after.recovery_pending && !fake.journal && fake.backups == 1 && fake.restores == 1);
    assert(fake.dhcp_stop_calls == 1 && fake.dhcp_calls == 1 && fake.remove_calls == 1);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);

    backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    fake.id = 4; /* A valid disconnected status must still permit connecting. */
    assert(!wash_wifi_start(&wifi, &backend));
    before = wait_idle(wifi); assert(before.available && !before.connected);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
    after = wait_idle(wifi);
    assert(after.phase == WASH_WIFI_SAVED && after.connected && after.ip[0]);
    assert(!strcmp(after.ssid, "Workshop WiFi") && !fake.journal);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    puts("wifi: failed initial STATUS preserves the original connection; retry restores its address; disconnected start remains supported PASS");
}

static void shutdown_budget(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_OLD_UNAVAILABLE);
    backend.connect_timeout_ms = 20000;
    backend.shutdown_timeout_ms = 100;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
    uint64_t deadline = wash_monotonic_ms() + 2500;
    for(;;) {
        wash_wifi_snapshot_t snapshot; wash_wifi_snapshot(wifi, &snapshot);
        if(snapshot.phase == WASH_WIFI_RESTORING) break;
        assert(wash_monotonic_ms() < deadline); wifi_fake_pause(5);
    }
    uint64_t started = wash_monotonic_ms();
    assert(wash_wifi_stop(wifi) == -1);
    uint64_t elapsed = wash_monotonic_ms() - started;
    assert(elapsed >= 90 && elapsed < 600 && fake.journal && !fake.remove_calls);
    pthread_mutex_destroy(&fake.mutex);
}

static wash_wifi_snapshot_t wait_restored(wash_wifi_t *wifi)
{
    uint64_t deadline = wash_monotonic_ms() + 2500;
    wash_wifi_snapshot_t s;
    do {
        wash_wifi_snapshot(wifi, &s);
        if(!s.busy && s.phase == WASH_WIFI_RESTORED) return s;
        wifi_fake_pause(5);
    } while(wash_monotonic_ms() < deadline);
    fprintf(stderr, "Late recovery did not finish: phase=%d pending=%d\n", s.phase, s.recovery_pending);
    abort();
}

static void late_address_recovery(void)
{
    /* Cover idle completion, retry with a lease already present, retry while
     * DHCP is still waiting, wrong SSID, and failed journal removal. */
    for(int test = 0; test < 5; ++test) {
        wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_WRONG_KEY);
        fake.recovery_address_blocked = 1;
        wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
        assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
        wash_wifi_snapshot_t s = wait_idle(wifi);
        assert(s.phase == WASH_WIFI_RECOVERY_FAILED && s.recovery_error == WASH_WIFI_ADDRESS_ERROR);
        assert(s.recovery_pending && fake.journal && fake.dhcp_calls == 1 && fake.restores == 1);
        pthread_mutex_lock(&fake.mutex);
        if(test == 3) snprintf(fake.base_network, sizeof(fake.base_network), "Different WiFi");
        if(test == 4) fake.remove_failures = 1;
        if(test != 2) fake.recovery_address_blocked = 0;
        if(test == 1 || test == 2) assert(!wash_wifi_recover(wifi));
        pthread_mutex_unlock(&fake.mutex);
        if(test == 2) {
            wifi_fake_pause(80);
            pthread_mutex_lock(&fake.mutex); fake.recovery_address_blocked = 0; pthread_mutex_unlock(&fake.mutex);
        }
        if(test == 3) {
            wifi_fake_pause(1100);
            s = wait_idle(wifi);
            assert(s.recovery_pending && s.phase == WASH_WIFI_RECOVERY_FAILED);
            pthread_mutex_lock(&fake.mutex);
            assert(fake.journal && !fake.remove_calls);
            snprintf(fake.base_network, sizeof(fake.base_network), "Original WiFi");
            pthread_mutex_unlock(&fake.mutex);
        }
        s = wait_restored(wifi);
        assert(!s.recovery_pending && s.recovery_error == WASH_WIFI_OK && s.connected && s.ip[0]);
        assert(!strcmp(s.ssid, "Original WiFi"));
        assert(fake.backups == 1 && fake.restores == 1 && fake.reconfigures == 1);
        assert(fake.dhcp_calls == 1 && fake.dhcp_stop_calls == 1 && fake.remove_calls == 1 && !fake.journal);
        /* Completion must not make the next failed connection skip rollback. */
        wifi_fake_mode(&fake, WIFI_FAKE_WRONG_KEY);
        assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
        s = wait_idle(wifi);
        assert(s.phase == WASH_WIFI_RESTORED && !s.recovery_pending);
        assert(fake.backups == 2 && fake.restores == 2 && fake.dhcp_calls == 2);
        assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    }
    puts("wifi: late lease completes automatically; retries preserve active DHCP and address; wrong SSID stays pending; cleanup and subsequent rollback PASS");
}

static void dead_dhcp_retry(void)
{
    for(int polled = 0; polled < 2; ++polled) {
        wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_WRONG_KEY);
        fake.recovery_address_blocked = 1;
        wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
        assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
        assert(wait_idle(wifi).phase == WASH_WIFI_RECOVERY_FAILED);
        pthread_mutex_lock(&fake.mutex);
        fake.dhcp_dead = 1; fake.recovery_address_blocked = 0;
        if(!polled) assert(!wash_wifi_recover(wifi));
        pthread_mutex_unlock(&fake.mutex);
        if(polled) {
            wifi_fake_pause(1100); assert(wait_idle(wifi).recovery_pending);
            assert(!wash_wifi_recover(wifi));
        }
        wash_wifi_snapshot_t s = wait_idle(wifi);
        assert(s.phase == WASH_WIFI_RESTORED && !s.recovery_pending && s.connected && s.ip[0]);
        assert(fake.dhcp_calls == 2 && fake.restores == 1 && fake.reconfigures == 1 && !fake.journal);
        assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    }
    puts("wifi: retry restarts a dead DHCP client on the first click, before or after idle detection PASS");
}

static void dead_dhcp_automatic_recovery(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_WRONG_KEY);
    fake.recovery_address_blocked = 1;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
    assert(wait_idle(wifi).phase == WASH_WIFI_RECOVERY_FAILED);
    pthread_mutex_lock(&fake.mutex);
    fake.dhcp_dead = 1; fake.recovery_address_blocked = 0; fake.dhcp_start_failures = 1;
    snprintf(fake.base_network, sizeof(fake.base_network), "Other saved WiFi");
    pthread_mutex_unlock(&fake.mutex);
    wifi_fake_pause(1200);
    pthread_mutex_lock(&fake.mutex);
    assert(fake.dhcp_calls == 1 && fake.journal);
    snprintf(fake.base_network, sizeof(fake.base_network), "Original WiFi");
    pthread_mutex_unlock(&fake.mutex);
    uint64_t deadline = wash_monotonic_ms() + 8000;
    int attempts;
    do {
        wifi_fake_pause(20);
        pthread_mutex_lock(&fake.mutex); attempts = fake.dhcp_calls; pthread_mutex_unlock(&fake.mutex);
    } while(attempts < 2 && wash_monotonic_ms() < deadline);
    assert(attempts == 2);
    wifi_fake_pause(1100);
    pthread_mutex_lock(&fake.mutex); assert(fake.dhcp_calls == 2 && fake.journal); pthread_mutex_unlock(&fake.mutex);
    deadline = wash_monotonic_ms() + 8000;
    wash_wifi_snapshot_t s;
    do {
        wifi_fake_pause(20); wash_wifi_snapshot(wifi, &s);
    } while((s.busy || s.phase != WASH_WIFI_RESTORED) && wash_monotonic_ms() < deadline);
    assert(!s.busy && s.phase == WASH_WIFI_RESTORED && !s.recovery_pending && s.ip[0]);
    assert(!strcmp(s.ssid, "Original WiFi"));
    assert(fake.dhcp_calls == 3 && fake.restores == 1 && fake.reconfigures == 1 && !fake.journal);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    puts("wifi: dead DHCP recovery retries safely without touching another network PASS");
}

static void idle_missing_dhcp_recovery(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    fake.has_address = 0;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    wifi_fake_pause(2200);
    pthread_mutex_lock(&fake.mutex);
    assert(fake.dhcp_calls == 0); /* Do not interrupt an existing client. */
    fake.dhcp_missing = 1;
    pthread_mutex_unlock(&fake.mutex);
    uint64_t deadline = wash_monotonic_ms() + 4000;
    wash_wifi_snapshot_t s;
    do {
        wifi_fake_pause(20); wash_wifi_snapshot(wifi, &s);
    } while((!s.ip[0] || s.busy) && wash_monotonic_ms() < deadline);
    assert(s.connected && s.ip[0] && !strcmp(s.ssid, "Original WiFi"));
    assert(fake.dhcp_calls == 1 && !fake.journal && !fake.restores);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    puts("wifi: missing DHCP client is recovered without disturbing an active one PASS");
}

static void missing_gateway_recovery(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    wifi_fake_pause(1200); /* Observe the valid gateway before it disappears. */
    pthread_mutex_lock(&fake.mutex); fake.gateway_missing = 1; fake.gateway_other = 1; pthread_mutex_unlock(&fake.mutex);
    wifi_fake_pause(1200);
    pthread_mutex_lock(&fake.mutex); assert(fake.renew_calls == 0); fake.gateway_other = 0; pthread_mutex_unlock(&fake.mutex);
    uint64_t deadline = wash_monotonic_ms() + 8000; int calls;
    do {
        wifi_fake_pause(20);
        pthread_mutex_lock(&fake.mutex); calls = fake.renew_calls; pthread_mutex_unlock(&fake.mutex);
    } while(!calls && wash_monotonic_ms() < deadline);
    assert(calls == 1 && !fake.gateway_missing && fake.dhcp_calls == 0);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    puts("wifi: restores a lost gateway without restarting DHCP or changing other routes PASS");
}

static void unmanaged_gateway_recovery(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    fake.renew_requires_takeover = 1;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    wifi_fake_pause(1200);
    pthread_mutex_lock(&fake.mutex); fake.gateway_missing = 1; pthread_mutex_unlock(&fake.mutex);
    uint64_t deadline = wash_monotonic_ms() + 8000; int calls;
    do {
        wifi_fake_pause(20);
        pthread_mutex_lock(&fake.mutex); calls = fake.dhcp_calls; pthread_mutex_unlock(&fake.mutex);
    } while(!calls && wash_monotonic_ms() < deadline);
    assert(calls == 1 && fake.renew_calls == 1 && !fake.gateway_missing);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);

    wifi_fake_t unknown; backend = wifi_fake_init(&unknown, WIFI_FAKE_GOOD);
    unknown.gateway_missing = 1;
    assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    wifi_fake_pause(4500);
    pthread_mutex_lock(&unknown.mutex); assert(!unknown.renew_calls && !unknown.dhcp_calls); pthread_mutex_unlock(&unknown.mutex);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&unknown.mutex);
    puts("wifi: unmanaged client is replaced safely; unknown routes remain untouched PASS");
}

static void reopened_control_identity(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_WRONG_KEY);
    fake.recovery_address_blocked = 1;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "wrong-key-123", WASH_WIFI_PSK));
    assert(wait_idle(wifi).recovery_pending);
    pthread_mutex_lock(&fake.mutex);
    fake.recovery_address_blocked = 0; fake.status_failures = 1;
    snprintf(fake.base_network, sizeof(fake.base_network), "Other saved WiFi");
    pthread_mutex_unlock(&fake.mutex);
    uint64_t end = wash_monotonic_ms() + 4000;
    int opened = 0; wash_wifi_snapshot_t s;
    do {
        wifi_fake_pause(10); wash_wifi_snapshot(wifi, &s);
        pthread_mutex_lock(&fake.mutex); opened = fake.opens; pthread_mutex_unlock(&fake.mutex);
    } while((opened < 2 || s.busy) && wash_monotonic_ms() < end);
    assert(opened == 2 && !s.busy && s.phase == WASH_WIFI_RECOVERY_FAILED && s.recovery_pending);
    assert(!strcmp(s.ssid, "Other saved WiFi") && fake.journal && !fake.remove_calls);
    assert(fake.restores == 1 && fake.reconfigures == 1 && fake.dhcp_calls == 1);
    pthread_mutex_lock(&fake.mutex);
    snprintf(fake.base_network, sizeof(fake.base_network), "Original WiFi");
    pthread_mutex_unlock(&fake.mutex);
    s = wait_restored(wifi);
    assert(!s.recovery_pending && !strcmp(s.ssid, "Original WiFi") && !fake.journal);
    assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
    puts("wifi: control reconnection preserves the original network requirement and its backup PASS");
}

static void scan_preserves_recovery(void)
{
    for(int failure = 0; failure < 4; ++failure) {
        wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_OLD_UNAVAILABLE);
        wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
        assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
        wash_wifi_snapshot_t before = wait_idle(wifi);
        assert(before.recovery_pending && before.phase == WASH_WIFI_RECOVERY_FAILED);
        pthread_mutex_lock(&fake.mutex);
        fake.scan_failure = failure; fake.scan_blocked = failure == 0 || failure == 3;
        pthread_mutex_unlock(&fake.mutex);
        assert(!wash_wifi_scan(wifi));
        if(failure == 0) { wifi_fake_pause(20); wash_wifi_cancel(wifi); }
        wash_wifi_snapshot_t s = wait_idle(wifi);
        assert(s.recovery_pending && s.phase == WASH_WIFI_RECOVERY_FAILED);
        assert(s.error == before.error && s.recovery_error == before.recovery_error && fake.journal);
        assert(wash_wifi_stop(wifi) == -1 && fake.journal);
        pthread_mutex_destroy(&fake.mutex);
    }
    puts("wifi: cancelled, failed and timed-out scans preserve recovery and report incomplete shutdown PASS");
}

static int only_initial_open(void *ctx)
{
    wifi_fake_t *fake = ctx; (void)fake_open(ctx);
    return fake->opens == 1 ? 0 : -1;
}
static void unavailable_recovery_shutdown(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_OLD_UNAVAILABLE);
    backend.open = only_initial_open;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
    assert(wait_idle(wifi).recovery_pending);
    pthread_mutex_lock(&fake.mutex); fake.status_failures = 1; pthread_mutex_unlock(&fake.mutex);
    wash_wifi_snapshot_t s; uint64_t end = wash_monotonic_ms() + 2500;
    do { wifi_fake_pause(5); wash_wifi_snapshot(wifi, &s); }
    while((s.available || s.busy) && wash_monotonic_ms() < end);
    assert(!s.available && !s.busy);
    assert(!wash_wifi_scan(wifi)); s = wait_idle(wifi);
    /* A failed service reopen replaces the operation phase. Shutdown must
     * still inspect the outstanding recovery, independently of that phase. */
    assert(s.phase == WASH_WIFI_FAILED && s.error == WASH_WIFI_UNAVAILABLE && s.recovery_pending);
    assert(wash_wifi_stop(wifi) == -1 && fake.journal);
    pthread_mutex_destroy(&fake.mutex);
    puts("wifi: unavailable service cannot mask incomplete recovery at shutdown PASS");
}

static wash_wifi_t *cancel_saved_wifi;
static int cancel_after_verification(void *ctx, const char *marker, const char *ssid, const char *psk, wash_wifi_security_t security)
{
    int result = fake_verify(ctx, marker, ssid, psk, security);
    wash_wifi_cancel(cancel_saved_wifi); return result;
}
static int cancel_during_commit(void *ctx, int operation)
{
    if(operation == 3) wash_wifi_cancel(cancel_saved_wifi);
    return fake_journal(ctx, operation);
}
static void save_cancel_boundaries(void)
{
    for(int committed = 0; committed < 2; ++committed) {
        wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
        if(committed) backend.journal = cancel_during_commit;
        else backend.verify_saved = cancel_after_verification;
        assert(!wash_wifi_start(&cancel_saved_wifi, &backend)); (void)wait_idle(cancel_saved_wifi);
        assert(!wash_wifi_connect(cancel_saved_wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
        wash_wifi_snapshot_t s = wait_idle(cancel_saved_wifi);
        assert(s.phase == (committed ? WASH_WIFI_SAVED : WASH_WIFI_RESTORED));
        assert(s.error == (committed ? WASH_WIFI_OK : WASH_WIFI_CANCELLED));
        assert(!s.recovery_pending && !fake.journal && fake.restores == !committed);
        assert(!wash_wifi_stop(cancel_saved_wifi)); cancel_saved_wifi = NULL;
        pthread_mutex_destroy(&fake.mutex);
    }
    puts("wifi: cancellation before and during final save completion respects the commit boundary PASS");
}

static int wrong_restored_network(void *ctx, const char *cmd, char *out, size_t size)
{
    wifi_fake_t *f = ctx;
    int rc = fake_request(ctx, cmd, out, size);
    pthread_mutex_lock(&f->mutex);
    if(f->restores && !strcmp(cmd, "STATUS"))
        snprintf(out, size, "wpa_state=COMPLETED\nid=5\nssid=Different WiFi\n");
    pthread_mutex_unlock(&f->mutex); return rc;
}
static void recovery_identity(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_SAVE_FAIL);
    backend.request = wrong_restored_network;
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
    wash_wifi_snapshot_t s = wait_idle(wifi);
    assert(s.phase == WASH_WIFI_RECOVERY_FAILED && s.recovery_error == WASH_WIFI_TIMEOUT);
    assert(fake.journal && fake.dhcp_calls == 1 && !fake.remove_calls);
    assert(wash_wifi_stop(wifi) == -1); pthread_mutex_destroy(&fake.mutex);
}

static void polling_after_cancel(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_GOOD);
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); assert(wait_idle(wifi).connected);
    wash_wifi_cancel(wifi);
    pthread_mutex_lock(&fake.mutex); fake.id = 4; pthread_mutex_unlock(&fake.mutex);
    uint64_t deadline = wash_monotonic_ms() + 2000;
    wash_wifi_snapshot_t s;
    do { wash_wifi_snapshot(wifi, &s); if(!s.connected) break; wifi_fake_pause(10); } while(wash_monotonic_ms() < deadline);
    assert(!s.connected); assert(!wash_wifi_stop(wifi)); pthread_mutex_destroy(&fake.mutex);
}

/* Used by the supervisor integration test: recovery actually exceeds the old
 * 12-second kill limit, using fake Wi-Fi I/O and no network/device access. */
static uint64_t recovery_started;
static volatile sig_atomic_t stop_requested;
static void stop_signal(int signal_number) { (void)signal_number; stop_requested = 1; }
static int slow_recovery(void *ctx, const char *cmd, char *out, size_t size)
{
    wifi_fake_t *f = ctx;
    int rc = fake_request(ctx, cmd, out, size);
    pthread_mutex_lock(&f->mutex);
    if(f->restores && !strcmp(cmd, "STATUS")) {
        if(!recovery_started) recovery_started = wash_monotonic_ms();
        if(wash_monotonic_ms() - recovery_started < 14500)
            snprintf(out, size, "wpa_state=SCANNING\nid=5\nssid=Original WiFi\n");
    }
    pthread_mutex_unlock(&f->mutex); return rc;
}
static int supervised_recovery(void)
{
    wifi_fake_t fake; wash_wifi_backend_t backend = wifi_fake_init(&fake, WIFI_FAKE_SAVE_FAIL);
    backend.request = slow_recovery; backend.connect_timeout_ms = 20000;
    signal(SIGTERM, stop_signal);
    wash_wifi_t *wifi; assert(!wash_wifi_start(&wifi, &backend)); (void)wait_idle(wifi);
    assert(!wash_wifi_connect(wifi, "Workshop WiFi", "12345678", WASH_WIFI_PSK));
    wash_wifi_snapshot_t s;
    do { wash_wifi_snapshot(wifi, &s); wifi_fake_pause(5); } while(s.phase != WASH_WIFI_RESTORING);
    puts("READY"); fflush(stdout);
    while(!stop_requested) wifi_fake_pause(10);
    int rc = wash_wifi_stop(wifi);
    printf("WIFI_STOPPED result=%d backup=%d\n", rc, fake.journal);
    puts("APP_CLEANUP"); fflush(stdout);
    pthread_mutex_destroy(&fake.mutex); return rc ? 1 : 0;
}

static void write_fixture(const char *path, const char *text)
{ FILE *file = fopen(path, "w"); assert(file); assert(fputs(text, file) >= 0); assert(!fclose(file)); }
static void config_files(void)
{
    char dir[] = "/tmp/wash-wifi-config-XXXXXX"; assert(mkdtemp(dir));
    char config[256], backup[280]; snprintf(config, sizeof(config), "%s/wpa.conf", dir); snprintf(backup, sizeof(backup), "%s.wash-backup", config);
    const char *original = "ctrl_interface=/isolated/test\nnetwork={\n ssid=\"Original\"\n psk=\"original-only-in-fixture\"\n}\n";
    write_fixture(config, original); assert(!chmod(config, 0600));
    assert(wash_wifi_config_journal(config, 0) == 0);
    assert(!wash_wifi_config_journal(config, 1));
    struct stat st; assert(!stat(backup, &st) && (st.st_mode & 0777) == 0600);
    assert(wash_wifi_config_journal(config, 1)); /* Original backup cannot be replaced. */
    write_fixture(config, "update_config=1\nnetwork={\n ssid=54657374\n psk=\"aB!\\\"12345\"\n key_mgmt=WPA-PSK\n id_str=\"marker-1\"\n}\n");
    assert(!chmod(config, 0644));
    assert(!wash_wifi_config_verify(config, "marker-1", "Test", "aB!\\\"12345", WASH_WIFI_PSK));
    assert(!stat(config, &st) && (st.st_mode & 0777) == 0600);
    assert(wash_wifi_config_verify(config, "marker-1", "Wrong", "aB!\\\"12345", WASH_WIFI_PSK));
    write_fixture(config, "network={\n ssid=\"Test\"\n key_mgmt=NONE\n disabled=1\n id_str=\"marker-1\"\n}\n");
    assert(wash_wifi_config_verify(config, "marker-1", "Test", "", WASH_WIFI_OPEN));
    write_fixture(config, "network={\n ssid=\"Test\"\n key_mgmt=NONE\n id_str=\"marker-1\"\n");
    assert(wash_wifi_config_verify(config, "marker-1", "Test", "", WASH_WIFI_OPEN));
    assert(!wash_wifi_config_journal(config, 2));
    char readback[1024] = {0}; FILE *file = fopen(config, "r"); assert(file); assert(fread(readback, 1, sizeof(readback)-1, file) == strlen(original)); fclose(file);
    assert(!strcmp(original, readback));
    assert(!wash_wifi_config_journal(config, 3)); assert(wash_wifi_config_journal(config, 0) == 0);
    assert(!unlink(config)); assert(!symlink("missing-target", config));
    assert(wash_wifi_config_journal(config, 1)); /* Cannot replace files through symlinks. */
    assert(!unlink(config)); assert(!rmdir(dir));
}

int main(int argc, char **argv)
{
    if(argc == 2 && !strcmp(argv[1], "--shutdown-recovery")) return supervised_recovery();
    config_files(); credentials();
    status_failure_before_switch();
    late_address_recovery();
    dead_dhcp_retry(); dead_dhcp_automatic_recovery(); idle_missing_dhcp_recovery(); missing_gateway_recovery(); unmanaged_gateway_recovery(); reopened_control_identity(); scan_preserves_recovery();
    unavailable_recovery_shutdown(); save_cancel_boundaries();
    scenario(WIFI_FAKE_GOOD, WASH_WIFI_SAVED, WASH_WIFI_OK);
    scenario(WIFI_FAKE_WRONG_KEY, WASH_WIFI_RESTORED, WASH_WIFI_AUTH_ERROR);
    scenario(WIFI_FAKE_TIMEOUT, WASH_WIFI_RESTORED, WASH_WIFI_TIMEOUT);
    scenario(WIFI_FAKE_OLD_IP, WASH_WIFI_RESTORED, WASH_WIFI_ADDRESS_ERROR);
    scenario(WIFI_FAKE_SAVE_FAIL, WASH_WIFI_RESTORED, WASH_WIFI_SAVE_ERROR);
    scenario(WIFI_FAKE_VERIFY_FAIL, WASH_WIFI_RESTORED, WASH_WIFI_SAVE_ERROR);
    scenario(WIFI_FAKE_BACKUP_FAIL, WASH_WIFI_FAILED, WASH_WIFI_BACKUP_ERROR);
    scenario(WIFI_FAKE_RECOVERY_FAIL, WASH_WIFI_RECOVERY_FAILED, WASH_WIFI_SAVE_ERROR);
    scenario(WIFI_FAKE_OLD_UNAVAILABLE, WASH_WIFI_RECOVERY_FAILED, WASH_WIFI_SAVE_ERROR);
    scenario(WIFI_FAKE_DELAY, WASH_WIFI_RESTORED, WASH_WIFI_CANCELLED);
    interrupted_start_and_stop(); repeated_save(); shutdown_budget(); recovery_identity(); polling_after_cancel();
    puts("wifi: scan, credentials, fresh lease, save/reuse, duplicate-SSID rollback, cancellation, restart and bounded shutdown PASS");
    return 0;
}
