/*
 * rhap-mdd-patch: the Rhapsody MDD Patcher's disk patches from a Linux command line,
 * built from the same patch logic (rhapsody-patcher-common, in common/) as the
 * Mac OS 9 app.
 *
 *   rhap-mdd-patch DISK status
 *   rhap-mdd-patch DISK apply PATCH...      PATCH: clock, bootx, nvram, mode1080,
 *   rhap-mdd-patch DISK undo PATCH...              rage "ATI Driver Update" (apply),
 *                                                  booterimg (installer disc only)
 *
 * e.g. rhap-mdd-patch copy-of-installer.toast apply bootx booterimg clock nvram
 *   rhap-mdd-patch DISK md5 /path/on/the/UFS/volume
 *
 * DISK is a disk image or a block device (/dev/sdX). It is opened read-only except
 * for apply and undo. Backups of originals ("BootX header backup", "ATYRage_ndrv
 * backup") are kept in the current directory, as the Mac app keeps them next to itself,
 * and so is "BootX header previous", the v2 or v3 header saved before it is updated
 * (Undo of the current header writes it back when no original is available).
 */
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "core.h"
#include "md5.h"

static int gFd;
static int fd_read(Disk *d, u32 lba, u32 count, u8 *buf)
{
    (void)d;
    return pread(gFd, buf, (size_t)count * 512, (off_t)lba * 512) == (ssize_t)count * 512 ? 0 : 1;
}
static int fd_write(Disk *d, u32 lba, u32 count, const u8 *buf)
{
    (void)d;
    if (lba < 64) return 1;                       /* never touch the partition map */
    return pwrite(gFd, buf, (size_t)count * 512, (off_t)lba * 512) == (ssize_t)count * 512 ? 0 : 1;
}

static const char kBootxBackup[] = "BootX header backup";     /* Apple's original header */
static const char kBootxPrevious[] = "BootX header previous"; /* the v2 or v3 header, saved before updating it */
static const char kRageBackup[]  = "ATYRage_ndrv backup";

static long slurp(const char *path, u8 *buf, long max)
{
    FILE *f = fopen(path, "rb");
    long n;
    if (!f) return -1;
    n = (long)fread(buf, 1, (size_t)max, f);
    if (fgetc(f) != EOF) n = -1;                  /* longer than expected */
    fclose(f);
    return n;
}

static int spit(const char *path, const u8 *buf, long n)
{
    FILE *f = fopen(path, "wb");
    int ok = f && fwrite(buf, 1, (size_t)n, f) == (size_t)n;
    if (f && fclose(f) != 0) ok = 0;
    return ok;
}

/*
 * The installer disc's booter image (/System/Installation/CDIS/HFS_Booter.img): the
 * installer copies it, as it is, into the new disk's booter partition. It is opened as
 * an HFS volume through this Disk adapter, so the same bootx_* code patches the BootX
 * inside it (read and written through the image file's UFS block map).
 */
static const char kBooterImg[] = "/System/Installation/CDIS/HFS_Booter.img";
typedef struct { Rhap *outer; RFile f; } ImgCtx;
static u8 gBounce[512 * 32];
static int img_read(Disk *d, u32 lba, u32 count, u8 *buf)
{
    ImgCtx *c = (ImgCtx *)d->ctx;
    if (count > 32 || rfile_read(c->outer, &c->f, lba * 512, count * 512, gBounce)) return 1;
    memcpy(buf, gBounce, (size_t)count * 512);
    return 0;
}
static int img_write(Disk *d, u32 lba, u32 count, const u8 *buf)
{
    ImgCtx *c = (ImgCtx *)d->ctx;
    if (count > 32) return 1;
    memcpy(gBounce, buf, (size_t)count * 512);
    return rfile_write(c->outer, &c->f, lba * 512, count * 512, gBounce) ? 1 : 0;
}
static Rhap *open_booter_img(Rhap *outer)
{
    static Rhap inner;
    static ImgCtx ctx;
    static Disk d;
    static int done, ok;
    if (done) return ok ? &inner : NULL;
    done = 1;
    ctx.outer = outer;
    if (rhap_lookup(outer, kBooterImg, &ctx.f, NULL) || ctx.f.size % 512) {
        fprintf(stderr, "booterimg: no %s here (not an installer disc)\n", kBooterImg); return NULL;
    }
    d.read = img_read; d.write = img_write; d.ctx = &ctx;
    /* The image is the start of an 8 MB (16384-block) booter partition. */
    if (rhap_open_hfs(&inner, &d, 16384)) { fprintf(stderr, "booterimg: %s\n", inner.msg); return NULL; }
    printf("%s: %lu bytes, inode %lu; BootX inside it: HFS file %lu\n", kBooterImg, (unsigned long)ctx.f.size,
           (unsigned long)ctx.f.ino, (unsigned long)inner.bootx.ino);
    ok = 1;
    return &inner;
}

static const u8 *bootx_previous(void)
{
    static u8 b[BOOTX_HEADER_SIZE];
    return slurp(kBootxPrevious, b, sizeof(b)) == (long)sizeof(b) && bootx_earlier_version(b) != BOOTX_V_UNKNOWN ? b : NULL;
}

static const char *bootx_earlier_name(int v)
{
    return v == BOOTX_V_V3 ? "v3" : v == BOOTX_V_V2 ? "v2" : "?";
}

static const char *bootx_vname(Rhap *rb)
{
    switch (bootx_version(rb)) {
        case BOOTX_V_ORIGINAL: return "Apple's original";
        case BOOTX_V_CURRENT:  return "v4 (current)";
        case BOOTX_V_V3:       return "v3 (earlier, adds srv=1 to boot-args; can be updated)";
        case BOOTX_V_V2:       return "v2 (earlier; can be updated)";
        case BOOTX_V_V1:       return "v1 (first)";
        default:               return "not recognised";
    }
}

static const u8 *bootx_backup(void)
{
    static u8 b[BOOTX_HEADER_SIZE];
    return slurp(kBootxBackup, b, sizeof(b)) == (long)sizeof(b) && bootx_is_original(b) ? b : NULL;
}

static int usage(void)
{
    fprintf(stderr, "usage: rhap-mdd-patch DISK status\n"
                    "       rhap-mdd-patch DISK apply|undo PATCH...\n"
                    "         PATCH: clock, bootx, nvram, mode1080, rage (apply: rage \"ATI Driver Update\"),\n"
                    "                booterimg (installer disc: the booter image it copies to the new disk)\n"
                    "       rhap-mdd-patch DISK md5 /path/on/the/Rhapsody/volume\n");
    return 2;
}

int main(int argc, char **argv)
{
    static Rhap r;
    static u8 buf[RAGE_FILE_SIZE > ATI_FILE_SIZE ? RAGE_FILE_SIZE : ATI_FILE_SIZE];
    Disk d;
    const char *cmd, *what;
    int write, err = E_OK, i, k, undo, fails;

    if (argc < 3) return usage();
    cmd = argv[2]; what = argc > 3 ? argv[3] : "";
    write = !strcmp(cmd, "apply") || !strcmp(cmd, "undo");
    if (!write && strcmp(cmd, "status") && strcmp(cmd, "md5")) return usage();
    gFd = open(argv[1], write ? O_RDWR : O_RDONLY);
    if (gFd < 0) { fprintf(stderr, "%s: %s\n", argv[1], strerror(errno)); return 2; }
    d.read = fd_read; d.write = fd_write; d.ctx = NULL;

    err = rhap_locate(&r, &d);
    if (err) { fprintf(stderr, "not a usable Rhapsody disk: %s\n", r.msg); return 1; }
    for (i = 0; i < RHAP_NINFO; i++) if (r.info[i][0]) printf("%s\n", r.info[i]);
    printf("(%lu sectors read to locate everything)\n", (unsigned long)disk_sectors_read);

    if (!strcmp(cmd, "status")) {
        printf("clock fix:       %s\n", state_name(clock_state(&r)));
        printf("boot loader:     %s\n", state_name(bootx_state(&r, bootx_backup())));
        printf("  header:        %s\n", bootx_vname(&r));
        printf("Rage 128 driver: %s\n", state_name(rage_state(&r)));
        printf("kernel 1080p:    %s\n", state_name(mode1080_state(&r)));
        printf("kernel NVRAM:    %s\n", state_name(nvram_state(&r)));
        if (!rhap_lookup(&r, kBooterImg, &(RFile){0}, NULL)) {
            Rhap *ri = open_booter_img(&r);
            printf("booter image:    %s\n", ri ? state_name(bootx_state(ri, bootx_backup())) : "unreadable");
            if (ri) printf("  header:        %s\n", bootx_vname(ri));
        }
        return 0;
    }
    if (!strcmp(cmd, "md5")) {
        RFile f;
        static u8 chunk[65536];
        Md5 m; u8 dig[16]; u32 off = 0, n;
        if (rhap_lookup(&r, what, &f, NULL)) { fprintf(stderr, "%s: not found or unreadable\n", what); return 1; }
        md5_init(&m);
        for (off = 0; off < f.size; off += n) {
            n = f.size - off < sizeof(chunk) ? f.size - off : (u32)sizeof(chunk);
            if (rfile_read(&r, &f, off, n, chunk)) { fprintf(stderr, "%s: read error\n", what); return 1; }
            md5_update(&m, chunk, n);
        }
        md5_final(&m, dig);
        for (i = 0; i < 16; i++) printf("%02x", dig[i]);
        printf("  %s (%lu bytes, inode %lu)\n", what, (unsigned long)f.size, (unsigned long)f.ino);
        return 0;
    }

    undo = !strcmp(cmd, "undo");
    /* Check every named patch first: nothing is written unless all are recognised. */
    for (k = 3; k < argc; k++) {
        int st;
        what = argv[k];
        if (!strcmp(what, "clock")) st = clock_state(&r);
        else if (!strcmp(what, "mode1080")) st = mode1080_state(&r);
        else if (!strcmp(what, "nvram")) st = nvram_state(&r);
        else if (!strcmp(what, "bootx")) st = bootx_state(&r, bootx_backup());
        else if (!strcmp(what, "booterimg")) { Rhap *ri = open_booter_img(&r); st = ri ? bootx_state(ri, bootx_backup()) : ST_UNKNOWN; }
        else if (!strcmp(what, "rage")) { st = rage_state(&r); if (!undo) k++; }
        else return usage();
        if (st != ST_ORIGINAL && st != ST_PATCHED && st != ST_OLDPATCH) {
            fprintf(stderr, "%s: %s; nothing written\n", what, state_name(st));
            return 1;
        }
    }
    if (argc < 4) return usage();
    for (k = 3, fails = 0; k < argc; k++) {
        what = argv[k];
        if (!strcmp(what, "clock")) err = clock_apply(&r, undo);
        else if (!strcmp(what, "mode1080")) err = mode1080_apply(&r, undo);
        else if (!strcmp(what, "nvram")) err = nvram_apply(&r, undo);
        else if (!strcmp(what, "bootx") || !strcmp(what, "booterimg")) {
            Rhap *rb = !strcmp(what, "bootx") ? &r : open_booter_img(&r);
            if (!undo && bootx_state(rb, NULL) == ST_ORIGINAL && !bootx_backup()) {
                static u8 h[BOOTX_HEADER_SIZE];
                if (bootx_read_header(rb, h) || !bootx_is_original(h) || !spit(kBootxBackup, h, sizeof(h)) || !bootx_backup()) {
                    fprintf(stderr, "could not save \"%s\"; nothing written for %s\n", kBootxBackup, what); fails++; continue;
                }
                printf("saved Apple's original header to \"%s\"\n", kBootxBackup);
            }
            if (!undo && (bootx_version(rb) == BOOTX_V_V2 || bootx_version(rb) == BOOTX_V_V3) &&
                (!bootx_previous() || bootx_earlier_version(bootx_previous()) != bootx_version(rb))) {
                static u8 h[BOOTX_HEADER_SIZE];          /* keep the header being replaced for a way back */
                int ev = bootx_version(rb);
                if (bootx_read_header(rb, h) || bootx_earlier_version(h) != ev || !spit(kBootxPrevious, h, sizeof(h)) ||
                    !bootx_previous()) {
                    fprintf(stderr, "could not save \"%s\"; nothing written for %s\n", kBootxPrevious, what); fails++; continue;
                }
                printf("saved the previous patched header (%s) to \"%s\"\n", bootx_earlier_name(ev), kBootxPrevious);
            }
            if (undo && bootx_version(rb) == BOOTX_V_CURRENT &&
                bootx_undo_source(bootx_backup(), bootx_previous()) == BOOTX_UNDO_PREVIOUS)
                printf("%s: no original header available; putting back the previous patched header (%s) from \"%s\"\n",
                       what, bootx_earlier_name(bootx_earlier_version(bootx_previous())), kBootxPrevious);
            err = bootx_apply(rb, undo, bootx_backup(), bootx_previous());
        } else {                                                   /* rage */
            if (undo) {
                err = slurp(kRageBackup, buf, RAGE_FILE_SIZE) == (long)RAGE_FILE_SIZE ? rage_restore(&r, buf) : E_NOBACKUP;
            } else {
                const char *ati = ++k < argc ? argv[k] : "";
                if (slurp(ati, buf, ATI_FILE_SIZE) != (long)ATI_FILE_SIZE) {
                    fprintf(stderr, "rage: give the path of an \"ATI Driver Update\" of %lu bytes after it\n", (unsigned long)ATI_FILE_SIZE);
                    fails++; continue;
                }
                memmove(buf, buf + ATI_DRIVER_OFFSET, RAGE_DRIVER_SIZE);
                err = rage_prepare(buf);
                if (!err && rage_state(&r) == ST_ORIGINAL) {
                    static u8 orig[RAGE_FILE_SIZE];
                    if (rage_read_file(&r, orig) || !rage_is_original(orig)) err = E_UNEXPECTED;
                    else if (!spit(kRageBackup, orig, RAGE_FILE_SIZE)) {
                        fprintf(stderr, "could not save \"%s\"; nothing written for rage\n", kRageBackup); fails++; continue;
                    } else printf("saved the original file to \"%s\"\n", kRageBackup);
                }
                if (!err) err = rage_install(&r, buf);
            }
        }
        printf("%s %s: %s\n", cmd, what, error_name(err));
        if (err == E_NOBACKUP) printf("(needs \"%s\" in the current directory%s)\n", !strcmp(what, "rage") ? kRageBackup : kBootxBackup,
                                      !strcmp(what, "rage") ? "" : ", or for Undo of v4 \"BootX header previous\"");
        if (err) fails++;
    }
    return fails ? 1 : 0;
}
