/*
 * Standalone Modbus RTU read diagnostic — no LVGL dependency.
 *
 * Device build (static, musl ARMv7):
 *   make modbus-diag
 *
 * Host mock build:
 *   make modbus-diag-host
 */

#define _POSIX_C_SOURCE 200809L

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "protocol/modbus_client.h"
#include "protocol/modbus_config.h"
#include "protocol/modbus_points.h"

static void usage(const char *prog)
{
    fprintf(stderr,
            "Usage: %s [options]\n"
            "\n"
            "Board defaults come from src/protocol/modbus_config.h\n"
            "  (device=%s baud=%u station=%u addr-base=%u).\n"
            "CLI flags below are optional local overrides for bench testing.\n"
            "\n"
            "  --device PATH  --baud N  --station N  --addr-base 0|1\n"
            "  --rs485|--rs232  --rts none|up|down  --rts-delay-us N\n"
            "  --read-coil PDU  --read-reg PDU  --count N\n"
            "  --read-coil-main MAIN  --read-reg-main MAIN\n"
            "  --list-points  --probe-defaults\n",
            prog,
            MB_CFG_DEVICE,
            (unsigned)MB_CFG_BAUD_RATE,
            (unsigned)MB_CFG_STATION,
            (unsigned)MB_CFG_ADDR_BASE);
}

int main(int argc, char **argv)
{
    mb_client_config_t config;
    mb_client_storage_t storage;
    mb_client_t *client;
    const char *device = NULL;
    uint32_t baud = 0;
    int station = -1;
    int addr_base = -1;
    int read_coil = -1;
    int read_reg = -1;
    int read_coil_main = -1;
    int read_reg_main = -1;
    int count = 1;
    int list_points = 0;
    int probe_defaults = 0;
    int i;
    int rc;

    mb_client_config_defaults(&config);

    for(i = 1; i < argc; ++i) {
        if(strcmp(argv[i], "--device") == 0 && i + 1 < argc) {
            device = argv[++i];
        }
        else if(strcmp(argv[i], "--baud") == 0 && i + 1 < argc) {
            baud = (uint32_t)atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--station") == 0 && i + 1 < argc) {
            station = atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--addr-base") == 0 && i + 1 < argc) {
            addr_base = atoi(argv[++i]);
            if(addr_base != 0 && addr_base != 1) {
                fprintf(stderr, "--addr-base must be 0 or 1\n");
                return 2;
            }
        }
        else if(strcmp(argv[i], "--rs485") == 0) {
            config.serial_mode = MB_SERIAL_RS485;
        }
        else if(strcmp(argv[i], "--rs232") == 0) {
            config.serial_mode = MB_SERIAL_RS232;
            config.rts_mode = MB_RTS_NONE;
        }
        else if(strcmp(argv[i], "--rts") == 0 && i + 1 < argc) {
            const char *mode = argv[++i];
            if(strcmp(mode, "none") == 0) {
                config.rts_mode = MB_RTS_NONE;
            }
            else if(strcmp(mode, "up") == 0) {
                config.rts_mode = MB_RTS_UP;
            }
            else if(strcmp(mode, "down") == 0) {
                config.rts_mode = MB_RTS_DOWN;
            }
            else {
                fprintf(stderr, "--rts must be none|up|down\n");
                return 2;
            }
        }
        else if(strcmp(argv[i], "--rts-delay-us") == 0 && i + 1 < argc) {
            config.rts_delay_us = (uint32_t)atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--read-coil") == 0 && i + 1 < argc) {
            read_coil = atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--read-reg") == 0 && i + 1 < argc) {
            read_reg = atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--read-coil-main") == 0 && i + 1 < argc) {
            read_coil_main = atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--read-reg-main") == 0 && i + 1 < argc) {
            read_reg_main = atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--count") == 0 && i + 1 < argc) {
            count = atoi(argv[++i]);
        }
        else if(strcmp(argv[i], "--list-points") == 0) {
            list_points = 1;
        }
        else if(strcmp(argv[i], "--probe-defaults") == 0) {
            probe_defaults = 1;
        }
        else if(strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "-h") == 0) {
            usage(argv[0]);
            return 0;
        }
        else {
            usage(argv[0]);
            return 2;
        }
    }

    if(device != NULL) {
        config.device = device;
    }
    if(baud != 0U) {
        config.baud_rate = baud;
    }
    if(station > 0) {
        config.station = (uint8_t)station;
    }
    if(addr_base >= 0) {
        config.addr_base = (uint8_t)addr_base;
    }

    if(list_points) {
        printf("point_count=%d addr_base=%u\n",
               MB_POINT_COUNT,
               (unsigned)config.addr_base);
        for(i = 0; i < MB_POINT_COUNT; ++i) {
            const mb_point_desc_t *p = &mb_points[i];
            int pdu = mb_main_to_pdu(p->main_addr, config.addr_base);
            printf("%s area=%d main=%u pdu=%d access=%d poll=%d write_en=%d pages=%s\n",
                   p->name,
                   (int)p->area,
                   (unsigned)p->main_addr,
                   pdu,
                   (int)p->access,
                   (int)p->poll_group,
                   p->write_enabled,
                   p->pages);
        }
        return 0;
    }

    if(read_coil_main >= 0) {
        read_coil = mb_main_to_pdu((uint16_t)read_coil_main, config.addr_base);
    }
    if(read_reg_main >= 0) {
        read_reg = mb_main_to_pdu((uint16_t)read_reg_main, config.addr_base);
    }

    client = mb_client_create(&storage, &config);
    if(client == NULL) {
        fprintf(stderr, "client create failed\n");
        return 1;
    }

    printf("device=%s baud=%u station=%u addr_base=%u mode=%s rts=%s points=%d\n",
           config.device,
           (unsigned)config.baud_rate,
           (unsigned)config.station,
           (unsigned)config.addr_base,
           config.serial_mode == MB_SERIAL_RS485 ? "rs485" : "rs232",
           config.rts_mode == MB_RTS_UP ? "up" :
           (config.rts_mode == MB_RTS_DOWN ? "down" : "none"),
           MB_POINT_COUNT);

    rc = mb_client_connect(client);
    if(rc != MB_OK) {
        fprintf(stderr,
                "connect failed: %s (errno=%d)\n",
                mb_err_str((mb_err_t)rc),
                mb_client_last_errno(client));
        mb_client_destroy(client);
        return 1;
    }
    printf("connect: ok link=%s\n", mb_link_state_str(mb_client_link_state(client)));

    if(probe_defaults) {
        for(i = 0; i < MB_POINT_COUNT; ++i) {
            if(mb_points[i].area == MB_AREA_COIL && mb_points[i].access == MB_ACCESS_READ) {
                read_coil = mb_main_to_pdu(mb_points[i].main_addr, config.addr_base);
                break;
            }
        }
        for(i = 0; i < MB_POINT_COUNT; ++i) {
            if(mb_points[i].area == MB_AREA_HOLDING &&
               (mb_points[i].access == MB_ACCESS_READ ||
                mb_points[i].poll_group == MB_POLL_ALARM)) {
                read_reg = mb_main_to_pdu(mb_points[i].main_addr, config.addr_base);
                break;
            }
        }
        if(read_coil < 0) {
            read_coil = 0;
        }
        if(read_reg < 0) {
            read_reg = 0;
        }
        count = 1;
    }

    if(read_coil >= 0) {
        uint8_t *bits = (uint8_t *)calloc((size_t)count, 1);
        if(bits == NULL) {
            mb_client_destroy(client);
            return 1;
        }
        rc = mb_client_read_bits(client, read_coil, count, bits);
        if(rc != MB_OK) {
            fprintf(stderr,
                    "read coils pdu=%d count=%d failed: %s\n",
                    read_coil,
                    count,
                    mb_err_str((mb_err_t)rc));
        }
        else {
            printf("coils pdu=%d count=%d:", read_coil, count);
            for(i = 0; i < count; ++i) {
                printf(" %u", (unsigned)bits[i]);
            }
            printf("\n");
        }
        free(bits);
    }

    if(read_reg >= 0) {
        uint16_t *regs = (uint16_t *)calloc((size_t)count, sizeof(uint16_t));
        if(regs == NULL) {
            mb_client_destroy(client);
            return 1;
        }
        rc = mb_client_read_registers(client, read_reg, count, regs);
        if(rc != MB_OK) {
            fprintf(stderr,
                    "read regs pdu=%d count=%d failed: %s\n",
                    read_reg,
                    count,
                    mb_err_str((mb_err_t)rc));
        }
        else {
            printf("regs pdu=%d count=%d:", read_reg, count);
            for(i = 0; i < count; ++i) {
                printf(" %u", (unsigned)regs[i]);
            }
            printf("\n");
        }
        free(regs);
    }

    if(read_coil < 0 && read_reg < 0 && !probe_defaults) {
        printf("connected; no read requested (use --read-coil/--read-reg/--probe-defaults)\n");
    }

    mb_client_disconnect(client);
    mb_client_destroy(client);
    return rc == MB_OK ? 0 : 1;
}
