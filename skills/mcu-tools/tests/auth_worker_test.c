#define _POSIX_C_SOURCE 200809L
#include "security/wash_auth_worker.h"
#include "security/wash_auth_session.h"
#include "security/wash_crypto.h"
#include "security/wash_credentials.h"

#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

static const char *passwords[] = {"00123456", "23456789", "34567890", "45678901"};

static uint64_t monotonic_ms(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint64_t)now.tv_sec * 1000U + (uint64_t)now.tv_nsec / 1000000U;
}

static void sleep_ms(unsigned milliseconds)
{
    struct timespec delay = {(time_t)(milliseconds / 1000U),
                             (long)(milliseconds % 1000U) * 1000000L};
    while(nanosleep(&delay, &delay) != 0 && errno == EINTR) {}
}

static wash_auth_credentials_t credentials(void)
{
    wash_auth_credentials_t out = {0};
    out.revision = 11;
    out.iterations = WASH_AUTH_MIN_ITERATIONS;
    for(unsigned i = 0; i < sizeof(out.salt); ++i) out.salt[i] = (uint8_t)(i + 1U);
    for(unsigned i = 0; i < WASH_AUTH_LEVEL_COUNT; ++i)
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)passwords[i], strlen(passwords[i]),
            out.salt, sizeof(out.salt), out.iterations, out.hashes[i]));
    return out;
}

static wash_auth_result_t result(wash_auth_worker_t *worker)
{
    wash_auth_result_t out;
    assert(wash_auth_worker_test_wait_ready(worker, 5000));
    assert(!wash_auth_worker_take_result(worker, &out));
    return out;
}

static void pure_credentials_test(void)
{
    static const uint8_t expected[32] = {
        0x12,0x0f,0xb6,0xcf,0xfc,0xf8,0xb3,0x2c,0x43,0xe7,0x22,0x52,0x56,0xc4,0xf8,0x37,
        0xa8,0x65,0x48,0xc9,0x2c,0xcc,0x35,0x48,0x08,0x05,0x98,0x7c,0xb7,0x0b,0xe1,0x7b};
    uint8_t hash[32];
    assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)"password", 8,
                                 (const uint8_t *)"salt", 4, 1, hash));
    assert(!memcmp(hash, expected, sizeof(hash)));
    wash_auth_credentials_t c = credentials();
    int level = -1;
    for(unsigned i = 0; i < WASH_AUTH_LEVEL_COUNT; ++i) {
        assert(!wash_auth_check_password(&c, passwords[i], &level));
        assert(level == (int)i + 1);
    }
    assert(!wash_auth_check_password(&c, "123456", &level) && level == 0);
    assert(!wash_auth_check_password(&c, "wrong", &level) && level == 0);
    char long_password[WASH_AUTH_MAX_PASSWORD_LENGTH + 2U];
    memset(long_password, '1', sizeof(long_password)); long_password[sizeof(long_password) - 1U] = 0;
    assert(wash_auth_check_password(&c, long_password, &level) == EINVAL && level == 0);
    assert(wash_auth_check_password(&c, NULL, &level) == EINVAL);
    c.lock_override = 1;
    c.lock_password.iterations = WASH_AUTH_MIN_ITERATIONS;
    memset(c.lock_password.salt, 23, sizeof(c.lock_password.salt));
    assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)"00765432", 8,
        c.lock_password.salt, sizeof(c.lock_password.salt), c.lock_password.iterations, c.lock_password.hash));
    assert(!wash_auth_check_password(&c, passwords[0], &level) && level == 0);
    assert(!wash_auth_check_password(&c, "00765432", &level) && level == 1);
    for(unsigned i = 1; i < WASH_AUTH_LEVEL_COUNT; ++i)
        assert(!wash_auth_check_password(&c, passwords[i], &level) && level == (int)i + 1);
    wash_auth_credentials_t before, after;
    assert(!wash_credentials_load("", &before));
    assert(before.revision == 0); /* Parsing never publishes a live revision. */
    before.revision = 1;
    after = before;
    after.lock_password = c.lock_password;
    after.lock_override = 1;
    ++after.revision; /* This fixture owns its publication; production uses app. */
    assert(after.revision != before.revision && after.lock_override && !before.lock_override);
    assert(!wash_auth_check_password(&after, "00765432", &level) && level == 1);
    assert(!wash_auth_check_password(&before, "1234", &level) && level == 1);
    wash_auth_credentials_t retained = after;
    assert(wash_credentials_load("/does-not-exist/auth-test", &after) != 0);
    assert(!memcmp(&after, &retained, sizeof(after)));
    ui_crypto_secure_zero(&retained, sizeof(retained));
    ui_crypto_secure_zero(&c, sizeof(c));
    ui_crypto_secure_zero(&before, sizeof(before));
    ui_crypto_secure_zero(&after, sizeof(after));
}

static void worker_test(void)
{
    wash_auth_worker_t *worker = NULL;
    wash_auth_credentials_t c = credentials();
    wash_auth_result_t out;
    uint64_t id, rejected_id = 42;
    assert(!wash_auth_worker_start(&worker));
    assert(wash_auth_worker_take_result(worker, &out) == EAGAIN);
    wash_auth_worker_test_block(worker, 1);
    char input[16]; strcpy(input, passwords[2]);
    uint64_t start = monotonic_ms();
    assert(!wash_auth_worker_submit(worker, &c, input, &id));
    assert(monotonic_ms() - start < 250);
    assert(wash_auth_worker_test_wait_blocked(worker, 500));
    assert(wash_auth_worker_take_result(worker, &out) == EAGAIN);
    assert(wash_auth_worker_submit(worker, &c, input, &rejected_id) == EBUSY && rejected_id == 0);
    memset(input, 0, sizeof(input)); memset(&c, 0, sizeof(c));
    wash_auth_worker_test_block(worker, 0);
    assert(wash_auth_worker_test_wait_ready(worker, 5000));
    c = credentials();
    assert(wash_auth_worker_submit(worker, &c, "wrong", &rejected_id) == EBUSY);
    assert(!wash_auth_worker_take_result(worker, &out));
    assert(out.request_id == id && out.credentials_revision == 11 && out.matched_level == 3 && !out.error);
    assert(wash_auth_worker_take_result(worker, &out) == EAGAIN);
    wash_auth_worker_test_fail(worker, EIO);
    assert(!wash_auth_worker_submit(worker, &c, passwords[0], &id));
    out = result(worker); assert(out.error == EIO && out.matched_level == 0);
    wash_auth_worker_test_fail(worker, 0);
    assert(!wash_auth_worker_submit(worker, &c, "wrong", &id));
    out = result(worker); assert(!out.error && !out.matched_level);
    assert(!wash_auth_worker_stop(worker, 2000));
    assert(wash_auth_worker_test_live_workers() == 0);
    wash_auth_worker_test_fail_start(EAGAIN);
    worker = NULL;
    assert(wash_auth_worker_start(&worker) == EAGAIN && !worker);
    wash_auth_worker_test_fail_start(0);
    assert(!wash_auth_worker_start(&worker));
    wash_auth_worker_test_delay(worker, 300);
    assert(!wash_auth_worker_submit(worker, &c, passwords[0], &id));
    assert(wash_auth_worker_test_wait_blocked(worker, 500));
    start = monotonic_ms();
    assert(wash_auth_worker_stop(worker, 10) == ETIMEDOUT);
    assert(monotonic_ms() - start < 250);
    worker = NULL;
    uint64_t deadline = monotonic_ms() + 5000;
    while(wash_auth_worker_test_live_workers() && monotonic_ms() < deadline) sleep_ms(10);
    assert(wash_auth_worker_test_live_workers() == 0);
}

static wash_auth_session_event_t session_result(wash_auth_session_t *s, uint32_t now,
                                               uint64_t prompt, uint64_t view)
{
    assert(wash_auth_worker_test_wait_ready(s->worker, 5000));
    return wash_auth_session_poll(s, now, prompt, view);
}

static void session_test(void)
{
    wash_auth_worker_t *worker = NULL;
    wash_auth_credentials_t c = credentials();
    wash_auth_session_t s;
    wash_auth_session_event_t event;
    assert(!wash_auth_worker_start(&worker));
    wash_auth_session_init(&s, worker);
    assert(!wash_auth_session_set_credentials(&s, &c));
    wash_auth_worker_test_block(worker, 1);
    assert(!wash_auth_session_submit(&s, passwords[1], 2, 1, 1, 100));
    assert(wash_auth_worker_test_wait_blocked(worker, 500));
    assert(wash_auth_session_busy(&s));
    wash_auth_session_cancel(&s);
    assert(wash_auth_session_submit(&s, passwords[1], 2, 2, 1, 100) == EBUSY);
    wash_auth_worker_test_block(worker, 0);
    event = session_result(&s, 100, 2, 1);
    assert(event.kind == WASH_AUTH_EVENT_STALE && !wash_auth_session_level(&s, 100));
    assert(!wash_auth_session_submit(&s, "wrong", 2, 2, 1, 100));
    wash_auth_session_cancel(&s);
    event = session_result(&s, 100, 3, 1);
    assert(event.kind == WASH_AUTH_EVENT_STALE && event.retry_ms == 1000);
    assert(wash_auth_session_remaining_retry(&s, 100) == 1000);
    assert(wash_auth_session_submit(&s, passwords[1], 2, 3, 1, 100) == EAGAIN);
    assert(!wash_auth_session_submit(&s, passwords[0], 2, 3, 1, 1100));
    event = session_result(&s, 1100, 3, 1);
    assert(event.kind == WASH_AUTH_EVENT_DENIED && event.retry_ms == 2000);
    assert(!wash_auth_session_submit(&s, passwords[1], 2, 3, 1, 3100));
    event = session_result(&s, 6000, 3, 1);
    assert(event.kind == WASH_AUTH_EVENT_GRANTED && event.level == 2);
    assert(!wash_auth_session_remaining_retry(&s, 6000));
    assert(wash_auth_session_level(&s, 6000 + WASH_AUTH_SESSION_MS - 1U) == 2);
    assert(wash_auth_session_level(&s, 6000 + WASH_AUTH_SESSION_MS) == 0);
    uint32_t now = 700000;
    assert(!wash_auth_session_submit(&s, passwords[3], 4, 4, 1, now));
    wash_auth_session_invalidate(&s);
    event = session_result(&s, now, 4, 1);
    assert(event.kind == WASH_AUTH_EVENT_STALE && !wash_auth_session_level(&s, now));
    assert(!wash_auth_session_submit(&s, passwords[3], 4, 4, 1, now));
    assert(!wash_auth_session_set_level(&s, 1, now));
    event = session_result(&s, now, 4, 1);
    assert(event.kind == WASH_AUTH_EVENT_STALE && wash_auth_session_level(&s, now) == 1);
    wash_auth_session_invalidate(&s);
    assert(!wash_auth_session_submit(&s, passwords[3], 4, 5, 1, now));
    event = session_result(&s, now, 5, 2);
    assert(event.kind == WASH_AUTH_EVENT_STALE && !wash_auth_session_level(&s, now));
    assert(!wash_auth_session_submit(&s, "wrong", 1, 6, 2, now));
    ++c.revision;
    assert(!wash_auth_session_set_credentials(&s, &c));
    event = session_result(&s, now, 6, 2);
    assert(event.kind == WASH_AUTH_EVENT_STALE && !wash_auth_session_remaining_retry(&s, now));
    assert(!wash_auth_session_submit(&s, passwords[0], 1, 6, 2, now));
    wash_auth_session_password_save_begin(&s);
    event = session_result(&s, now, 6, 2);
    assert(event.kind == WASH_AUTH_EVENT_STALE && !wash_auth_session_level(&s, now));
    assert(wash_auth_session_password_save_pending(&s));
    assert(wash_auth_session_submit(&s, passwords[0], 1, 6, 2, now) == EBUSY);
    wash_auth_session_password_save_end(&s);
    wash_auth_worker_test_fail(worker, EIO);
    assert(!wash_auth_session_submit(&s, passwords[0], 1, 6, 2, now));
    event = session_result(&s, now, 6, 2);
    assert(event.kind == WASH_AUTH_EVENT_SERVICE_ERROR && event.error == EIO);
    assert(!wash_auth_session_remaining_retry(&s, now));
    wash_auth_worker_test_fail(worker, 0);
    now = UINT32_MAX - 200;
    assert(!wash_auth_session_submit(&s, "wrong", 1, 7, 2, now));
    event = session_result(&s, now, 7, 2);
    assert(event.kind == WASH_AUTH_EVENT_DENIED && event.retry_ms == 1000);
    assert(wash_auth_session_remaining_retry(&s, now + 100U) == 900);
    assert(wash_auth_session_remaining_retry(&s, now + 1000U) == 0);
    assert(!wash_auth_session_set_level(&s, 3, now));
    assert(wash_auth_session_level(&s, now + WASH_AUTH_SESSION_MS - 1U) == 3);
    assert(!wash_auth_session_level(&s, now + WASH_AUTH_SESSION_MS));
    wash_auth_session_invalidate(&s);
    assert(!wash_auth_worker_stop(worker, 2000));
    wash_auth_session_init(&s, NULL);
    assert(wash_auth_session_submit(&s, passwords[0], 1, 1, 1, 0) == ENODEV);
}

int main(void)
{
    pure_credentials_test();
    worker_test();
    session_test();
    assert(wash_auth_worker_test_live_workers() == 0);
    puts("auth worker/session tests passed");
    return 0;
}
