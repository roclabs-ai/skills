#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static char config_path[512], backup_path[540], committed_path[540];
enum { NO_FAULT, BEFORE_COMMIT_SYNC, AFTER_BACKUP_REMOVAL, BACKUP_UNLINK, MARKER_UNLINK };
static int fault;
static int fault_fsync(int fd)
{
    struct stat st; assert(!fstat(fd, &st));
    if(S_ISDIR(st.st_mode) &&
       ((fault == BEFORE_COMMIT_SYNC && !access(backup_path, F_OK)) ||
        (fault == AFTER_BACKUP_REMOVAL && access(backup_path, F_OK) && !access(committed_path, F_OK)))) {
        errno = EIO; return -1;
    }
    return fsync(fd);
}
static int fault_unlink(const char *path)
{
    if((fault == BACKUP_UNLINK && !strcmp(path, backup_path)) ||
       (fault == MARKER_UNLINK && !strcmp(path, committed_path))) {
        errno = EIO; return -1;
    }
    return unlink(path);
}
#define fsync fault_fsync
#define unlink fault_unlink
#include "network/wash_wifi_config.c"
#undef fsync
#undef unlink

static void write_fixture(const char *text)
{
    FILE *file = fopen(config_path, "w"); assert(file);
    assert(fputs(text, file) >= 0 && !fclose(file)); assert(!chmod(config_path, 0600));
}
static void expect_config(const char *expected)
{
    FILE *file = fopen(config_path, "r"); assert(file); char text[256] = {0};
    size_t n = fread(text, 1, sizeof(text) - 1, file); assert(!fclose(file));
    assert(n == strlen(expected) && !strcmp(text, expected));
}
int main(void)
{
    char directory[] = "/tmp/wash-wifi-journal-XXXXXX"; assert(mkdtemp(directory));
    snprintf(config_path, sizeof(config_path), "%s/wpa.conf", directory);
    snprintf(backup_path, sizeof(backup_path), "%s.wash-backup", config_path);
    snprintf(committed_path, sizeof(committed_path), "%s.wash-committed", config_path);
    const char *original = "network={\nssid=\"Original WiFi\"\n}\n";
    const char *saved = "network={\nssid=\"New WiFi\"\n}\n";
    for(int failure = BEFORE_COMMIT_SYNC; failure <= MARKER_UNLINK; ++failure) {
        fault = NO_FAULT; write_fixture(original);
        assert(!wash_wifi_config_journal(config_path, 1)); write_fixture(saved);
        fault = failure;
        int rc = wash_wifi_config_journal(config_path, 3);
        if(failure == BEFORE_COMMIT_SYNC) {
            assert(rc == -1 && !access(backup_path, F_OK));
            /* Completion never deleted the only original copy. A rollback
             * invalidates the unconfirmed marker before restoring it. */
            fault = NO_FAULT;
            assert(!wash_wifi_config_journal(config_path, 2)); expect_config(original);
            assert(wash_wifi_config_journal(config_path, 0) == 1);
            assert(!wash_wifi_config_journal(config_path, 3));
        } else {
            assert(rc == 0 && !access(committed_path, F_OK));
            struct stat st; assert(!stat(committed_path, &st) && (st.st_mode & 0777) == 0600 && !st.st_size);
            /* The startup query uses only persisted files, with no in-memory
             * completion state. It must not restore a committed old backup. */
            assert(wash_wifi_config_journal(config_path, 0) == 0); expect_config(saved);
            assert(wash_wifi_config_journal(config_path, 1) == -1); /* Cleanup still fails. */
            fault = NO_FAULT;
            assert(!wash_wifi_config_journal(config_path, 1));
            assert(wash_wifi_config_journal(config_path, 0) == 1 && access(committed_path, F_OK));
            write_fixture("network={\nssid=\"Unverified WiFi\"\n}\n");
            assert(!wash_wifi_config_journal(config_path, 2)); expect_config(saved);
            assert(!wash_wifi_config_journal(config_path, 3));
        }
        assert(wash_wifi_config_journal(config_path, 0) == 0);
        assert(access(backup_path, F_OK) && access(committed_path, F_OK));
    }
    assert(!unlink(config_path)); assert(!rmdir(directory));
    puts("wifi journal: failures before/after durable completion preserve rollback, restart and the next backup PASS");
    return 0;
}
