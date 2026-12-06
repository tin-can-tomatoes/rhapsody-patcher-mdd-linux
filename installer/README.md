# installer/: an MDD-ready Mac OS X Server 1.2v3 installer disc, in one command

`make-mdd-installer.py` turns the Mac OS X Server 1.2v3 installer CD image into an image to
burn. With the burnt disc, a Power Mac G4 MDD can start the disc's Mac OS (hold C), run
"Install Mac OS X Server", and end up with an installed system that is already patched. No
disk has to be taken out of the machine.

```sh
python3 installer/make-mdd-installer.py \
    'Mac OS X Server 1.2, MOSX_Booter.toast' OS9General_0.dmg MOSXS-1.2v3-MDD.toast
```

The single-file release runs the same script with the same options as
`rhapsody-mdd-patcher installer CD_IMAGE OS9_IMAGE OUTPUT`.

Options:

- `--ati FILE`: "ATI Driver Update" for the Rage 128 patch, or an archive that contains it.
  See "Rage 128 driver" below.
- `--no-rage`: make the image without the Rage 128 driver patch.
- `--patch-tool PATH`: use this `rhap-mdd-patch`. Without it the script uses `bin/rhap-mdd-patch`
  (the release tarball) or `build/rhap-mdd-patch` (a Meson build newer than the sources), if
  that copy runs on this machine (it runs it with `--version` to find out); otherwise it builds
  one from the sources. It prints which it used.
- `--profile FILE`: use your own System Folder profile.
- `--any-rom`: accept a `Mac OS ROM` file that does not list the MDD.
- `--force`: replace an existing output and backup folder.
- `--keep-workdir`: keep the temporary directory for debugging.

Requirements: Python 3.8 or later (standard library only), and a C compiler (`cc`, `gcc`,
`clang` or `$CC`) unless a prebuilt `rhap-mdd-patch` runs on the machine or `--patch-tool` is
given. `unar` is needed only if `--ati` points to an
archive.

## What the output gets

| Part | Change | Done by |
|---|---|---|
| Partition 8 (Mac OS) | Its Mac OS 9.0.4 System Folder is replaced by a trimmed Mac OS 9.2.2 System Folder from the OS 9 image (`Mac OS ROM` 10.2.1, `<COMPATIBLE>MacRISC`). Drive Setup 2.1 is added as `Utilities:Drive Setup 2.1`. The installer's supported-model list gets PowerMac3,4/3,5/3,6. | `os9_slipstream.py` |
| Partition 9 (booter) | Boot loader header patched: `bootx` | `rhap-mdd-patch` |
| Partition 11 (Rhapsody UFS) | `/mach_kernel`: `clock`, `nvram`, `mode1080`. `ATYRage_ndrv`: `rage`. The booter image the installer copies to the new disk (`/System/Installation/CDIS/HFS_Booter.img`): `booterimg`. | `rhap-mdd-patch` |

The wrapper only reads its inputs. It works on `OUTPUT.partial` and renames it to `OUTPUT`
only when every step has succeeded; on failure it exits non-zero and leaves no output. The
patch tool runs in a temporary directory, and its backups (`BootX header backup`,
`ATYRage_ndrv backup`) are moved to `OUTPUT-backups/`. Undo needs them: run
`rhap-mdd-patch IMAGE undo PATCH` (or `undo all`) from that folder.

**What the wrapper checks before it renames the output:**

- The CD image has an Apple partition map and a classic HFS Mac OS partition containing
  "Mac OS X Server Install".
- The OS 9 image has a blessed System Folder with `System` and `Mac OS ROM`, and the ROM
  file's `<COMPATIBLE>` lists `MacRISC`, `MacRISC3` or `PowerMac3,6`. An image whose ROM
  does not (for example the CD's own 9.0.4) is refused.
- The new Mac OS partition is read back item by item: forks, Finder info, catalog IDs and
  the blessed folder.
- Bytes outside partition 8 are unchanged by the slipstream, and partition 8 is unchanged by
  the patch tool.
- The CD is unpatched before patching. After patching, `rhap-mdd-patch status` shows every
  row "applied".
- Both inputs still have their original MD5 at the end.

`rhap-mdd-patch` itself checks every file it patches against the expected original. For
example, it checks that the driver it takes from "ATI Driver Update" is the expected one.

When it has no `--patch-tool` and no prebuilt copy that runs, the wrapper builds the patch
tool from this repository (or the unpacked release tarball) without Meson, the way the Meson build makes it: `python3 common/tools/gen-bootx-data.py
additions common/src/bootx-additions.fs bootx_additions.h`, then
`cc -O2 -D_FILE_OFFSET_BITS=64 -Wall -Wno-pointer-sign -Icommon/src -I. src/rhap-mdd-patch.c
common/src/core.c common/src/rhapdisk.c common/src/md5.c` (in a temporary directory). It is
built without Apple's original BootX header (no `-DBOOTX_EMBED_ORIGINAL`), which is why the
header backup file matters. `common/` must be populated (`git submodule update --init`).

## Rage 128 driver ("ATI Driver Update")

The `rage` patch needs ATI's "ATI Driver Update" 2.4.4, the file whose data fork is
3,010,576 bytes. On a Mac OS 9 system it is `System Folder:Extensions:ATI Driver Update`.

**Where the wrapper looks:**

1. `--ati FILE`, if given. This is the plain data fork, or an archive (`.sit`, `.zip`, …)
   that `unar` unpacks and that contains a 3,010,576-byte "ATI Driver Update". Nested
   archives are searched two levels deep. Installer applications inside an archive are not
   unpacked or run.
2. Otherwise, the OS 9 image's `System Folder:Extensions:ATI Driver Update`.
   `OS9General_0.dmg` contains exactly the right file (MD5 36017f16…, version 2.4.4).
3. If neither works, the wrapper stops and explains. Use `--no-rage` to go on without it.

The same search is available on its own, for use with `rhap-mdd-patch DISK apply all --ati
FILE` on an installed disk:

```sh
python3 installer/get-ati-driver-update.py OS9General_0.dmg -o "ATI Driver Update"
```

It takes a Mac OS 9 disk image (`.dmg` or raw), an archive (with `unar`) or the file itself,
writes only the data fork, and only if it is the 3,010,576-byte version 2.4.4; otherwise it
says what it found (for example the installer CD's own version 1.5.5) and exits 1 without
writing anything. The single file runs it as `rhapsody-mdd-patcher get-ati`.

**The two ATI archives checked (neither contains the file):**

- `ati_os9_radeon_update.sit`: holds "ATI OS 9 Driver Update", an Installer VISE 8.4
  application (data fork starts with `SVCT`), plus a read-me (ATI's January 2005 Mac OS 9
  release). VISE archives could not be unpacked statically. Running the installer inside an
  emulated Mac OS 9.2.2 onto a scratch volume installed ATI 3D Accelerator 5.0.4, ATI 8500
  3D Accelerator 7.0.9, ATI Extension 2.8.7, ATI Graphics Accelerator 5.6.9, ATI Monitor
  3.2.1, ATI Radeon/Rage 128 3D Accelerator 6.4.7, ATI Resource Manager 3.2.1, ATI ROM
  Xtender 1.1.7, ATI Video Accelerator 4.8.7, ATI Video Digitizer 4.3.7, OpenGLRendererATI
  1.3.5 and a read-me (its install log lists exactly these). There is no "ATI Driver
  Update".
- `radeon_9200_dvi-i.sit`: a read-me and `9200os9.sit` holding loose extensions (ATI ROM
  Xtender 1.2, ATI Extension 2.9.0, ATI Graphics Accelerator 5.7.0, and so on). There is no
  "ATI Driver Update".

## The System Folder on the disc

The built-in profile (`python3 installer/os9_slipstream.py --cd X --os9 Y --out Z
--print-profile` prints it) takes from the OS 9 image:

- System 9.2.2, System Resources, Finder 9.2 and `Mac OS ROM` 10.2.1;
- Appearance (platinum theme), a set of fonts and Text Encodings;
- control panels for setting up: Appearance, Date & Time, Extensions Manager, General
  Controls, Keyboard, Memory, Monitors, Mouse, Numbers, Sound, Startup Disk, Text;
- extensions:
  - Apple CD/DVD Driver;
  - Multiprocessing (Apple CPU Plugins, for dual-CPU MDDs);
  - Apple and System Monitor Plugins;
  - video: ATI Driver Update 2.4.4 (ATI cards including the Radeon 9000 Pro and Rage 128) and NVIDIA
    Driver 3.5.2 (GeForce4 MX MDDs);
  - USB Device Extension, USB Software Locator and HID Library (USB keyboard and mouse
    beyond the ROM's built-in support);
  - AppleScript, Color Picker, ColorSync, Contextual Menu, Extensions Manager, SOMobjects,
    Shared Library Managers, Text Encoding Converter, Foreign File Access and ISO 9660
    Access.

With `OS9General_0.dmg` this is 84 items and 38.8 MB. The volume keeps 8.0 MB free (the
CD's original had 4.1 MB).

Left out on purpose: networking, printing, QuickTime, CarbonLib, Multiple Users, Help, and
ATI's 3D/OpenGL/video-playback extensions. "Install Mac OS X Server" uses only InterfaceLib,
NameRegistryLib, ObjectSupportLib and MathLib. Every card starts with the driver in its own
ROM, and ATI Driver Update updates it, so 2D display needs nothing else. The retail-card
extensions from the ATI archives (ATI ROM Xtender and friends) are for ATI retail cards and
are not added.

## Next steps after the wrapper

1. Burn the image as a single data track, as it is. Do not burn the file onto an ISO disc.

   ```sh
   wodim -v dev=/dev/sr0 -dao -data MOSXS-1.2v3-MDD.toast
   # or
   xorriso -as cdrecord -v dev=/dev/sr0 -dao MOSXS-1.2v3-MDD.toast
   ```

   The image is 681,924,608 bytes (332,971 sectors of 2048 bytes), so use a 700 MB / 80 min
   CD-R. Check the disc afterwards with
   `dd if=/dev/sr0 bs=2048 count=332971 | md5sum`; the wrapper prints the expected MD5.
   Some drives add padding when reading, which is why `count=` is given.
2. Start the MDD holding C. The disc's Mac OS 9.2.2 starts.
3. Prepare a target partition. Either use Drive Setup 2.1 on the disc with the
   "Mac OS Server UFS" scheme (this erases that disk), or keep an existing Mac OS X Server
   partition: the installer lists those as destinations.
4. Open "Install Mac OS X Server" and choose a language. Go through Welcome, Important
   Information, License and Install Software, then Select Destination.
5. The app marks the partition `Apple_Rhapsody_Inst`, tries to set Open Firmware to start
   the disc's Rhapsody side, and restarts. If it reports an NVRAM error (it does under QEMU),
   start the disc's Rhapsody side from Open Firmware by hand. The Rhapsody installer then runs on
   its own, followed by the package installer after the first restart.

The alternative without Mac OS is `rhap_inst_partition.py`. It marks the target partition
from Linux exactly as the app does: `Apple_Rhapsody_Inst`, name `0x000001FF 0x0008 0x00`.
It needs the disk attached to a Linux machine.

## What was tested (QEMU 8.2 only; nothing here has run on an MDD)

- **Determinism:** two runs on the inputs below gave byte-identical outputs and identical
  backup files. The inputs were unchanged afterwards (MD5 checked). Supplying the same ATI
  file through `--ati` inside a zip archive gave the same output.
- **`mac99`:** the output boots the Finder from partition 8 (`cd:8,\\:tbxi`). Drive Setup
  2.1 from the disc initialized a blank 2 GB disk with "Mac OS Server UFS". "Install Mac OS X
  Server" passed the model check (QEMU reports PowerMac3,1), found the partition and marked
  it, then stopped at "Error -116 setting NVRAM property" and restarted. The About box (Mac
  OS 9.2.2, Mac OS ROM 10.2.1) was seen on an earlier build of this slipstream, not on this
  output.
- **`g3beige`:** the output's patched Rhapsody side boots (CD image attached as IDE disk 0,
  `hd:9,\\:tbxi`, `-icount shift=4`). Phase 1 ran automatically; after it,
  `rhap-mdd-patch status` on the installed disk showed clock fix, boot loader, Rage 128
  driver, kernel 1080p and kernel NVRAM all **applied**. The package phase ran, and
  `status` was unchanged afterwards. The third boot reached Setup Assistant, as an
  unpatched install does. The Rage 128 driver is not exercised in QEMU (no Rage 128 card).
- **0.9:** the output MD5 is unchanged (the value in the top-level README) when the script
  builds the tool from a Git checkout, when it uses the release tarball's `bin/rhap-mdd-patch`,
  when it builds from the tarball's sources, and through `rhapsody-mdd-patcher installer`
  (bundled binary, and rebuilt from the bundled sources). From the Git checkout its log is
  the same as 0.8's apart from paths.
- **Negative cases:** each exited 1 and left no output:
  - missing CD image;
  - output path equal to either input;
  - output already exists;
  - junk CD image;
  - junk OS 9 image;
  - HFS volume without a System Folder;
  - the CD itself used as the OS 9 image (ROM 9.0.4 without the MDD);
  - wrong-size `--ati`;
  - both ATI archives given as `--ati`;
  - no ATI file and no `--no-rage`;
  - unusable `--patch-tool`;
  - no C compiler.

**Not tested on real hardware:**

- an MDD's Open Firmware booting partition 8 and the trimmed System Folder reaching the
  Finder on MDD hardware;
- Drive Setup 2.1 on the MDD's ATA buses;
- the installer app's NVRAM step on real hardware;
- the CD's Rhapsody installer kernel running on the MDD (that relies on the patched BootX
  and kernel, plus the Open Firmware set-up used to start Rhapsody on the MDD);
- the Rage 128 driver on a real Rage 128 card after a fresh install.

## Tested inputs and output

The inputs used by the tests above, with their checksums and the checksum of the output, are
listed in the repository's top-level README ("Tested inputs and output").

## Files

| File | Purpose |
|---|---|
| `make-mdd-installer.py` | The wrapper. |
| `get-ati-driver-update.py`, `atifile.py` | Extracts "ATI Driver Update" from a Mac OS 9 image or archive; `atifile.py` is the search the wrapper also uses. |
| `mdd_patcher.py` | The code of the single-file `rhapsody-mdd-patcher` (also runs as `python3 installer/mdd_patcher.py`). |
| `os9_slipstream.py` | Replaces the CD's Mac OS System Folder (also usable on its own; `--help`). |
| `macvol.py`, `hfswrite.py`, `udif.py` | HFS/HFS+ reader, classic HFS writer and `.dmg` expander (standard library only). |
| `rhap_inst_partition.py` | Linux alternative to the Mac OS installer app: marks a partition `Apple_Rhapsody_Inst`. |

None of these files contains Apple or ATI data. Everything is copied from your images at run
time.
