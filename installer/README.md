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
- `--no-os9-rage-timing`: leave the Mac OS 9 "ATI Driver Update" on the disc as ATI shipped it
  (ATI's own 1920x1080 timing). See "Mac OS 9 1920x1080 timing" below.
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
| Partition 8 (Mac OS) | `System Folder:Extensions:ATI Driver Update` gets the standard 1920x1080 60 Hz timing in its four Rage 128 drivers (32 bytes of the data fork, changed in place) | `make-mdd-installer.py` with `atifile.py` |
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
- The Mac OS 9 timing step changes only its 32 bytes: afterwards the file's data fork is read
  back and compared with the expected bytes, its resource fork, Finder info and catalog record
  (dates included) are compared with their values before, and the rest of partition 8 is
  checked to be unchanged (MD5).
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

## Mac OS 9 1920x1080 timing ("ATI Driver Update" on the disc)

The slipstreamed System Folder carries the OS 9 image's own "ATI Driver Update" 2.4.4. As ATI
shipped it, its 1920x1080 60 Hz mode on Rage 128 cards uses ATI's own timing (2368-pixel line,
159.84 MHz pixel clock) instead of the standard one that current monitors expect (2200-pixel
line, 148.50 MHz). The wrapper therefore changes that timing entry in the copy on the disc, the
same change that the Mac OS 9 app in
[macos9-rage-patch](https://github.com/tin-can-tomatoes/macos9-rage-patch) makes: 8 bytes in each
of the four Rage 128 drivers in the file that carry the entry (`ATY,Rage128y`, `ATY,Rage128s`,
`ATY,Rage128Ps`, `ATY,Rage128Pd`), 32 bytes in all. The offsets and values are the ones in that
repository's `src/atitiming.c`. The Rhapsody-side `rage` patch uses the same 8 values for the one
driver it installs.

- The file is located the way the slipstream puts it: the Extensions folder of the blessed System
  Folder on partition 8 (`System Folder:Extensions:ATI Driver Update` with the CD and the default
  profile). Its data fork is changed in place on the output image. Its size, resource fork,
  Finder info and catalog record, including the dates, are not touched. The dates stay those of
  the OS 9 image's copy, as the slipstream copies them.
- Before anything is written, the data fork must be 3,010,576 bytes, every one of the 32 bytes
  must hold ATI's value or the standard value, and the data fork with ATI's values in place must
  have the MD5 of ATI's 2.4.4 file (`36017f16…`). Drivers that already have the standard timing
  are left alone. If the file is missing, another version, or has any byte that is neither, the
  wrapper says so, leaves the file as it is, and goes on with the rest of the build (this is not
  an error). One line in the log and one in the summary say what was done.
- Neither the file's data fork nor its resources carry a checksum (the fragments in the data fork
  are PEF containers, listed by offset and length in the `cfrg` resource; PEF headers and the
  `ftag` resource hold no checksum), and the modification date was not changed. This was read
  from the file's structure; how Mac OS 9 picks up the driver was not traced in its code.
- `--no-os9-rage-timing` skips the step. The output is then byte-identical to that of 0.9.
- The timing itself cannot be exercised in QEMU (no Rage 128 there), and the 0.10 image has
  not been run on real hardware, so the step is untested on a real Rage 128.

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
  - video: ATI Driver Update 2.4.4 (ATI cards including the Radeon 9000 Pro and Rage 128; with the
    standard 1920x1080 timing, see above) and NVIDIA Driver 3.5.2 (GeForce4 MX MDDs);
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
6. At "Erasing Mac OS X Server Volume" the progress bar stays still. This is expected: the
   disc's installer script (`rc.cdrom`) sets the bar to 1 % for that message and then runs one
   command that erases the target (`disk -i`) and gives no progress; the loop that would advance
   the bar is commented out. Leave it running. How long the erase takes on a large volume has
   not been measured (on the owner's 111 GB SSD it finished, but its duration was not noted).

The alternative without Mac OS is `rhap_inst_partition.py`. It marks the target partition
from Linux exactly as the app does: `Apple_Rhapsody_Inst`, name `0x000001FF 0x0008 0x00`.
It needs the disk attached to a Linux machine.

## What was tested (QEMU 8.2; one run on an MDD with the 0.9 image, see "On real hardware")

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
- **0.10 (Linux and QEMU only):** compared byte for byte with the 0.9 output, the new output
  differs in exactly 32 bytes, the timing bytes of the four drivers inside "ATI Driver Update"
  on partition 8. The file read back out of the output image equals the result of
  macos9-rage-patch's `tools/ati1080-patch.pl` run on the original file, followed by the same
  script with its offsets moved to the other three drivers. Its resource fork, Finder info and
  dates are those of the 0.9 output. With `--no-os9-rage-timing` the output is byte-identical
  to the 0.9 output. On copies of the 0.9 output, the step left the image untouched and said
  why when one timing byte was changed to an unknown value or one byte elsewhere in the data
  fork was changed (another version), wrote only the remaining drivers when one driver already
  had the standard timing, and reported "already" on its own output. A whole build with the
  file left out of the profile, and one with an OS 9 image whose copy had one byte changed,
  finished with exit status 0 and said that the file was not changed. In QEMU (`mac99`), the
  new output started Mac OS 9.2.2 from partition 8 and reached the Finder (see the top-level
  README).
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

## On real hardware

The owner built the image with 0.9 from the tested inputs (output MD5
`efa97c90084cc4f40d844c593eee1b6d`) and ran it on their MDD: one CPU, a PCI Rage 128 card, a
1920x1080 monitor and a 111 GB SSD as the target. Parameter RAM was not reset beforehand. These
are the owner's reports; no log or photograph was examined.

- **Mac OS side:** the disc's Mac OS 9.2.2 worked; the SSD was partitioned and formatted from
  it to its full size; "Install Mac OS X Server" ran without any problem and did not report an
  NVRAM error.
- **Rhapsody installer:** the machine restarted into it, and it came up at 1920x1080. At
  "Erasing Mac OS X Server Volume" the progress bar did not move (expected, see step 6 above);
  the volume was then formatted and the packages installed. The erase's duration was not noted.
- **Installed system:** after the packages it started from the SSD with no separate patching
  step, as earlier runs with a separately patched disk image had. Whether the one-time restart
  on the first boot happened was not observed. A resolution chosen in Monitors was still in
  effect after a restart. The network worked (a download with `wget`), and the PPCSnapper
  sound driver's package was installed through the graphical Installer, with sound working
  after a restart.
- **Mac OS 9 "ATI Driver Update":** the owner pointed out that the 0.9 image leaves it with
  ATI's own 1920x1080 timing, a possible nuisance when the disc is started with only a Rage 128
  card attached to a 1920x1080 monitor. 0.10's timing step (see "Mac OS 9 1920x1080 timing")
  addresses this; it has not been run on real hardware.

**Not tested on real hardware:**

- the 0.10 image, including the Mac OS 9 timing on a real Rage 128 card;
- `rhap_inst_partition.py` marking the target partition of a real disk from Linux;
- how the disc was started in the run above (holding C or from Open Firmware) was not
  reported, nor how long any step took, nor whether the Setup Assistant was seen;
- other MDD configurations (for example two CPUs, or another graphics card on its own).

## Tested inputs and output

The inputs used by the tests above, with their checksums and the checksum of the output, are
listed in the repository's top-level README ("Tested inputs and output").

## Files

| File | Purpose |
|---|---|
| `make-mdd-installer.py` | The wrapper. |
| `get-ati-driver-update.py`, `atifile.py` | Extracts "ATI Driver Update" from a Mac OS 9 image or archive; `atifile.py` is the search the wrapper also uses, and it holds the Mac OS 9 timing step. |
| `mdd_patcher.py` | The code of the single-file `rhapsody-mdd-patcher` (also runs as `python3 installer/mdd_patcher.py`). |
| `os9_slipstream.py` | Replaces the CD's Mac OS System Folder (also usable on its own; `--help`). |
| `macvol.py`, `hfswrite.py`, `udif.py` | HFS/HFS+ reader, classic HFS writer and `.dmg` expander (standard library only). |
| `rhap_inst_partition.py` | Linux alternative to the Mac OS installer app: marks a partition `Apple_Rhapsody_Inst`. |

None of these files contains Apple or ATI data. Everything is copied from your images at run
time.
