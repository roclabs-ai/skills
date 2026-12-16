#define _POSIX_C_SOURCE 200809L
#include "platform/wash_cond.h"
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <time.h>

static pthread_mutex_t clock_lock = PTHREAD_MUTEX_INITIALIZER;
static long wall_offset;
static unsigned wall_reads, monotonic_reads;

/* wash_cond.c alone is compiled with WASH_COND_TEST_CLOCK. The real native wait
 * runs normally; its deadline reader sees wall-clock jumps if it asks for one.
 * No process changes the machine's actual clock. */
int wash_cond_test_clock_gettime(clockid_t clock, struct timespec *now)
{
    int rc = clock_gettime(clock, now);
    pthread_mutex_lock(&clock_lock);
    if(clock == CLOCK_REALTIME) { ++wall_reads; now->tv_sec += wall_offset; }
    else if(clock == CLOCK_MONOTONIC) ++monotonic_reads;
    pthread_mutex_unlock(&clock_lock);
    return rc;
}

typedef struct {
    pthread_mutex_t lock;
    pthread_cond_t condition;
    int done;
    unsigned wakes;
} fixture_t;

static void *broadcast_storm(void *argument)
{
    fixture_t *fixture = argument;
    const struct timespec pause = {0, 1000000L};
    for(;;) {
        pthread_mutex_lock(&fixture->lock);
        if(fixture->done) { pthread_mutex_unlock(&fixture->lock); break; }
        ++fixture->wakes;
        pthread_mutex_lock(&clock_lock);
        wall_offset = fixture->wakes % 2 ? 86400L : -86400L;
        pthread_mutex_unlock(&clock_lock);
        pthread_cond_broadcast(&fixture->condition);
        pthread_mutex_unlock(&fixture->lock);
        nanosleep(&pause, NULL);
    }
    return NULL;
}

int main(void)
{
    fixture_t fixture = {0};
    pthread_t thread;
    assert(!pthread_mutex_init(&fixture.lock, NULL));
    assert(!wash_cond_init(&fixture.condition));
    assert(!pthread_create(&thread, NULL, broadcast_storm, &fixture));
    uint64_t started = wash_monotonic_ms(), deadline = started + 120;
    unsigned observed = 0;
    pthread_mutex_lock(&fixture.lock);
    while(!fixture.done) {
        int rc = wash_cond_wait_until(&fixture.condition, &fixture.lock, deadline);
        if(rc == ETIMEDOUT) break;
        assert(!rc);
        ++observed;
    }
    uint64_t elapsed = wash_monotonic_ms() - started;
    fixture.done = 1;
    pthread_mutex_unlock(&fixture.lock);
    assert(!pthread_join(thread, NULL));
    assert(observed > 5 && fixture.wakes > 5);
    assert(elapsed >= 100 && elapsed < 500);
    assert(wall_reads == 0 && monotonic_reads > 5);

    pthread_mutex_lock(&fixture.lock);
    started = wash_monotonic_ms();
    assert(wash_cond_wait_until(&fixture.condition, &fixture.lock, started) == ETIMEDOUT);
    assert(wash_monotonic_ms() - started < 50);
    pthread_mutex_unlock(&fixture.lock);
    assert(!pthread_cond_destroy(&fixture.condition));
    assert(!pthread_mutex_destroy(&fixture.lock));
    puts("monotonic native wait ignores wall-clock jumps and spurious wakeups preserve deadline");
    return 0;
}
