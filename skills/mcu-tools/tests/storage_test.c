#define _DARWIN_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#include "storage/wash_storage.h"
#include "sqlite3.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <time.h>
#include <string.h>
static void pause_ms(int ms) { struct timespec t={ms/1000,(ms%1000)*1000000L}; nanosleep(&t,NULL); }
static wash_storage_snapshot_t initial;
static wash_save_state_t result(wash_storage_t *s,uint64_t id) {
 for(int i=0;i<300;i++){wash_save_state_t r=wash_storage_settings_result(s,id,NULL);if(r!=WASH_SAVE_PENDING)return r;pause_ms(10);} assert(0);return 0;
}
static void saved(wash_storage_t*s,uint64_t version) {
 for(int i=0;i<400;i++){wash_alarm_save_status_t r;wash_storage_alarm_status(s,&r);if(r.saved==version)return;pause_ms(10);}assert(0);
}
static void file_write(const char*p,const char*v){FILE*f=fopen(p,"w");assert(f);fputs(v,f);fclose(f);}
int main(int argc, char **argv) {
 if(argc >= 3) {
   wash_storage_t *s = NULL;
   int rc = wash_storage_start(&s,argv[2],argc>3?argv[3]:"",argc>4?argv[4]:"",64,&initial);
   if(rc) { fprintf(stderr,"init error %d\n",rc); return 1; }
   printf("loaded %zu %zu\n",initial.settings_count,initial.alarm_count); fflush(stdout);
   if(!strcmp(argv[1],"--write")) {
     uint64_t id; wash_setting_t changes[]={{100,9},{101,9}};
     assert(!wash_storage_submit_settings(s,changes,2,&id));
     rc=result(s,id)==WASH_SAVE_OK?0:2;
     wash_storage_ack_settings(s,id);
   }
   int stopped=wash_storage_stop(s,2000); return rc?rc:stopped?3:0;
 }

 char dir[]="/tmp/wash-storage-XXXXXX",db[256],legacy[256],alarms[256];assert(mkdtemp(dir));
 snprintf(db,sizeof(db),"%s/wash.db",dir);snprintf(legacy,sizeof(legacy),"%s/settings.csv",dir);snprintf(alarms,sizeof(alarms),"%s/alarms.csv",dir);
 wash_storage_t*s=NULL;uint64_t id,id2,v;wash_setting_t changes[]={{100,2},{101,1}};
 assert(!wash_storage_start(&s,db,legacy,alarms,64,&initial));assert(!initial.settings_count);
 wash_storage_test_block(s,1);assert(!wash_storage_submit_settings(s,changes,2,&id));assert(id);
 assert(wash_storage_test_wait_blocked(s,500));assert(wash_storage_settings_result(s,id,NULL)==WASH_SAVE_PENDING);
 assert(wash_storage_submit_settings(s,changes,2,&id2)==SQLITE_BUSY&&!id2);
 wash_storage_test_block(s,0);assert(result(s,id)==WASH_SAVE_OK);wash_storage_ack_settings(s,id);
 wash_storage_test_fail(s,SQLITE_FULL);changes[0].value=9;
 assert(!wash_storage_submit_settings(s,changes,2,&id));assert(result(s,id)==WASH_SAVE_FAILED);wash_storage_ack_settings(s,id);wash_storage_test_fail(s,0);
 assert(!wash_storage_stop(s,2000));assert(!wash_storage_start(&s,db,"","",64,&initial));assert(initial.settings_count==2&&initial.settings[0].value==2);
 wash_alarm_t a[]={{1,0,1,100,0}};
 wash_storage_test_block(s,1);assert(!wash_storage_submit_alarms(s,a,1,&v));assert(wash_storage_test_wait_blocked(s,1000));
 a[0].active=0;a[0].restored_at=101;assert(!wash_storage_submit_alarms(s,a,1,&v));wash_storage_test_block(s,0);saved(s,v);
 wash_storage_test_fail(s,SQLITE_BUSY);a[0].restored_at=102;assert(!wash_storage_submit_alarms(s,a,1,&v));pause_ms(400);
 wash_alarm_save_status_t status;wash_storage_alarm_status(s,&status);assert(status.error==SQLITE_BUSY&&status.saved!=v);uint64_t retry=status.retry_at_ms;
 a[0].restored_at=103;assert(!wash_storage_submit_alarms(s,a,1,&v));wash_storage_alarm_status(s,&status);assert(status.retry_at_ms==retry);wash_storage_test_fail(s,0);saved(s,v);
 /* A continuous stream must still commit within the maximum debounce window. */
 uint64_t before=status.saved;for(int i=0;i<15;i++){a[0].restored_at++;assert(!wash_storage_submit_alarms(s,a,1,&v));pause_ms(90);}wash_storage_alarm_status(s,&status);assert(status.saved>before);saved(s,v);
 assert(!wash_storage_stop(s,2000));assert(!wash_storage_start(&s,db,"","",64,&initial));assert(initial.alarm_count==1&&initial.alarms[0].restored_at==118);assert(!wash_storage_stop(s,2000));
 /* Restored and retriggered occurrences of one alarm coexist by stable ID. */
 assert(!wash_storage_start(&s,db,"","",64,&initial));
 wash_alarm_t pair[]={{2,0,1,200,0},{1,0,0,100,118}};
 assert(!wash_storage_submit_alarms(s,pair,2,&v));saved(s,v);
 assert(!wash_storage_stop(s,2000));
 assert(!wash_storage_start(&s,db,"","",64,&initial));assert(initial.alarm_count==2&&initial.alarms[0].id==2);
 /* A real SQLite page quota produces SQLITE_FULL partway through a transaction. */
 wash_alarm_t many[1000];for(size_t i=0;i<1000;i++)many[i]=(wash_alarm_t){1002-i,(uint16_t)(i%64),0,100,101};
 wash_storage_test_limit_pages(s,1);assert(!wash_storage_submit_alarms(s,many,1000,&v));pause_ms(400);
 wash_storage_alarm_status(s,&status);assert(status.error==SQLITE_FULL&&!status.fatal&&status.saved!=v);
 wash_storage_test_limit_pages(s,0);saved(s,v);
 assert(wash_storage_submit_alarms(s,many,1001,&v)==SQLITE_MISUSE);
 assert(!wash_storage_submit_alarms(s,pair,2,&v));saved(s,v);
 /* Timeout returns while SQLite is busy; ownership stays with the worker. */
 sqlite3 *locked=NULL;assert(!sqlite3_open(db,&locked));assert(!sqlite3_exec(locked,"BEGIN IMMEDIATE",NULL,NULL,NULL));
 assert(!wash_storage_submit_settings(s,changes,2,&id));pause_ms(10);
 assert(wash_storage_stop(s,5)==SQLITE_BUSY);sqlite3_exec(locked,"ROLLBACK",NULL,NULL,NULL);sqlite3_close(locked);pause_ms(150);
 /* Existing initialized databases never read changed legacy inputs. */
 file_write(legacy,"broken\n");assert(!wash_storage_start(&s,db,legacy,alarms,64,&initial));assert(!wash_storage_stop(s,2000));
 unlink(db);assert(wash_storage_start(&s,db,legacy,alarms,64,&initial)==SQLITE_CORRUPT&&!s);
 file_write(legacy,"TLS2,811C9DC5\n");file_write(alarms,"THA2,00000000\n");assert(wash_storage_start(&s,db,legacy,alarms,64,&initial)==SQLITE_CORRUPT&&!s);
 file_write(alarms,"THA2,811C9DC5\n");assert(!wash_storage_start(&s,db,legacy,alarms,64,&initial));assert(!wash_storage_stop(s,2000));
 sqlite3*d=NULL;assert(!sqlite3_open(db,&d));assert(!sqlite3_exec(d,"PRAGMA user_version=99",NULL,NULL,NULL));sqlite3_close(d);
 assert(wash_storage_start(&s,db,"","",64,&initial)==SQLITE_SCHEMA&&!s);
 file_write(db,"not a database");assert(wash_storage_start(&s,db,"","",64,&initial)!=0&&!s);
 assert(!wash_storage_start(&s,":memory:","","",64,&initial));
 wash_storage_test_fail(s,SQLITE_BUSY);assert(!wash_storage_submit_alarms(s,a,1,&v));
 uint64_t previous_retry=0;unsigned waits[]={1,2,4,8,8};
 for(size_t step=0;step<5;step++) {
   for(int i=0;i<1000;i++){wash_storage_alarm_status(s,&status);if(status.retry_at_ms!=previous_retry)break;pause_ms(10);}
   struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);uint64_t now=(uint64_t)t.tv_sec*1000+t.tv_nsec/1000000;
   assert(status.error==SQLITE_BUSY&&status.retry_at_ms>now&&status.retry_at_ms-now<=waits[step]*1000);
   assert(status.retry_at_ms-now>waits[step]*1000-250);previous_retry=status.retry_at_ms;
 }
 wash_storage_test_fail(s,SQLITE_CORRUPT);
 /* Stop forces an immediate final attempt; fatal error stops retrying. */
 assert(wash_storage_stop(s,2000)!=0);
 assert(!wash_storage_start(&s,":memory:","","",64,&initial));wash_storage_test_fail(s,SQLITE_CORRUPT);
 assert(!wash_storage_submit_alarms(s,a,1,&v));pause_ms(400);wash_storage_alarm_status(s,&status);assert(status.fatal&&status.saved!=v);
 uint64_t fatal_retry=status.retry_at_ms;assert(!wash_storage_submit_alarms(s,a,1,&v));pause_ms(300);wash_storage_alarm_status(s,&status);assert(status.retry_at_ms==fatal_retry&&status.saved!=v);
 assert(wash_storage_submit_settings(s,changes,2,&id)==SQLITE_CORRUPT&&!id);assert(wash_storage_stop(s,2000)!=0);
 unlink(db);unlink(legacy);unlink(alarms);rmdir(dir);puts("storage tests passed");return 0;
}
