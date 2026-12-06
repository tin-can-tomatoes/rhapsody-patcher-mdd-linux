# rhapsody-patcher-mdd-linux

Linux tools for running Rhapsody 5.6 (Mac OS X Server 1.2v3) on a Power Mac G4
MDD (PowerMac3,6):

- **`rhapsody-mdd-patcher`**: one file to download and run, for both jobs
  below: `disk` patches a disk that already holds an installed system in one
  pass, `installer` builds an MDD installer disc image. It is a front end to
  the two tools that follow and carries everything they need (see
  "Download").
- **`rhap-mdd-patch`**: applies or removes the MDD patches on a disk that
  holds an installed Rhapsody 1.2v3 system, on an image of such a disk, or on
  a copy of the 1.2v3 installer CD image. It is the command-line counterpart
  of the Mac OS 9 app in
  [rhapsody-patcher-mdd-macos9](https://github.com/tin-can-tomatoes/rhapsody-patcher-mdd-macos9),
  and both are built from the same patch logic,
  [rhapsody-patcher-common](https://github.com/tin-can-tomatoes/rhapsody-patcher-common)
  (in `common/`).
- **`installer/make-mdd-installer.py`**: turns the Mac OS X Server 1.2v3
  installer CD image and a Mac OS 9.2.2 disk image into one CD image to burn.
  An MDD can start that disc's Mac OS (hold C), run "Install Mac OS X Server",
  and end up with an installed system that already carries the patches.
  `installer/rhap_inst_partition.py` marks the install target partition from
  Linux instead of from the Mac OS installer app, and
  `installer/get-ati-driver-update.py` extracts the file the Rage 128 patch
  needs from a Mac OS 9 disk image.

Version 0.10 of these Linux tools. 0.10 adds one step to the installer
image builder: the Mac OS 9 "ATI Driver Update" on the disc gets the standard
1920x1080 timing for Rage 128 cards (see Quick start 2), so the output image
for the tested inputs changes. The patch logic, rhapsody-patcher-common, and
the Mac OS 9 app stay at 0.8, and the Rhapsody-side patches are the same as in
0.8 and 0.9. 0.9 changed the command line only (one command for all patches,
clearer help, the single-file front end, a release tarball). 0.7
is superseded: its boot loader header caused a restart loop on installations
not configured as a server; see "Releases" below. The sound driver and other drivers for Rhapsody on the MDD are in
[rhapsody-drivers-mdd](https://github.com/tin-can-tomatoes/rhapsody-drivers-mdd).

## The patches

| Name | What it changes |
|---|---|
| `clock` | 5 instruction words in `/mach_kernel`: stops the CPU speed measurement overflowing above about 1.07 GHz, which otherwise makes the kernel timer run far too slowly |
| `bootx` | BootX's Open Firmware script header (v4): adds `PowerMac3,6` to its `<COMPATIBLE>` list and, on that model only, sets the Sawtooth identity, deletes the display cards' `Sime` property and opens the Ethernet port. It does not touch `boot-args`. A disk carrying the earlier v2 or v3 header is updated to v4 |
| `booterimg` | the same header inside the installer CD's `/System/Installation/CDIS/HFS_Booter.img`, which the installer copies to the new disk. Installer CD image only; it is the name of a patch, not a file you supply: the tool finds the booter image on the disc |
| `rage` | replaces `ATYRage_ndrv` with the `ATY,Rage128y` driver from your own "ATI Driver Update" 2.4.4 (given with `--ati FILE`), with the standard 1920x1080 timing, a raised version byte and a start-up change meant to keep the saved resolution |
| `mode1080` | 2 data words in the kernel's monitor timing table: 512x384 60 Hz becomes 1920x1080 60 Hz |
| `nvram` | 1 instruction word in `/mach_kernel`: `ppc_init` locates the NVRAM partitions early, aimed at the saved screen resolution not being restored after a restart |

Every patch applies both to an installed disk and to the installer CD image,
except `booterimg` (installer CD image only). `all` means every patch the
target has. Only `rage` needs a file from you. Details, the header versions
and the safety checks are in `common/README.md`.

## Download

The release has three files; most people want the first.

- `rhapsody-mdd-patcher`: the single file. It needs Python 3.8 or later
  (standard library only) on Linux. It contains the installer scripts, a
  prebuilt `rhap-mdd-patch` for x86-64 Linux (glibc 2.34 or later) and that
  tool's C sources. When it runs, it unpacks the tool into a private
  temporary directory (removed on exit), checks that it runs there, and
  otherwise builds it from the bundled sources with the C compiler (`cc`,
  `gcc`, `clang` or `$CC`). It uses no network. `chmod +x` it and run
  `./rhapsody-mdd-patcher --help`.
- `rhapsody-patcher-mdd-linux-0.10.tar.gz`: the same tools as separate files:
  `bin/rhap-mdd-patch`, `installer/` (the scripts and their README), this
  README, and the sources to rebuild the tool without Git or Meson.
- `rhap-mdd-patch-linux-x86_64`: the bare command-line tool.

GitHub's automatic "Source code" archives do not include `common/` (a git
submodule), so they cannot build the tool; use the tarball or a Git clone
(see "Building").

## Quick start 1: patch an installed disk or an image

Attach the Rhapsody disk to a Linux machine (or use an image of it). Keep a
copy of the disk first: this is a raw disk writer.

```sh
lsblk                                         # find the disk, e.g. /dev/sdX
sudo ./rhapsody-mdd-patcher disk /dev/sdX --os9 OS9General_0.dmg
sudo ./rhapsody-mdd-patcher disk /dev/sdX --undo      # takes them off again
```

`disk` takes "ATI Driver Update" out of the Mac OS 9 image, applies every
patch in one pass (`rhap-mdd-patch DISK apply all`) and prints the status.
`--ati FILE` gives the file directly; `--no-rage` leaves the Rage 128 driver
out; `--dry-run` only shows the plan and the current status. It refuses a
disk that is mounted or used for swap (checked in `/proc/self/mounts` and
`/proc/swaps`, for the device and its partitions, or for the loop devices
backed by an image file). The backups that undo needs go to
`DISK-backups` next to an image file, or `./sdX-backups` in the current
directory for `/dev/sdX` (`--backups DIR` to choose); `--undo` with the same
disk finds them again. The `.dmg` is expanded in the temporary directory
(`$TMPDIR`, else `/tmp`): 1.9 GB for OS9General (about 0.75 GB on disk where
sparse files are supported).

The same with the separate tools (from the tarball, or a Git checkout):

```sh
python3 installer/get-ati-driver-update.py OS9General_0.dmg -o "ATI Driver Update"
sudo bin/rhap-mdd-patch /dev/sdX apply all --ati "ATI Driver Update"
```

`apply all` applies every patch the target has in one pass: on an installed
disk `bootx clock nvram mode1080 rage`, on the installer CD image also
`booterimg`. Without `--ati` it refuses to start unless `--no-rage` is given
(or the driver is already applied), so nothing is skipped silently. Patches
already applied are reported and left alone; a v2 or v3 boot loader header is
updated to v4. `undo all` undoes what can be undone and lists, at the end,
anything it could not undo and why (usually a missing backup file); it then
exits with status 3. Single patches can still be applied or undone by name:

```sh
rhap-mdd-patch /dev/sdX status            # read-only
sudo rhap-mdd-patch /dev/sdX apply clock bootx nvram mode1080
sudo rhap-mdd-patch /dev/sdX apply rage --ati "ATI Driver Update"
sudo rhap-mdd-patch /dev/sdX undo nvram
```

`rhap-mdd-patch --help` lists every patch with where it applies, the
options, examples and the exit statuses. The single file runs the tool
directly as `rhapsody-mdd-patcher patch ...` (same arguments) and
`rhapsody-mdd-patcher status DISK`. The older form `apply rage "ATI Driver
Update"` still works.

`rhap-mdd-patch` finds the targets by the same rules as the Mac app and refuses
anything it does not recognise; before writing, every patch named on the
command line (with `all`, every patch the target has) must be in a recognised
state, or nothing is written. The "ATI Driver Update" file is checked before
the disk is opened. The disk is opened for writing only for `apply` and
`undo`, and the first 64 sectors (the partition map) are never written.

Backups of originals (`BootX header backup`, `ATYRage_ndrv backup`) and
`BootX header previous` (the v2 or v3 header, saved before it is updated to
v4) are kept in the current directory; `undo` needs them there, so run it
from the same directory and keep those files. `status` also prints which boot
loader header the disk carries (Apple's original, v4, v3, v2 or v1). Without
`BootX header backup`, `undo bootx` on a v4 disk puts back the header in
`BootX header previous` and says which version it is.

For diagnosis only, `rhap-mdd-patch DISK diag-md5 /path` prints the MD5 of a
file on the Rhapsody volume as the tool's own file-system reader reads it, to
check that the reader sees the file correctly (`md5` is the older spelling and
still works).

`"ATI Driver Update"` is the data fork of ATI's extension, version 2.4.4,
3010576 bytes (`System Folder:Extensions:ATI Driver Update` on Mac OS 9).
`installer/get-ati-driver-update.py` (or `rhapsody-mdd-patcher get-ati`)
extracts it from a Mac OS 9 disk image (`.dmg` or raw), or from an archive if
`unar` is installed, and refuses any other version; OS9General carries the
right one. A copy made on Linux from a mounted HFS volume works too (only the
data fork is needed).

### The installer CD image

The same tool patches a copy of the Mac OS X Server 1.2 installer CD image
(`Mac OS X Server 1.2, MOSX_Booter.toast`; it carries the same kernel and
BootX as the installed 1.2v3 system):

```sh
cp "Mac OS X Server 1.2, MOSX_Booter.toast" patched.toast
rhap-mdd-patch patched.toast apply all --ati "ATI Driver Update"  # or --no-rage
rhap-mdd-patch patched.toast apply bootx booterimg clock nvram    # or by name
```

Only sectors inside existing files change (44 sectors with `mode1080`); the
image keeps its size. `bootx` patches the BootX the CD itself boots from;
`booterimg` patches the BootX inside the booter image the installer copies to
the new disk; and the installer copies the CD's own `/mach_kernel`. A disk
installed from a disc patched this way should therefore start out with the
patched BootX and kernel; this was read from the installer's scripts, then
seen in an emulated installation, and then reported by the owner from an
installation on their MDD with the 0.9 image (see "On real hardware" below).
`rage` can be applied to the CD
too (it carries Apple's original `ATYRage_ndrv`, which the installer also
copies). Quick start 2 does all of this and more in one step.

## Quick start 2: build an MDD installer disc image

```sh
./rhapsody-mdd-patcher installer \
    'Mac OS X Server 1.2, MOSX_Booter.toast' OS9General_0.dmg MOSXS-1.2v3-MDD.toast
# the same from the tarball or a Git checkout:
python3 installer/make-mdd-installer.py \
    'Mac OS X Server 1.2, MOSX_Booter.toast' OS9General_0.dmg MOSXS-1.2v3-MDD.toast
```

`rhapsody-mdd-patcher installer` runs `make-mdd-installer.py` with the same
options (`rhapsody-mdd-patcher installer --help`) and its own unpacked
`rhap-mdd-patch`. The script only reads its inputs, takes `rhap-mdd-patch`
from `--patch-tool PATH` if given, else from `bin/` (the tarball) or an
up-to-date Meson `build/` if that copy runs on this machine, else builds it
from the sources (it prints which), replaces the disc's Mac OS 9.0.4
System Folder with a trimmed Mac OS 9.2.2 System Folder from the OS 9 image,
widens the installer's model list, gives the Mac OS 9 "ATI Driver Update" on
the disc the standard 1920x1080 timing, and applies `bootx booterimg clock
nvram mode1080 rage`. It writes `MOSXS-1.2v3-MDD.toast` only if every step and every
check succeeded, and puts the patch tool's backups in
`MOSXS-1.2v3-MDD.toast-backups/`. Burn the image as one data track on a 700 MB
CD-R. Needs Python 3.8 or later (standard library only), and a C compiler
only if no prebuilt `rhap-mdd-patch` runs on the machine. Options, checks, the System Folder's contents, burning and
the steps on the MDD are described in `installer/README.md`.

The Mac OS 9 timing step: as ATI shipped it, "ATI Driver Update" 2.4.4 drives
1920x1080 at 60 Hz on Rage 128 cards with ATI's own timing (2368-pixel line,
159.84 MHz pixel clock) rather than the standard one (2200-pixel line, 148.50
MHz). The script changes that timing entry in the copy inside the disc's
System Folder, as the Mac OS 9 app in
[macos9-rage-patch](https://github.com/tin-can-tomatoes/macos9-rage-patch)
does: 8 bytes in each of the file's four Rage 128 drivers, in place, with the
resource fork, Finder info and dates untouched. It first checks that the file
is ATI's 2.4.4 and that every byte holds ATI's or the standard value; if not,
it says so, leaves the file alone and finishes the build. `--no-os9-rage-timing`
skips the step (the output is then the same as 0.9's).

## Building

The release tarball (`rhapsody-patcher-mdd-linux-0.10.tar.gz`) needs neither
Git nor Meson. Its `bin/rhap-mdd-patch` is for x86-64 Linux; on another
architecture or C library, `make-mdd-installer.py` builds its own copy from
the tarball's sources, or build one by hand from the unpacked directory with
the two commands under "Without Meson" below.

From Git, clone with the submodule:

```sh
git clone --recurse-submodules https://github.com/tin-can-tomatoes/rhapsody-patcher-mdd-linux
# or, in an existing clone: git submodule update --init
```

With Meson (`sudo pacman -S meson ninja gcc` on Arch Linux):

```sh
meson setup build
meson compile -C build          # builds build/rhap-mdd-patch
```

Meson reaches `common/` through the symbolic link `subprojects/common`.
Without Meson:

```sh
python3 common/tools/gen-bootx-data.py additions common/src/bootx-additions.fs bootx_additions.h
cc -O2 -D_FILE_OFFSET_BITS=64 -Wall -Wno-pointer-sign -Icommon/src -I. -o rhap-mdd-patch \
   src/rhap-mdd-patch.c common/src/core.c common/src/rhapdisk.c common/src/md5.c
```

Both build without Apple's original BootX header, which is why undo of the
boot loader patch needs `BootX header backup`. Building it in is possible
(`-Dcommon:bootx_source=...`, see `common/README.md`), but such a binary
contains Apple's text and must not be published.

`sh tools/make-release.sh [OUTDIR]` builds the three release files from a
checkout (Meson, a C compiler, Python 3 and GNU tar needed) into `release/`
or OUTDIR, and prints their SHA-256; `tools/build-single-file.py` is the
step that makes `rhapsody-mdd-patcher`.

## Tested inputs and output

These are the files the tests used. Other copies of the same products may well
work, because the script and the patch tool check what they need at run time;
the checksums let you tell whether your inputs are byte-for-byte the tested
ones.

| File | Bytes | MD5 | SHA-256 |
|---|---|---|---|
| `Mac OS X Server 1.2, MOSX_Booter.toast` (installer CD) | 681924608 | b6c0ae63f69bfc5b7cab20522221f973 | 91644c8cda502cae15a4fd3f7ded82184c417eeabf6153e3c62c774f80c26ea3 |
| `OS9General_0.dmg` (Mac OS 9.2.2) | 501675559 | 3fd4ed551828c1cf4fe61c71d6e44932 | 878a0c23865c6cb83ce8989fde18b8d376fd6250a85f33476dc59393a759b4f7 |
| `ATI Driver Update` (data fork, used; taken from `OS9General_0.dmg`) | 3010576 | 36017f16d9b24875b3e1c58b6bc6686d | 8cc622c44d476d7b9b9f5fa58227aab2f5ec13ffa45a7d8ff868c7dce2fa11ea |
| `ati_os9_radeon_update.sit` (examined; no ATI Driver Update) | 2006596 | 7d80f907a0d422066ad5a9ecc79273e8 | 49eff6acb89cc958d56beede6abff7a096df2756ebb41d5a861595ffe4507fdb |
| `radeon_9200_dvi-i.sit` (examined; no ATI Driver Update) | 1573854 | a7ff64e1ef955f7a773d6b0e60f447c5 | d26dbf4ffd55587abcaaa664321f1bfb6640e6a9abf9091c2571b2e6cb6ecd5f |
| **output** of `make-mdd-installer.py` 0.10 (CD + OS9General, default profile, rage, Mac OS 9 timing) | 681924608 | e2f8dff9c760fd630e63259f6dc98eed | 734ac70578e2c646b9a89feab05cf9eafe860810df4115a3a34a1757b8af543c |
| **output** of `make-mdd-installer.py` 0.8 and 0.9, and of 0.10 with `--no-os9-rage-timing` (CD + OS9General, default profile, rage) | 681924608 | efa97c90084cc4f40d844c593eee1b6d | 8483491a98cbde44161a744f45dd1a6a618e1bf1d654ded0f2b542918e1396a0 |

The 0.10 output differs from the 0.9 output in exactly 32 bytes, all inside
the data fork of `System Folder:Extensions:ATI Driver Update` on the disc's
Mac OS partition: the 8 timing bytes of each of its four Rage 128 drivers
(compared byte for byte). With `--no-os9-rage-timing`, 0.10 gives the 0.9
image, byte for byte.

The 0.9 checksum is that of releases 0.8 and 0.9 of this repository
(0.9 gives the same image, also through `rhapsody-mdd-patcher installer`) and
of release 0.8 of rhapsody-patcher-common (boot loader header v4, `common/src/bootx-additions.fs`
MD5 4c1b65223706d526ccddf3f276690742). A change to the patch logic, the Forth
additions or the files in `installer/` changes the output. Release 0.7 (header
v3) gave f80283e935a908a843b47a3fa76eb91f; compared byte for byte, the two
outputs differ only in four 2048-byte sectors: the boot loader header of the
disc's own BootX and that of the booter image it installs.
The QEMU installation described below was made with the 0.7 output (header
v3); the 0.8 output has been built and checked by the script, not installed in
QEMU. The same image (MD5 efa97c90084cc4f40d844c593eee1b6d), built with 0.9,
is the one the owner installed from on their MDD (see "On real hardware").

## What was tested

Everything in this repository has been tested on Linux and in QEMU. In
addition, a disc built with 0.9 has been run once on the owner's MDD, and an
image patched with the Linux tool has been written to the MDD's disk and run;
both are described separately under "On real hardware".

- `rhap-mdd-patch`: against image files: an image of a disk with an
  installed 1.2v3 system (status, apply and undo of every patch, back to the
  original bytes), and the installer CD image. For 0.8 also: a disk image
  carrying v3 (written by 0.7) and one carrying v2 updated to v4, with
  `BootX header previous` saved and put back by `undo` without an original;
  the same for `bootx` and `booterimg` on the installer CD image; and an
  image with v4 and the kernel patches booted to the login window in QEMU
  (`g3beige`, where the MDD-only part of the boot script does not run). The
  patch logic's own test (in rhapsody-patcher-common) also covers damaged and
  different disks. For 0.9 also, on copies of the same two images: `apply
  all --ati` then `undo all` back to the original bytes on both; `apply all`
  without the ATI file (refused, nothing written); `apply all` on partly
  patched images and on images carrying v3 (written by 0.7) and v2; `undo
  all` with a missing backup and without the original header (exit status
  3, the rest undone); an unrecognised row (nothing written); every
  per-patch command; the help, usage and bad command lines. `apply all` on
  the installer CD image gives the same bytes and backups as the per-patch
  commands of 0.8.
- `rhapsody-mdd-patcher` (0.9): from a directory holding only that file,
  `installer` gave the 0.9 output checksum above, with the bundled binary and
  with the tool rebuilt from the bundled sources; `disk --os9` applied every
  patch to a copy of the installed-disk image and `disk --undo` returned it
  to the original bytes; `status`, `patch`, `get-ati` and `mark-target` (dry
  run); no temporary files left. The mounted-disk check was tried only
  read-only (it reports the machine's mounted root disk); it has not
  refused a real mounted Rhapsody disk in a test.
- `get-ati-driver-update.py` (0.9): the file it extracts from
  `OS9General_0.dmg` has the MD5 in the table below; the two ATI archives
  and the installer CD image (which carries version 1.5.5) are refused with
  a message and nothing written.
- `make-mdd-installer.py`: two runs on the inputs above gave byte-identical
  outputs and backups, and the inputs were unchanged afterwards. In QEMU 8.2
  (`mac99`), the output starts the Finder from the disc's Mac OS partition,
  Drive Setup 2.1 initialises a blank disk with "Mac OS Server UFS", and
  "Install Mac OS X Server" passes the model check, finds and marks the
  partition, then stops at an NVRAM error (QEMU) and restarts. In QEMU
  (`g3beige`), the patched Rhapsody side boots and installs; afterwards
  `rhap-mdd-patch status` on the installed disk showed clock fix, boot
  loader, Rage 128 driver, kernel 1080p and kernel NVRAM all applied, and the
  installed system reached Setup Assistant. Negative cases (missing or junk
  inputs, wrong ATI file, no compiler, and others) exit with an error and
  leave no output. The full list is in `installer/README.md`.
- `make-mdd-installer.py` 0.10 (Linux and QEMU): the output has the
  checksum in the table; the "ATI Driver Update" read back out of it equals
  the original file patched by macos9-rage-patch's `tools/ati1080-patch.pl`
  plus the same script with its offsets moved to the other three drivers,
  and its resource fork, Finder info and dates are unchanged. With
  `--no-os9-rage-timing` the output is the 0.9 image. A changed timing byte
  or another version of the file was reported and left alone, and the build
  finished. The 0.10 single file `rhapsody-mdd-patcher installer`, run from
  a directory holding only that file, gave the 0.10 checksum, and the 0.9
  checksum with `--no-os9-rage-timing`. The release tarball's
  `make-mdd-installer.py` (bundled binary) gave the 0.10 checksum.
  In QEMU (`mac99`) the new output started Mac OS 9.2.2 from the
  disc's Mac OS partition, the start-up progress bar ran to the end with a
  start-up icon shown, and the Finder appeared. QEMU has no Rage 128, so the
  timing itself was not exercised.

## On real hardware

The owner built the installer image with 0.9 from the tested inputs (output
MD5 efa97c90084cc4f40d844c593eee1b6d, the 0.8 and 0.9 image in the table
above) and ran it on their MDD: one CPU, a PCI Rage 128 card, a 1920x1080
monitor, and a 111 GB SSD as the target disk. Parameter RAM was not reset
beforehand. These are the owner's reports; no log or photograph of the run
was examined.

- The disc's Mac OS 9.2.2 part worked: the SSD was partitioned and formatted
  from it, to the SSD's full size, and "Install Mac OS X Server" ran without
  any problem. It did not report an NVRAM error.
- The machine then restarted into the disc's Rhapsody installer, which came
  up at 1920x1080.
- During "Erasing Mac OS X Server Volume" the progress bar did not move; the
  volume was then formatted and the packages installed. How long the erase
  took was not measured. A still bar during this step is what the disc's
  installer script leads one to expect (read from `rc.cdrom`, not traced
  further): that message sets the bar to 1 % and then runs one blocking
  command (`disk -i` on the target); the loop that would advance the bar is
  commented out.
- After the packages, the freshly installed system started from the SSD with
  no separate patching step, as earlier runs with a separately patched disk
  image had. Whether Rhapsody's one-time restart on the first boot happened
  (`0200_Tune`, see "Releases") was not observed. A resolution chosen in
  Monitors was still in effect after a restart.
- On that installation the network worked (a download with `wget`), and the
  PPCSnapper sound driver's Installer package (rhapsody-drivers-mdd) was
  installed through the graphical Installer; sound worked after a restart.
- The owner pointed out that the 0.9 image leaves the Mac OS 9 "ATI Driver
  Update" on the disc with ATI's own 1920x1080 timing, which could be a
  nuisance for someone who starts the disc with only a Rage 128 card attached
  to a 1920x1080 monitor. 0.10 adds the Mac OS 9 timing step for this (see
  Quick start 2); the 0.10 image has not been run on real hardware.

Separately, the owner reports that they patched a raw image of an installed
system with the Linux tool, wrote that image to the SSD with `dd`, and the
MDD ran from it. The tool version and which patches were applied were not
stated.

## Not tested on real hardware

- `rhap-mdd-patch`, or `rhapsody-mdd-patcher disk`, run directly against a
  block device: it has been run only against image files. The patch logic
  is the same for both; what differs is only how the target is opened and
  its size found, plus the mounted/swap refusal of `rhapsody-mdd-patcher
  disk`;
- `installer/rhap_inst_partition.py` (`rhapsody-mdd-patcher mark-target`)
  marking the target partition of a real disk from Linux;
- the 0.10 installer image, and so its Mac OS 9 timing step on a real Rage 128
  card;
- how the disc was started in the run above (holding C or from Open
  Firmware) was not reported, nor how long any step took, nor whether the
  installed system's Setup Assistant was seen;
- other MDD configurations than the one above (for example two CPUs, or
  another graphics card on its own).

What the patches themselves have been confirmed to do on the owner's MDD,
applied with the Mac OS 9 app, is listed in the rhapsody-patcher-mdd-macos9
README.

## Limits

- Only Rhapsody 5.6 / Mac OS X Server 1.2v3 is recognised: Apple's 1.2v3
  kernel (2983828 bytes, checked by MD5) and BootX header, and the original
  `ATYRage_ndrv`. Anything else is reported as unrecognised and left alone.
- The disk must have exactly one `Apple_Rhapsody_UFS` partition and one
  Rhapsody booter (`Apple_Boot`, or the installer CD's `Apple_HFS` booter),
  both within the first 128 GB; HFS+ booters are refused.
- `rage` needs "ATI Driver Update" 2.4.4 exactly (3010576-byte data fork).
- Undo of `bootx` and `rage` needs the backup files written by `apply`.
- The installer script expects the 1.2v3 installer CD image and an OS 9 image
  whose `Mac OS ROM` lists the MDD (`MacRISC`, `MacRISC3` or `PowerMac3,6`).

## Releases

- 0.10: `make-mdd-installer.py` gives the Mac OS 9 "ATI Driver Update" on
  the disc the standard 1920x1080 timing in its four Rage 128 drivers (32
  bytes, in place; `--no-os9-rage-timing` to skip, also through
  `rhapsody-mdd-patcher installer`). The output image for the tested inputs
  changes (see "Tested inputs and output"). `rhap-mdd-patch` is unchanged
  apart from its version.
- 0.9: command line only; the patches and the installer image are as in
  0.8. `apply all` / `undo all`, `--ati FILE`, a `--help` that lists every
  patch and where it applies, `diag-md5` (was `md5`, which still works), the
  single file `rhapsody-mdd-patcher`, `get-ati-driver-update.py`, and a
  release tarball with everything needed and no Git.
- 0.8: boot loader header v4. The boot script no longer reads or writes Open
  Firmware's `boot-args`. Rhapsody's own tuning script
  (`/etc/startup/0200_Tune`) restarts the machine once on the first boot if
  the server flag `srv=1` needs adding or removing, which is stock
  behaviour. A disk or disc image carrying v2 or v3 is updated to v4.
- 0.7: boot loader header v3, which added `srv=1` to `boot-args` at every
  boot. On an installation not configured as a server this fought
  `0200_Tune` (which removes the flag and restarts), giving an endless
  restart loop; this was observed on the owner's MDD. Superseded by 0.8; do
  not use 0.7.

## Layout

```
meson.build                 native build of rhap-mdd-patch
src/rhap-mdd-patch.c        the command-line front end
common/                     rhapsody-patcher-common (git submodule): the patch logic
subprojects/common          symbolic link to ../common, for Meson
installer/                  make-mdd-installer.py and its modules, rhap_inst_partition.py,
                            get-ati-driver-update.py, mdd_patcher.py (the single file's code)
tools/                      make-release.sh and build-single-file.py: the release files
```

Licensed under the MIT License; see [LICENSE](LICENSE).
`installer/hfswrite.py` contains the HFS catalog sort-order table from
[machfs](https://github.com/elliotnunn/machfs) (MIT, copyright (c) 2018 Elliot
Nunn); its notice is in that file.
