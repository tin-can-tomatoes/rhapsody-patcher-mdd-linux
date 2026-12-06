/*
 * rhap-mdd-patch: the Rhapsody MDD Patcher's disk patches from a Linux command line,
 * built from the same patch logic (rhapsody-patcher-common, in common/) as the
 * Mac OS 9 app. "rhap-mdd-patch --help" describes the commands; in short:
 *
 *   rhap-mdd-patch DISK status
 *   rhap-mdd-patch DISK apply all (--ati FILE | --no-rage)
 *   rhap-mdd-patch DISK undo all
 *   rhap-mdd-patch DISK apply|undo PATCH...    PATCH: bootx clock nvram mode1080 rage
 *                                                     booterimg (installer disc only)
 *   rhap-mdd-patch DISK diag-md5 /path/on/the/UFS/volume     (diagnostic)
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

#define TOOL_VERSION "0.10"          /* keep in step with meson.build */

/* Exit statuses (documented in --help). */
enum { EX_DONE = 0, EX_FAIL = 1, EX_CMDLINE = 2, EX_PARTLY = 3 };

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
static int has_booter_img(Rhap *outer)
{
    RFile f;
    return !rhap_lookup(outer, kBooterImg, &f, NULL);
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
        fprintf(stderr, "booterimg: no %s here (not an installer disc; booterimg exists only on the installer CD image)\n",
                kBooterImg);
        return NULL;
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

static int rage_backup_ok(u8 *buf)
{
    return slurp(kRageBackup, buf, RAGE_FILE_SIZE) == (long)RAGE_FILE_SIZE && rage_is_original(buf);
}

/* ---------------------------------------------------------------- the patches */
enum { P_BOOTX, P_CLOCK, P_NVRAM, P_MODE1080, P_RAGE, P_BOOTERIMG, NPATCH };
static const char *const kPatch[NPATCH] = { "bootx", "clock", "nvram", "mode1080", "rage", "booterimg" };

static int patch_index(const char *s)
{
    int p;
    for (p = 0; p < NPATCH; p++) if (!strcmp(s, kPatch[p])) return p;
    return -1;
}

static int patch_state(Rhap *r, int p)
{
    Rhap *ri;
    switch (p) {
        case P_BOOTX:     return bootx_state(r, bootx_backup());
        case P_CLOCK:     return clock_state(r);
        case P_NVRAM:     return nvram_state(r);
        case P_MODE1080:  return mode1080_state(r);
        case P_RAGE:      return rage_state(r);
        default:          ri = open_booter_img(r); return ri ? bootx_state(ri, bootx_backup()) : ST_UNKNOWN;
    }
}

static int recognised(int st)
{
    return st == ST_ORIGINAL || st == ST_PATCHED || st == ST_OLDPATCH;
}

/* Whether undo of patch p can be done now; if not, why (for undo all). */
static const char *undo_blocker(Rhap *r, int p)
{
    static u8 rb[RAGE_FILE_SIZE];
    if (p == P_BOOTX || p == P_BOOTERIMG) {
        Rhap *x = p == P_BOOTX ? r : open_booter_img(r);
        int ok = x && (bootx_version(x) == BOOTX_V_CURRENT
                       ? bootx_undo_source(bootx_backup(), bootx_previous()) != BOOTX_UNDO_NONE
                       : bootx_undo_source(bootx_backup(), NULL) == BOOTX_UNDO_ORIGINAL);
        return ok ? NULL : "no valid \"BootX header backup\" (Apple's original header) or, for v4, "
                           "\"BootX header previous\" in the current directory";
    }
    if (p == P_RAGE) return rage_backup_ok(rb) ? NULL : "no valid \"ATYRage_ndrv backup\" in the current directory";
    return NULL;                                  /* kernel patches: the original words are built in */
}

/* Loads "ATI Driver Update" and takes the prepared driver from it. 0 = ok. */
static int load_ati(const char *path, u8 *driver)
{
    static u8 buf[ATI_FILE_SIZE];
    long n = slurp(path, buf, ATI_FILE_SIZE);
    if (n != (long)ATI_FILE_SIZE) {
        FILE *f = fopen(path, "rb");
        if (!f) fprintf(stderr, "--ati %s: %s\n", path, strerror(errno));
        else {
            fclose(f);
            fprintf(stderr, "--ati %s: not the %lu-byte data fork of \"ATI Driver Update\" 2.4.4 (a different file or "
                    "version)\n", path, (unsigned long)ATI_FILE_SIZE);
        }
        return 1;
    }
    memcpy(driver, buf + ATI_DRIVER_OFFSET, RAGE_DRIVER_SIZE);
    if (rage_prepare(driver)) {
        fprintf(stderr, "--ati %s: the Rage 128 driver inside it is not the expected one; nothing written\n", path);
        return 1;
    }
    return 0;
}

/* Applies or undoes one patch; prints "<cmd> <patch>: <result>". Returns the E_* code. */
static int do_patch(Rhap *r, int p, int undo, const u8 *driver)
{
    const char *cmd = undo ? "undo" : "apply", *what = kPatch[p];
    int err;
    if (p == P_CLOCK) err = clock_apply(r, undo);
    else if (p == P_MODE1080) err = mode1080_apply(r, undo);
    else if (p == P_NVRAM) err = nvram_apply(r, undo);
    else if (p == P_BOOTX || p == P_BOOTERIMG) {
        Rhap *rb = p == P_BOOTX ? r : open_booter_img(r);
        if (!rb) return E_UNEXPECTED;
        if (!undo && bootx_state(rb, NULL) == ST_ORIGINAL && !bootx_backup()) {
            static u8 h[BOOTX_HEADER_SIZE];
            if (bootx_read_header(rb, h) || !bootx_is_original(h) || !spit(kBootxBackup, h, sizeof(h)) || !bootx_backup()) {
                fprintf(stderr, "could not save \"%s\"; nothing written for %s\n", kBootxBackup, what); return E_IO;
            }
            printf("saved Apple's original header to \"%s\"\n", kBootxBackup);
        }
        if (!undo && (bootx_version(rb) == BOOTX_V_V2 || bootx_version(rb) == BOOTX_V_V3) &&
            (!bootx_previous() || bootx_earlier_version(bootx_previous()) != bootx_version(rb))) {
            static u8 h[BOOTX_HEADER_SIZE];          /* keep the header being replaced for a way back */
            int ev = bootx_version(rb);
            if (bootx_read_header(rb, h) || bootx_earlier_version(h) != ev || !spit(kBootxPrevious, h, sizeof(h)) ||
                !bootx_previous()) {
                fprintf(stderr, "could not save \"%s\"; nothing written for %s\n", kBootxPrevious, what); return E_IO;
            }
            printf("saved the previous patched header (%s) to \"%s\"\n", bootx_earlier_name(ev), kBootxPrevious);
        }
        if (undo && bootx_version(rb) == BOOTX_V_CURRENT &&
            bootx_undo_source(bootx_backup(), bootx_previous()) == BOOTX_UNDO_PREVIOUS)
            printf("%s: no original header available; putting back the previous patched header (%s) from \"%s\"\n",
                   what, bootx_earlier_name(bootx_earlier_version(bootx_previous())), kBootxPrevious);
        err = bootx_apply(rb, undo, bootx_backup(), bootx_previous());
    } else if (undo) {                                             /* rage */
        static u8 orig[RAGE_FILE_SIZE];
        err = slurp(kRageBackup, orig, RAGE_FILE_SIZE) == (long)RAGE_FILE_SIZE ? rage_restore(r, orig) : E_NOBACKUP;
    } else {
        err = E_OK;
        if (rage_state(r) == ST_ORIGINAL) {
            static u8 orig[RAGE_FILE_SIZE];
            if (rage_read_file(r, orig) || !rage_is_original(orig)) err = E_UNEXPECTED;
            else if (!spit(kRageBackup, orig, RAGE_FILE_SIZE)) {
                fprintf(stderr, "could not save \"%s\"; nothing written for rage\n", kRageBackup); return E_IO;
            } else printf("saved the original file to \"%s\"\n", kRageBackup);
        }
        if (!err) err = rage_install(r, driver);
    }
    printf("%s %s: %s\n", cmd, what, error_name(err));
    if (err == E_NOBACKUP) printf("(needs \"%s\" in the current directory%s)\n", p == P_RAGE ? kRageBackup : kBootxBackup,
                                  p == P_RAGE ? "" : ", or for Undo of v4 \"BootX header previous\"");
    return err;
}

static void print_status(Rhap *r)
{
    printf("clock fix:       %s\n", state_name(clock_state(r)));
    printf("boot loader:     %s\n", state_name(bootx_state(r, bootx_backup())));
    printf("  header:        %s\n", bootx_vname(r));
    printf("Rage 128 driver: %s\n", state_name(rage_state(r)));
    printf("kernel 1080p:    %s\n", state_name(mode1080_state(r)));
    printf("kernel NVRAM:    %s\n", state_name(nvram_state(r)));
    if (has_booter_img(r)) {
        Rhap *ri = open_booter_img(r);
        printf("booter image:    %s\n", ri ? state_name(bootx_state(ri, bootx_backup())) : "unreadable");
        if (ri) printf("  header:        %s\n", bootx_vname(ri));
    }
}

static int diag_md5(Rhap *r, const char *what)
{
    RFile f;
    static u8 chunk[65536];
    Md5 m; u8 dig[16]; u32 off = 0, n;
    int i;
    if (rhap_lookup(r, what, &f, NULL)) { fprintf(stderr, "%s: not found or unreadable\n", what); return EX_FAIL; }
    md5_init(&m);
    for (off = 0; off < f.size; off += n) {
        n = f.size - off < sizeof(chunk) ? f.size - off : (u32)sizeof(chunk);
        if (rfile_read(r, &f, off, n, chunk)) { fprintf(stderr, "%s: read error\n", what); return EX_FAIL; }
        md5_update(&m, chunk, n);
    }
    md5_final(&m, dig);
    for (i = 0; i < 16; i++) printf("%02x", dig[i]);
    printf("  %s (%lu bytes, inode %lu)\n", what, (unsigned long)f.size, (unsigned long)f.ino);
    return EX_DONE;
}

/* ---------------------------------------------------------------- usage and help */
static int usage(const char *why)
{
    if (why) fprintf(stderr, "rhap-mdd-patch: %s\n", why);
    fprintf(stderr,
        "usage: rhap-mdd-patch DISK status\n"
        "       rhap-mdd-patch DISK apply all (--ati FILE | --no-rage)\n"
        "       rhap-mdd-patch DISK undo all\n"
        "       rhap-mdd-patch DISK apply|undo PATCH... [--ati FILE]\n"
        "  PATCH (a patch name, not a file): bootx clock nvram mode1080 rage,\n"
        "        and booterimg on the installer CD image only\n"
        "Run \"rhap-mdd-patch --help\" for what each patch does, and examples.\n");
    return EX_CMDLINE;
}

static void help(void)
{
    printf(
"rhap-mdd-patch " TOOL_VERSION " (patch logic: rhapsody-patcher-common)\n"
"Applies or undoes the Power Mac G4 MDD patches for Rhapsody 5.6 (Mac OS X\n"
"Server 1.2v3) on a disk, a disk image, or a copy of the installer CD image.\n"
"\n"
"Usage:\n"
"  rhap-mdd-patch DISK status                       show what is applied\n"
"  rhap-mdd-patch DISK apply all --ati FILE         apply every patch\n"
"  rhap-mdd-patch DISK apply all --no-rage          every patch except rage\n"
"  rhap-mdd-patch DISK undo all                     undo every patch it can\n"
"  rhap-mdd-patch DISK apply PATCH... [--ati FILE]  apply the named patches\n"
"  rhap-mdd-patch DISK undo PATCH...                undo the named patches\n"
"\n"
"DISK is either an INSTALLED DISK (a disk holding an installed Rhapsody 1.2v3,\n"
"as /dev/sdX, or an image of one) or the INSTALLER DISC (a copy of the 1.2v3\n"
"installer CD image, \"Mac OS X Server 1.2, MOSX_Booter.toast\"). It is opened\n"
"for writing only by apply and undo.\n"
"\n"
"PATCH is one of these names. They are patch names, not files you supply:\n"
"  name       where        what it changes\n"
"  bootx      disk, disc   BootX boot script header v4: lets BootX start an MDD\n"
"  clock      disk, disc   kernel: timer fix for CPUs above about 1.07 GHz\n"
"  nvram      disk, disc   kernel: reads NVRAM early (saved screen resolution)\n"
"  mode1080   disk, disc   kernel: 512x384 60 Hz timing -> 1920x1080 60 Hz\n"
"  rage       disk, disc   Rage 128 driver, taken from ATI's; NEEDS --ati FILE\n"
"  booterimg  disc only    BootX header in the disc's booter image, which the\n"
"                          installer copies to the disk it installs to\n"
"  all        disk, disc   every patch above that the DISK has\n"
"(\"disk\" = installed disk, \"disc\" = installer disc. booterimg is found on the\n"
"disc by itself; on an installed disk the bootx patch covers the same file.)\n"
"\n"
"Options:\n"
"  --ati FILE  \"ATI Driver Update\" 2.4.4, the Mac OS 9 extension the Rage 128\n"
"              driver is taken from: its data fork, 3010576 bytes. Only rage\n"
"              needs it. To get it out of a Mac OS 9 disk image or an archive:\n"
"                python3 installer/get-ati-driver-update.py OS9.dmg -o FILE\n"
"              The older form \"apply rage FILE\" works too.\n"
"  --no-rage   with apply all: apply everything except rage. apply all refuses\n"
"              to run without --ati or --no-rage unless rage is already applied.\n"
"  -h, --help  this text;  --version  the version\n"
"\n"
"Examples:\n"
"  # everything on an installed disk attached to Linux (keep a copy first):\n"
"  sudo rhap-mdd-patch /dev/sdX apply all --ati \"ATI Driver Update\"\n"
"  # everything on a copy of the installer CD image, booterimg included:\n"
"  rhap-mdd-patch patched.toast apply all --ati \"ATI Driver Update\"\n"
"  # one patch on, one patch off:\n"
"  sudo rhap-mdd-patch /dev/sdX apply clock\n"
"  sudo rhap-mdd-patch /dev/sdX undo nvram\n"
"\n"
"Before writing, every patch named (or, with all, every patch the DISK has)\n"
"must be in a recognised state, or nothing is written. Patches already applied\n"
"are left alone; an earlier boot loader header (v2, v3) is updated to v4. apply\n"
"keeps backups of originals (\"BootX header backup\", \"ATYRage_ndrv backup\",\n"
"\"BootX header previous\") in the current directory; undo needs them there.\n"
"\n"
"Exit status: 0 done; 1 failed or refused (see the messages); 2 bad command\n"
"line, DISK not openable, or apply all without --ati/--no-rage; 3 undo all\n"
"finished, but some patches could not be undone (listed at the end; usually\n"
"a missing backup file).\n"
"\n"
"Diagnostic (not needed for patching):\n"
"  rhap-mdd-patch DISK diag-md5 /path/on/the/Rhapsody/volume\n"
"      prints the MD5 of a file as this tool's own UFS reader reads it, to check\n"
"      that the reader sees the file correctly (\"md5\" is the older spelling).\n");
}

static int is_command(const char *s)
{
    return !strcmp(s, "status") || !strcmp(s, "apply") || !strcmp(s, "undo") || !strcmp(s, "diag-md5") || !strcmp(s, "md5");
}

/* ---------------------------------------------------------------- main */
int main(int argc, char **argv)
{
    static Rhap r;
    static u8 driver[RAGE_DRIVER_SIZE];
    static char msg[300];
    const char *pos[64], *ati = NULL, *disk, *cmd;
    int npos = 0, noRage = 0, dashdash = 0, i, p, k, undo, all = 0, fails = 0, rc;
    int sel[NPATCH], nsel = 0, st[NPATCH], wantRage = 0;
    Disk d;

    for (i = 1; i < argc; i++) {
        const char *a = argv[i];
        if (!dashdash && a[0] == '-' && a[1]) {
            if (!strcmp(a, "-h") || !strcmp(a, "--help")) { help(); return EX_DONE; }
            else if (!strcmp(a, "--version")) { printf("rhap-mdd-patch " TOOL_VERSION "\n"); return EX_DONE; }
            else if (!strcmp(a, "--no-rage")) noRage = 1;
            else if (!strcmp(a, "--ati") || !strncmp(a, "--ati=", 6)) {
                if (ati) return usage("--ati given twice");
                if (a[5] == '=') ati = a + 6;
                else if (++i < argc) ati = argv[i];
                else return usage("--ati needs the path of \"ATI Driver Update\"");
                if (!*ati) return usage("--ati needs the path of \"ATI Driver Update\"");
            } else if (!strcmp(a, "--")) dashdash = 1;
            else { snprintf(msg, sizeof(msg), "unknown option %s", a); return usage(msg); }
        } else {
            if (npos == (int)(sizeof(pos) / sizeof(pos[0]))) return usage("too many arguments");
            pos[npos++] = a;
        }
    }
    if (npos == 0) return usage(NULL);
    if (npos == 1) return usage(is_command(pos[0]) ? "DISK comes first, then the command" : "no command given");
    disk = pos[0]; cmd = pos[1];
    if (!is_command(cmd)) {
        if (is_command(disk)) return usage("DISK comes first, then the command");
        snprintf(msg, sizeof(msg), "unknown command \"%s\"", cmd); return usage(msg);
    }
    if (!strcmp(cmd, "status") || !strcmp(cmd, "diag-md5") || !strcmp(cmd, "md5")) {
        int md = strcmp(cmd, "status") != 0;
        if (ati || noRage) return usage("--ati and --no-rage are used only with apply");
        if (npos != (md ? 3 : 2)) return usage(md ? "diag-md5 takes one path on the Rhapsody volume" : "status takes no arguments");
    }
    undo = !strcmp(cmd, "undo");
    if (!strcmp(cmd, "apply") || undo) {
        if (npos < 3) return usage(undo ? "name the patches to undo, or all" : "name the patches to apply, or all");
        if (undo && (ati || noRage)) return usage("--ati and --no-rage are used only with apply");
        for (k = 2; k < npos; k++) if (!strcmp(pos[k], "all")) all = 1;
        if (all && npos != 3) return usage("\"all\" cannot be combined with patch names");
        if (noRage && !all) return usage("--no-rage is used only with apply all (otherwise just leave rage out)");
        if (all && ati && noRage) return usage("give either --ati FILE or --no-rage, not both");
        if (!all) {
            for (k = 2; k < npos; k++) {
                p = patch_index(pos[k]);
                if (p < 0) {
                    snprintf(msg, sizeof(msg), "\"%s\" is not a patch name (patches: bootx clock nvram mode1080 rage booterimg)", pos[k]);
                    return usage(msg);
                }
                for (i = 0; i < nsel && sel[i] != p; i++) ;
                if (i == nsel) sel[nsel++] = p;
                if (p == P_RAGE && !undo) {
                    wantRage = 1;
                    if (k + 1 < npos && patch_index(pos[k + 1]) < 0) {     /* older form: apply rage FILE */
                        if (ati) return usage("the \"ATI Driver Update\" file is given twice (after rage and with --ati)");
                        ati = pos[++k];
                    }
                }
            }
            if (wantRage && !ati) return usage("apply rage needs the \"ATI Driver Update\" file: --ati FILE");
            if (ati && !wantRage) return usage("--ati is used only with apply rage or apply all");
        }
    }
    /* Check the ATI file before the disk is opened: nothing is written if it is wrong. */
    if (ati && load_ati(ati, driver)) return EX_FAIL;

    gFd = open(disk, (!strcmp(cmd, "apply") || undo) ? O_RDWR : O_RDONLY);
    if (gFd < 0) { fprintf(stderr, "%s: %s\n", disk, strerror(errno)); return EX_CMDLINE; }
    d.read = fd_read; d.write = fd_write; d.ctx = NULL;

    if (rhap_locate(&r, &d)) { fprintf(stderr, "not a usable Rhapsody disk: %s\n", r.msg); return EX_FAIL; }
    for (i = 0; i < RHAP_NINFO; i++) if (r.info[i][0]) printf("%s\n", r.info[i]);
    printf("(%lu sectors read to locate everything)\n", (unsigned long)disk_sectors_read);

    if (!strcmp(cmd, "status")) { print_status(&r); return EX_DONE; }
    if (strcmp(cmd, "diag-md5") == 0 || strcmp(cmd, "md5") == 0) return diag_md5(&r, pos[2]);

    if (all) {
        int disc = has_booter_img(&r);
        static const int order[] = { P_BOOTX, P_CLOCK, P_NVRAM, P_MODE1080, P_RAGE, P_BOOTERIMG };
        for (i = 0; i < NPATCH; i++) {
            p = order[i];
            if (p == P_BOOTERIMG && !disc) continue;
            if (p == P_RAGE && noRage) continue;
            sel[nsel++] = p;
        }
        printf("%s all on this %s: %s", cmd, disc ? "installer disc" : "installed disk", kPatch[sel[0]]);
        for (i = 1; i < nsel; i++) printf(" %s", kPatch[sel[i]]);
        printf("%s\n", noRage ? " (rage left out: --no-rage)" : "");
    }

    /* Check every selected patch first: nothing is written unless all are recognised. */
    for (i = 0; i < nsel; i++) {
        p = sel[i];
        st[i] = patch_state(&r, p);
        if (recognised(st[i]) || (all && undo && st[i] == ST_OLDPATCH_STUCK)) continue;
        fprintf(stderr, "%s: %s; nothing written\n", kPatch[p], state_name(st[i]));
        if (all) fprintf(stderr, "(%s all checks every patch before writing anything; leave %s out by naming the "
                         "others%s)\n", cmd, kPatch[p], p == P_RAGE && !undo ? ", or use --no-rage" : "");
        return EX_FAIL;
    }
    if (all && !undo && !noRage && !ati) {
        for (i = 0; i < nsel && sel[i] != P_RAGE; i++) ;
        if (i < nsel && st[i] != ST_PATCHED) {
            fprintf(stderr, "apply all includes rage, which needs the Mac OS 9 file \"ATI Driver Update\" 2.4.4.\n"
                            "Give it with --ati FILE (installer/get-ati-driver-update.py extracts it from a\n"
                            "Mac OS 9 disk image), or use --no-rage to apply everything else. Nothing written.\n");
            return EX_CMDLINE;
        }
    }

    if (!all) {
        for (i = 0; i < nsel; i++) if (do_patch(&r, sel[i], undo, driver)) fails++;
        return fails ? EX_FAIL : EX_DONE;
    }

    {
        const char *notUndone[NPATCH], *why[NPATCH];
        int nNot = 0;
        for (i = 0; i < nsel; i++) {
            p = sel[i];
            if (!undo && st[i] == ST_PATCHED) { printf("apply %s: already applied; left alone\n", kPatch[p]); continue; }
            if (undo && st[i] == ST_ORIGINAL) { printf("undo %s: not applied; nothing to undo\n", kPatch[p]); continue; }
            if (undo && (why[nNot] = undo_blocker(&r, p)) != NULL) {
                printf("undo %s: cannot be undone: %s; left as it is\n", kPatch[p], why[nNot]);
                notUndone[nNot++] = kPatch[p];
                continue;
            }
            if (do_patch(&r, p, undo, driver)) fails++;
        }
        printf("\nstatus after %s all:\n", cmd);
        print_status(&r);
        rc = fails ? EX_FAIL : EX_DONE;
        if (undo) {
            for (i = 0; i < nsel; i++) {                    /* e.g. a v4 header put back to v3 */
                int s = patch_state(&r, sel[i]);
                for (k = 0; k < nNot && strcmp(notUndone[k], kPatch[sel[i]]); k++) ;
                if (s != ST_ORIGINAL && k == nNot && nNot < NPATCH) {
                    why[nNot] = s == ST_OLDPATCH ? "an earlier patched version was put back (no original available)"
                                                 : state_name(s);
                    notUndone[nNot++] = kPatch[sel[i]];
                }
            }
            if (nNot) {
                printf("\n*** NOT UNDONE: ");
                for (k = 0; k < nNot; k++) printf("%s%s", k ? ", " : "", notUndone[k]);
                printf(" ***\n");
                for (k = 0; k < nNot; k++) printf("  %s: %s\n", notUndone[k], why[k]);
                if (!fails) rc = EX_PARTLY;
            }
        } else if (noRage && rage_state(&r) != ST_PATCHED) {
            printf("\n*** rage (Rage 128 driver) was NOT applied (--no-rage) ***\n");
        }
        if (fails) printf("\n*** %d patch%s failed (see above) ***\n", fails, fails == 1 ? "" : "es");
        return rc;
    }
}
