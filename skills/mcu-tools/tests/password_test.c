#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "storage/wash_storage.h"
#include "security/wash_credentials.h"
#include "security/wash_crypto.h"
#include "sqlite3.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/stat.h>
static wash_storage_snapshot_t initial;
static wash_auth_credentials_t credentials;
static int password_level(const char *password)
{
    int level = 0;
    assert(!wash_auth_check_password(&credentials, password, &level));
    return level;
}
static int publish_password(const wash_password_record_t *record)
{
    if(!wash_password_valid(record)) return -1;
    credentials.lock_password = *record;
    credentials.lock_override = 1;
    ++credentials.revision;
    return 0;
}
static void pause_ms(unsigned ms) { struct timespec t={0,(long)ms*1000000}; nanosleep(&t,NULL); }
static wash_save_state_t wait_password(wash_storage_t *s,uint64_t id,wash_password_record_t *r,int *err)
{
    for(int i=0;i<500;i++) {
        wash_save_state_t state=wash_storage_password_result(s,id,r,err);
        if(state!=WASH_SAVE_PENDING) return state;
        pause_ms(10);
    }
    assert(!"password worker timeout"); return WASH_SAVE_UNKNOWN;
}
static void configure(const char *path)
{
    uint8_t salt[16]={0},hash[32];
    const char *p[]={"01234567","23456789","34567890","45678901"};
    FILE *f=fopen(path,"w"); assert(f); assert(!chmod(path,0600));
    fprintf(f,"THP1,20000,"); for(unsigned i=0;i<16;i++)fprintf(f,"%02x",salt[i]); fputc('\n',f);
    for(unsigned n=0;n<4;n++) {
        assert(!ui_pbkdf2_hmac_sha256((const uint8_t *)p[n],8,salt,16,20000,hash));
        fprintf(f,"%u,",n+1); for(unsigned i=0;i<32;i++)fprintf(f,"%02x",hash[i]); fputc('\n',f);
    }
    assert(!fclose(f)); assert(!wash_credentials_load(path, &credentials)); credentials.revision = 1;
}
int main(int argc,char **argv)
{
    char dir[]="/tmp/wash-password-XXXXXX", db[256], config[256]; assert(mkdtemp(dir));
    snprintf(db,sizeof(db),"%s/wash.db",dir); snprintf(config,sizeof(config),"%s/auth",dir); configure(config);
    wash_password_authority_t authority = {0};
    authority.iterations=credentials.iterations;
    memcpy(authority.salt,credentials.salt,sizeof(authority.salt));
    memcpy(authority.hashes,&credentials.hashes[1],sizeof(authority.hashes));
    wash_storage_t *s=NULL; wash_password_record_t r={0}; uint64_t id=0,other=0; int error=0;
    const char *path=argc>=3?argv[2]:db;
    int rc=wash_storage_start(&s,path,"","",64,&initial);
    if(argc>=3) {
        if(rc) {unlink(config);rmdir(dir);return 1;}
        if(!strcmp(argv[1],"--write")) {
            assert(!wash_storage_submit_password(s,"00123456",&authority,&id));
            rc=wait_password(s,id,&r,&error)==WASH_SAVE_OK?0:2;
            wash_storage_ack_password(s,id);
        } else if(!strcmp(argv[1],"--verify")) {
            assert(initial.has_lock_password); assert(!publish_password(&initial.lock_password));
            assert(password_level("00123456")==1); assert(!password_level("01234567"));
            assert(password_level("23456789")==2);
        }
        int stop=wash_storage_stop(s,2000);unlink(config);rmdir(dir);return rc?rc:stop?3:0;
    }
    assert(!rc&&!initial.has_lock_password); assert(password_level("01234567")==1);
    const char *bad[]={"","123456789","12a","-1"," 1","１"};
    for(unsigned i=0;i<sizeof(bad)/sizeof(bad[0]);i++) {
        id=123;assert(wash_storage_submit_password(s,bad[i],&authority,&id)==SQLITE_MISUSE&&!id);
    }
    wash_storage_test_block(s,1); assert(!wash_storage_submit_password(s,"00123456",&authority,&id));
    assert(wash_storage_test_wait_blocked(s,500)); assert(wash_storage_password_result(s,id,&r,&error)==WASH_SAVE_PENDING);
    assert(wash_storage_settings_result(s,id,NULL)==WASH_SAVE_UNKNOWN);
    wash_storage_ack_settings(s,id); /* wrong result API cannot release this slot */
    assert(wash_storage_submit_password(s,"5",&authority,&other)==SQLITE_BUSY&&!other);
    wash_setting_t setting={100,7};assert(wash_storage_submit_settings(s,&setting,1,&other)==SQLITE_BUSY&&!other);
    assert(password_level("01234567")==1 && !password_level("00123456"));
    wash_storage_test_block(s,0);assert(wait_password(s,id,&r,&error)==WASH_SAVE_OK);
    assert(password_level("01234567")==1); /* commit does not mutate the caller-owned credential snapshot */
    assert(!publish_password(&r));assert(password_level("00123456")==1);
    assert(!password_level("01234567")&&!password_level("123456"));
    assert(password_level("23456789")==2&&password_level("34567890")==3&&password_level("45678901")==4);
    wash_storage_ack_password(s,id);
    assert(!wash_storage_submit_settings(s,&setting,1,&other));
    assert(wash_storage_submit_password(s,"5",&authority,&id)==SQLITE_BUSY&&!id);
    for(int i=0;i<500&&wash_storage_settings_result(s,other,NULL)==WASH_SAVE_PENDING;i++)pause_ms(10);
    assert(wash_storage_settings_result(s,other,NULL)==WASH_SAVE_OK);wash_storage_ack_settings(s,other);
    const char *higher[]={"23456789","34567890","45678901"};
    for(unsigned i=0;i<3;i++) {
        assert(!wash_storage_submit_password(s,higher[i],&authority,&id));
        assert(wait_password(s,id,&r,&error)==WASH_SAVE_FAILED&&error==WASH_PASSWORD_CONFLICT);wash_storage_ack_password(s,id);
    }
    wash_storage_test_random_fail(s,1);assert(!wash_storage_submit_password(s,"8",&authority,&id));
    assert(wait_password(s,id,&r,&error)==WASH_SAVE_FAILED&&error==WASH_PASSWORD_RANDOM_FAILED);wash_storage_ack_password(s,id);wash_storage_test_random_fail(s,0);
    int errors[]={SQLITE_FULL,SQLITE_READONLY,SQLITE_IOERR};
    for(unsigned i=0;i<3;i++) {
        wash_storage_test_fail(s,errors[i]);assert(!wash_storage_submit_password(s,"8",&authority,&id));
        assert(wait_password(s,id,&r,&error)==WASH_SAVE_FAILED&&error==errors[i]);
        assert(password_level("00123456")==1);wash_storage_ack_password(s,id);
    }
    wash_storage_test_fail(s,0);
    sqlite3 *locked=NULL;assert(!sqlite3_open(db,&locked));assert(!sqlite3_exec(locked,"BEGIN IMMEDIATE",NULL,NULL,NULL));
    assert(!wash_storage_submit_password(s,"8",&authority,&id));assert(wait_password(s,id,&r,&error)==WASH_SAVE_FAILED&&error==SQLITE_BUSY);
    wash_storage_ack_password(s,id);assert(!sqlite3_exec(locked,"ROLLBACK",NULL,NULL,NULL));sqlite3_close(locked);
    pause_ms(150);assert(!wash_storage_stop(s,2000)); /* no automatic retry */
    assert(!wash_storage_start(&s,db,"","",64,&initial));assert(initial.has_lock_password);
    assert(wash_password_matches("00123456",&initial.lock_password)&&!wash_password_matches("8",&initial.lock_password));
    wash_password_record_t old=initial.lock_password;
    assert(!wash_storage_submit_password(s,"00123456",&authority,&id));assert(wait_password(s,id,&r,&error)==WASH_SAVE_OK);
    assert(memcmp(old.salt,r.salt,16));wash_storage_ack_password(s,id);
    assert(!wash_storage_stop(s,2000));unlink(db);unlink(config);rmdir(dir);
    puts("password validation and storage tests passed");return 0;
}
