#define _POSIX_C_SOURCE 200809L
#include "security/wash_users.h"
#include "sqlite3.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static void pause_ms(unsigned milliseconds)
{ struct timespec d = {(time_t)(milliseconds / 1000U), (long)(milliseconds % 1000U) * 1000000L}; nanosleep(&d, NULL); }
static wash_users_snapshot_t wait_ready(wash_users_t *users)
{
    wash_users_snapshot_t s;
    for(int i=0; i<400; ++i) {
        wash_users_snapshot(users, &s);
        if(s.ready || s.storage_error) return s;
        pause_ms(5);
    }
    assert(!"user store startup timeout"); return s;
}
static wash_users_result_code_t perform(wash_users_t *users, wash_users_request_t request)
{
    uint64_t id = 0;
    assert(!wash_users_submit(users, &request, &id) && id);
    wash_users_result_t result;
    for(int i=0; i<2000; ++i) {
        if(!wash_users_take_result(users, &result)) {
            assert(result.request_id == id && result.action == request.action);
            return result.code;
        }
        pause_ms(5);
    }
    assert(!"user operation timeout"); return WASH_USERS_STORAGE_ERROR;
}
static wash_users_request_t request(wash_users_action_t action, const char *name,
                                    const char *password, const char *replacement)
{
    wash_users_request_t r = {0}; r.action = action;
    if(name) snprintf(r.name, sizeof(r.name), "%s", name);
    if(password) snprintf(r.password, sizeof(r.password), "%s", password);
    if(replacement) snprintf(r.replacement, sizeof(r.replacement), "%s", replacement);
    return r;
}
int main(void)
{
    char path[] = "/tmp/wash-users-test-XXXXXX";
    int fd = mkstemp(path); assert(fd >= 0); close(fd);
    wash_users_t *users = NULL;
    assert(!wash_users_start(&users, path));
    wash_users_snapshot_t s = wait_ready(users);
    assert(s.ready && !s.storage_error && s.count == 0);
    wash_users_t *other = NULL; assert(!wash_users_start(&other, path));
    assert(wait_ready(other).ready);
    assert(!wash_users_valid_name("") && !wash_users_valid_name("with space"));
    assert(wash_users_valid_name("operator-1"));
    wash_users_request_t add = request(WASH_USERS_ADD, "admin", "1234", NULL);
    add.permissions = WASH_USER_ADMIN_PERMISSION; add.logout_minutes = 10;
    assert(perform(users, add) == WASH_USERS_NOT_ALLOWED);
    add.bootstrap_authorized = 1; add.permissions = 1;
    assert(perform(users, add) == WASH_USERS_INVALID);
    add.permissions = WASH_USER_ADMIN_PERMISSION;
    assert(perform(users, add) == WASH_USERS_OK);
    wash_users_request_t competing = request(WASH_USERS_ADD, "otheradmin", "9999", NULL);
    competing.permissions = WASH_USER_ADMIN_PERMISSION; competing.bootstrap_authorized = 1;
    assert(perform(other, competing) == WASH_USERS_NOT_ALLOWED);
    assert(!wash_users_stop(other, 2000));
    add.bootstrap_authorized = 0;
    assert(perform(users, add) == WASH_USERS_NOT_ALLOWED);
    assert(perform(users, request(WASH_USERS_LOGIN, "admin", "1234", NULL)) == WASH_USERS_OK);
    wash_users_snapshot(users, &s);
    assert(!strcmp(s.signed_in, "admin") && s.administrator_count == 1);
    assert(perform(users, add) == WASH_USERS_EXISTS);
    sqlite3 *external = NULL; assert(!sqlite3_open(path, &external));
    assert(!sqlite3_exec(external, "UPDATE named_users SET permissions=1 WHERE name='admin'", NULL, NULL, NULL));
    wash_users_request_t revoked = request(WASH_USERS_ADD, "revoked", "1234", NULL); revoked.permissions = 1;
    assert(perform(users, revoked) == WASH_USERS_NOT_ALLOWED);
    assert(!sqlite3_exec(external, "UPDATE named_users SET permissions=32768 WHERE name='admin'", NULL, NULL, NULL));
    assert(!sqlite3_close(external));
    assert(perform(users, request(WASH_USERS_LOGIN, "admin", "1234", NULL)) == WASH_USERS_OK);
    add = request(WASH_USERS_ADD, "operator", "5678", NULL);
    add.permissions = 1; add.logout_minutes = 0;
    assert(perform(users, add) == WASH_USERS_OK);
    assert(perform(users, request(WASH_USERS_DELETE, "admin", NULL, NULL)) == WASH_USERS_LAST_ADMIN);
    assert(perform(users, request(WASH_USERS_LOGOUT, NULL, NULL, NULL)) == WASH_USERS_OK);
    assert(perform(users, request(WASH_USERS_LOGIN, "operator", "5678", NULL)) == WASH_USERS_OK);
    /* A failed database write must not sign out an otherwise valid account. */
    assert(!sqlite3_open(path, &external));
    assert(!sqlite3_exec(external, "CREATE TRIGGER block_user_password BEFORE UPDATE OF hash ON named_users WHEN NEW.name='operator' BEGIN SELECT RAISE(ABORT,'test'); END", NULL, NULL, NULL));
    assert(perform(users, request(WASH_USERS_CHANGE_PASSWORD, "operator", "5678", "9876")) != WASH_USERS_OK);
    wash_users_snapshot(users, &s); assert(!strcmp(s.signed_in, "operator"));
    assert(!sqlite3_exec(external, "DROP TRIGGER block_user_password", NULL, NULL, NULL));
    assert(!sqlite3_close(external));
    add = request(WASH_USERS_ADD, "unauthorized", "0000", NULL); add.permissions = 1;
    assert(perform(users, add) == WASH_USERS_NOT_ALLOWED);
    add.bootstrap_authorized = 1; add.permissions = WASH_USER_ADMIN_PERMISSION;
    assert(perform(users, add) == WASH_USERS_NOT_ALLOWED);
    assert(perform(users, request(WASH_USERS_DELETE, "admin", NULL, NULL)) == WASH_USERS_NOT_ALLOWED);
    assert(perform(users, request(WASH_USERS_CHANGE_PASSWORD, "operator", "0000", "9876")) == WASH_USERS_BAD_LOGIN);
    assert(perform(users, request(WASH_USERS_CHANGE_PASSWORD, "operator", "5678", "9876")) == WASH_USERS_RETRY);
    pause_ms(1100);
    assert(perform(users, request(WASH_USERS_CHANGE_PASSWORD, "operator", "5678", "9876")) == WASH_USERS_OK);
    wash_users_snapshot(users, &s); assert(!s.signed_in[0]);
    assert(perform(users, request(WASH_USERS_LOGIN, "operator", "5678", NULL)) == WASH_USERS_BAD_LOGIN);
    assert(perform(users, request(WASH_USERS_LOGIN, "operator", "9876", NULL)) == WASH_USERS_RETRY);
    pause_ms(1100);
    assert(perform(users, request(WASH_USERS_LOGIN, "operator", "9876", NULL)) == WASH_USERS_OK);
    wash_users_test_expire_after(users, 50); pause_ms(80);
    wash_users_snapshot(users, &s); assert(!s.signed_in[0] && !s.permissions);
    assert(perform(users, request(WASH_USERS_DELETE, "admin", NULL, NULL)) == WASH_USERS_NOT_ALLOWED);
    assert(!wash_users_stop(users, 2000));
    assert(!wash_users_start(&users, path)); s = wait_ready(users);
    assert(s.ready && s.count == 2 && !s.signed_in[0]);
    wash_users_request_t cancelled = request(WASH_USERS_LOGIN, "admin", "1234", NULL);
    uint64_t id = 0; assert(!wash_users_submit(users, &cancelled, &id)); wash_users_cancel_login(users);
    wash_users_result_t result; int received = 0;
    for(int i=0; i<2000 && !received; ++i) { if(!wash_users_take_result(users, &result)) received=1; else pause_ms(5); }
    assert(received && result.request_id == id && result.code == WASH_USERS_CANCELLED);
    wash_users_snapshot(users, &s); assert(!s.signed_in[0]);
    assert(perform(users, request(WASH_USERS_LOGIN, "admin", "1234", NULL)) == WASH_USERS_OK);
    assert(perform(users, request(WASH_USERS_DELETE, "operator", NULL, NULL)) == WASH_USERS_OK);
    wash_users_snapshot(users, &s); assert(s.count == 1 && s.administrator_count == 1);
    assert(!wash_users_stop(users, 2000));
    unlink(path);
    puts("named users: authentication, permissions, password change, last administrator and persistence PASS");
    return 0;
}
