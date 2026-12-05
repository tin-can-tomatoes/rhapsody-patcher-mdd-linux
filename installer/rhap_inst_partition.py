#!/usr/bin/env python3
"""rhap_inst_partition.py - mark a partition of an Apple-partitioned disk as the target of the
Mac OS X Server 1.2 (Rhapsody 5.6) CD installer, from Linux, without Mac OS.

The Mac OS application "Install Mac OS X Server" (Mac OS X Server 1.2 CD) does nothing more to
the target disk than this: it changes ONE partition map entry -- the partition chosen in its
"Select Destination" panel -- to

    type  Apple_Rhapsody_Inst
    name  "<packages> <languages> <language>"     e.g. "0x000001FF 0x0008 0x00"

(observed in QEMU with the English installer and its default "full version" selection; see
README).  When the CD's Rhapsody installer (/private/etc/rc.cdrom) boots, it scans the disks
for an Apple_Rhapsody_Inst partition, takes the language from the third word of its name
(0x00 English, 0x01 French, 0x02 German, 0x03 Japanese), splits the partition into
MOSX_OF3_Booter (8 MB) + SecondaryLoader (512 KB) + Apple_Rhapsody_UFS, installs the base
system and copies the name into /private/var/log/auto-install.cfg for the package installer
that runs after the first restart.

Default is a dry run; add --write to change the disk.  The original 512-byte map entry is
saved next to the output as a backup before writing.

  python3 -I rhap_inst_partition.py /dev/sdX                 # list the partition map
  python3 -I rhap_inst_partition.py /dev/sdX --partition 8   # show what would change
  sudo python3 -I rhap_inst_partition.py /dev/sdX --partition 8 --write
"""
import argparse
import os
import struct
import sys

LANGS = {'english': 0x00, 'french': 0x01, 'german': 0x02, 'japanese': 0x03}


def read_map(f):
    f.seek(0)
    ddm = f.read(512)
    if ddm[:2] != b'ER':
        raise SystemExit('no Apple partition map (driver descriptor signature "ER" missing)')
    blk, = struct.unpack_from('>H', ddm, 2)
    if blk not in (512, 1024, 2048, 4096):
        blk = 512
    entries = []
    f.seek(blk)
    first = f.read(512)
    if first[:2] != b'PM':
        # some media keep 512-byte entries even with larger device blocks
        blk = 512
        f.seek(512)
        first = f.read(512)
        if first[:2] != b'PM':
            raise SystemExit('no partition map entries found')
    count, = struct.unpack_from('>I', first, 4)
    for i in range(1, count + 1):
        f.seek(i * blk)
        e = f.read(512)
        if e[:2] != b'PM':
            break
        start, size = struct.unpack_from('>II', e, 8)
        entries.append(dict(index=i, offset=i * blk, start=start, size=size,
                            name=e[16:48].split(b'\0')[0].decode('mac_roman'),
                            type=e[48:80].split(b'\0')[0].decode('mac_roman'),
                            status=struct.unpack_from('>I', e, 88)[0], raw=e))
    return blk, entries


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('disk', help='disk device or image (e.g. /dev/sdb, target.img)')
    ap.add_argument('--partition', type=int, help='index of the partition to mark (as listed)')
    ap.add_argument('--language', default='english', choices=sorted(LANGS))
    ap.add_argument('--packages', default='0x000001FF',
                    help='first word of the name: package selection (default 0x000001FF, what the English installer wrote for its default full install)')
    ap.add_argument('--languages', default='0x0008',
                    help='second word of the name (default 0x0008, what the English installer wrote)')
    ap.add_argument('--name', help='use this exact partition name instead of building one')
    ap.add_argument('--write', action='store_true', help='actually write the change')
    ap.add_argument('--force', action='store_true', help='allow a partition type other than Apple_Rhapsody_UFS/Apple_UFS/Apple_HFS/Apple_Free')
    a = ap.parse_args()

    mode = 'r+b' if a.write else 'rb'
    with open(a.disk, mode) as f:
        blk, ents = read_map(f)
        unit = 512 if blk == 512 else blk
        print('%s: %d map entries, block size %d' % (a.disk, len(ents), blk))
        for e in ents:
            print('  %2d %-22s %-32r start %10d size %10d (%7.1f MB) status 0x%08x' % (
                e['index'], e['type'], e['name'], e['start'], e['size'], e['size'] * unit / 1048576.0, e['status']))
        inst = [e['index'] for e in ents if e['type'] == 'Apple_Rhapsody_Inst']
        if inst:
            print('note: already marked: partition(s) %s; rc.cdrom uses the first disk it finds with one' % inst)
        if a.partition is None:
            return
        tgt = next((e for e in ents if e['index'] == a.partition), None)
        if tgt is None:
            raise SystemExit('no partition %d' % a.partition)
        ok_types = ('Apple_Rhapsody_UFS', 'Apple_UFS', 'Apple_HFS', 'Apple_Free', 'Apple_Rhapsody_Inst')
        if tgt['type'] not in ok_types and not a.force:
            raise SystemExit('partition %d is %s; refusing (use --force)' % (a.partition, tgt['type']))
        if a.partition < 3:
            raise SystemExit('rc.cdrom reads the two entries before the target; use a partition numbered 3 or higher')
        size_mb = tgt['size'] * unit / 1048576.0
        if size_mb < 600:
            print('warning: %.0f MB is small; the installer asked for about 531 MB plus 8.5 MB for booter and loader' % size_mb)
        m2 = next(e for e in ents if e['index'] == a.partition - 2)
        m1 = next(e for e in ents if e['index'] == a.partition - 1)
        booter = m2['type'] in ('Apple_HFS', 'Apple_Boot') and m2['name'].startswith('MOSX_OF') and m2['name'].endswith('_Booter')
        loader = 'Loader' in m1['type'] and 'SecondaryLoader' in m1['name']
        if booter != loader:
            raise SystemExit('partition %d has a booter but no loader before it (or the reverse); rc.cdrom would abort '
                             '("Remove orphan booter or loader")' % a.partition)
        if booter:
            print('rc.cdrom will reuse booter #%d and loader #%d and turn #%d into the UFS partition' % (
                m2['index'], m1['index'], a.partition))
        else:
            print('rc.cdrom will split #%d into MOSX_OF3_Booter (8 MB), SecondaryLoader (512 KB) and Apple_Rhapsody_UFS'
                  % a.partition)
        name = a.name or '%s %s 0x%02X' % (a.packages, a.languages, LANGS[a.language])
        nb = name.encode('mac_roman')
        if len(nb) > 31:
            raise SystemExit('name longer than 31 bytes')
        if len(name.split(' ')) < 3 or not name.split(' ')[2].startswith('0x0'):
            print('warning: rc.cdrom expects three words, the third 0x00..0x03; otherwise it aborts with WRONG_INSTALLER')
        new = bytearray(tgt['raw'])
        new[16:48] = nb.ljust(32, b'\0')
        new[48:80] = b'Apple_Rhapsody_Inst'.ljust(32, b'\0')
        print('partition %d: type %r -> %r, name %r -> %r' % (a.partition, tgt['type'], 'Apple_Rhapsody_Inst', tgt['name'], name))
        if not a.write:
            print('dry run: nothing written (add --write)')
            return
        bak = os.path.abspath(os.path.basename(a.disk.rstrip('/')) + '.pm%d.bak' % a.partition)
        with open(bak, 'wb') as b:
            b.write(tgt['raw'])
        f.seek(tgt['offset'])
        f.write(bytes(new))
        f.flush()
        os.fsync(f.fileno())
        _, again = read_map(f)
        chk = next(e for e in again if e['index'] == a.partition)
        assert chk['type'] == 'Apple_Rhapsody_Inst' and chk['name'] == name
        print('written; original entry saved to %s' % bak)


if __name__ == '__main__':
    main()
