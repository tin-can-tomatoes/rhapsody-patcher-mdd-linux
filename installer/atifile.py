"""atifile.py - find ATI's "ATI Driver Update" (the file the rage patch takes the Rage 128 driver
from) in a Mac OS 9 disk image or in an archive.  Used by make-mdd-installer.py and
get-ati-driver-update.py.  Standard library only (plus the "unar" program for archives).

Only data forks are read or extracted; nothing from an image or archive is run.
"""
import hashlib
import os
import shutil
import subprocess
import tempfile

import macvol
import udif

ATI_SIZE = 3010576     # the "ATI Driver Update" the rage patch expects (ATI 2.4.4)
ATI_MD5 = '36017f16d9b24875b3e1c58b6bc6686d'     # its data fork as ATI shipped it
ATI_PATH = ('System Folder', 'Extensions', 'ATI Driver Update')
ARCHIVE_EXT = ('.sit', '.sitx', '.sea', '.hqx', '.bin', '.zip', '.cpt')

# The 1920x1080 60 Hz timing entry in the data fork of "ATI Driver Update" 2.4.4, as defined by
# macos9-rage-patch (src/atitiming.c): 8 bytes per driver, the same entry in each of the four
# Rage 128 drivers that carry it.  Pixel clock 159.84 -> 148.50 MHz (2 bytes), line length
# 2368 -> 2200 (2 bytes), horizontal front porch 32 -> 88, horizontal sync width 144 -> 44,
# vertical front porch 3 -> 4, vertical sync width 3 -> 5.
TIMING_REL = (0, 1, 4, 5, 8, 11, 18, 21)                  # site offsets from the driver's first site
TIMING_ORIG = bytes((0x3e, 0x70, 0x09, 0x40, 0x20, 0x90, 0x03, 0x03))   # ATI's timing
TIMING_NEW = bytes((0x3a, 0x02, 0x08, 0x98, 0x58, 0x2c, 0x04, 0x05))    # the standard timing
TIMING_DRIVERS = (('ATY,Rage128y', 1230748), ('ATY,Rage128s', 1167899),
                  ('ATY,Rage128Ps', 1098881), ('ATY,Rage128Pd', 1466048))


def timing_sites():
    """[(driver name, [file offset of each of its 8 timing bytes])]"""
    return [(name, [first + r for r in TIMING_REL]) for name, first in TIMING_DRIVERS]


def timing_state(data):
    """Per driver, 'original', 'patched' or 'unrecognised' (with the bytes found):
    [(name, state, found bytes)]."""
    out = []
    for name, offs in timing_sites():
        got = bytes(data[o] for o in offs) if len(data) > offs[-1] else b''
        out.append((name, 'original' if got == TIMING_ORIG else 'patched' if got == TIMING_NEW else 'unrecognised', got))
    return out


def timing_with(data, values):
    """data with every driver's timing bytes set to values (TIMING_ORIG or TIMING_NEW)."""
    b = bytearray(data)
    for _name, offs in timing_sites():
        for o, v in zip(offs, values):
            b[o] = v
    return bytes(b)


def os9_timing_on_volume(img_path, vol_offset, vol_size):
    """Write the standard 1920x1080 timing into "ATI Driver Update" in the Extensions folder of the
    blessed System Folder of the HFS volume at vol_offset (vol_size bytes long) in the image file
    img_path, in place.

    Only those data fork bytes change; the fork's size, the resource fork, the Finder info and the
    catalog record (dates included) are not touched.  The file must be exactly ATI's 2.4.4 data fork
    (checked by MD5 with the timing bytes set to ATI's values) and every timing byte of every driver
    must hold ATI's or the standard value; otherwise nothing is written.  Afterwards the volume is
    read again and the file and the rest of the volume are compared with what was expected.

    Returns (status, message): status 'patched', 'already' (nothing to do), or 'skipped' (the file is
    missing, another version or unrecognised: nothing written).  Raises ValueError if a write
    happened and the read-back does not match (a bug, not a property of the input)."""
    with open(img_path, 'rb') as f:
        v = macvol.open_volume(f, vol_offset)
        v.tree()
        sf = v.nodes.get(v.blessed)
        n = sf.get(*ATI_PATH[1:]) if sf is not None and sf.is_dir else None
        where = '%s:%s' % (sf.path() if sf is not None else '?', ':'.join(ATI_PATH[1:]))
        if n is None or n.is_dir:
            return 'skipped', 'there is no %s on the disc' % where
        vers = macvol.vers_string(n.read_rsrc())
        data = n.read_data()
        if len(data) != ATI_SIZE:
            return 'skipped', ('%s is another version (%s, data fork %d bytes; the timing patch knows only 2.4.4, '
                               '%d bytes); left as it is' % (where, vers, len(data), ATI_SIZE))
        states = timing_state(data)
        bad = [(nm, got) for nm, st, got in states if st == 'unrecognised']
        if bad:
            return 'skipped', ('%s: timing bytes not recognised in %s; left as it is' %
                               (where, ', '.join('%s (%s)' % (nm, got.hex()) for nm, got in bad)))
        if hashlib.md5(timing_with(data, TIMING_ORIG)).hexdigest() != ATI_MD5:
            return 'skipped', ('%s is not the expected 2.4.4 file (data fork MD5 %s, not %s with ATI\'s timing); '
                               'left as it is' % (where, hashlib.md5(data).hexdigest(), ATI_MD5))
        todo = [nm for nm, st, _ in states if st == 'original']
        if not todo:
            return 'already', '%s already has the standard 1920x1080 timing in all %d Rage 128 drivers; nothing changed' % (
                where, len(states))
        want = timing_with(data, TIMING_NEW)
        meta = (n.cnid, n.flags, n.finfo, n.fxinfo, n.crdate, n.mddate, n.bkdate, n.data_len, n.rsrc_len,
                hashlib.md5(n.read_rsrc()).hexdigest())
        edits = {}                                  # image offset -> (old byte, new byte)
        for nm, offs in timing_sites():
            if nm in todo:
                for o in offs:
                    edits[v.data_fork_offset(n, o)] = (data[o], want[o])
        if not all(vol_offset <= o < vol_offset + vol_size for o in edits):
            raise ValueError('BUG: a timing byte maps outside the volume')
        before = _hash_region(f, vol_offset, vol_size, {})
    with open(img_path, 'r+b') as f:
        for off in sorted(edits):
            f.seek(off)
            if f.read(1) != bytes([edits[off][0]]):
                raise ValueError('BUG: byte at image offset %d changed under us; stopped' % off)
            f.seek(off)
            f.write(bytes([edits[off][1]]))
        f.flush()
        os.fsync(f.fileno())
    # read back: a fresh look at the volume, the file, and everything else on the volume
    with open(img_path, 'rb') as f:
        v2 = macvol.open_volume(f, vol_offset)
        v2.tree()
        n2 = v2.nodes[v2.blessed].get(*ATI_PATH[1:])
        meta2 = (n2.cnid, n2.flags, n2.finfo, n2.fxinfo, n2.crdate, n2.mddate, n2.bkdate, n2.data_len, n2.rsrc_len,
                 hashlib.md5(n2.read_rsrc()).hexdigest())
        if n2.read_data() != want:
            raise ValueError('read-back of %s: the data fork is not as written' % where)
        if meta2 != meta:
            raise ValueError('read-back of %s: resource fork, Finder info or catalog record changed' % where)
        if _hash_region(f, vol_offset, vol_size, {o: e[0] for o, e in edits.items()}) != before:
            raise ValueError('read-back: bytes other than the %d timing bytes changed on the volume' % len(edits))
    return 'patched', ('standard 1920x1080 timing (2200 pixels, 148.50 MHz) written into %s: %s, %d bytes, read back' %
                       (where, ', '.join(todo), len(edits)))


def _hash_region(f, start, length, replace):
    """MD5 of length bytes at start in f, with the bytes at the absolute offsets in replace
    ({offset: byte}) taken as those values instead."""
    h = hashlib.md5()
    pos, end = start, start + length
    f.seek(start)
    while pos < end:
        d = bytearray(f.read(min(1 << 22, end - pos)))
        if not d:
            break
        for o, b in replace.items():
            if pos <= o < pos + len(d):
                d[o - pos] = b
        h.update(d)
        pos += len(d)
    return h.hexdigest()


def ati_from_os9(os9_path, workdir, say=print):
    """Return (path, note) of the ATI Driver Update data fork from the OS 9 image, or (None, why).
    The file is written to workdir/"ATI Driver Update"; a UDIF .dmg is expanded to workdir/source.img."""
    src = os9_path
    if udif.is_udif(os9_path):
        src = os.path.join(workdir, 'source.img')
        if not os.path.exists(src):
            say('expanding %s ...' % os9_path)
            udif.expand(os9_path, src)
    with open(src, 'rb') as f:
        pm = macvol.partition_map(f)
        offs = [p['start'] * 512 for p in pm if p['type'] == 'Apple_HFS'] if pm else [0]
        for off in offs:
            try:
                v = macvol.open_volume(f, off)
                v.tree()
            except Exception:
                continue
            sf = v.nodes.get(v.blessed)
            if sf is None:
                continue
            n = sf.get(*ATI_PATH[1:])
            if n is None:
                return None, 'the OS 9 image\'s System Folder has no Extensions:ATI Driver Update'
            d = n.read_data()
            if len(d) != ATI_SIZE:
                return None, ('the OS 9 image\'s "ATI Driver Update" is %d bytes (version %s); the rage patch needs '
                              'the %d-byte one (ATI 2.4.4)' % (len(d), macvol.vers_string(n.read_rsrc()), ATI_SIZE))
            out = os.path.join(workdir, 'ATI Driver Update')
            with open(out, 'wb') as o:
                o.write(d)
            return out, 'taken from the OS 9 image (%s, version %s, md5 %s)' % (
                ':'.join(ATI_PATH), macvol.vers_string(n.read_rsrc()), hashlib.md5(d).hexdigest())
    return None, 'no System Folder found in the OS 9 image'


def ati_from_archive(path, workdir, depth=0):
    """Unpack an archive (StuffIt, zip, ...) with unar and look for the exact "ATI Driver Update".
    Only data forks are extracted; nothing from the archive is run.  Returns (path or None, note)."""
    unar = shutil.which('unar')
    if not unar:
        return None, '%s is not the %d-byte file and "unar" (to unpack archives) is not installed' % (path, ATI_SIZE)
    dest = tempfile.mkdtemp(prefix='ati-', dir=workdir)
    r = subprocess.run([unar, '-q', '-no-directory', '-k', 'visible', '-o', dest, path], capture_output=True, text=True)
    if r.returncode:
        return None, 'unar could not unpack %s: %s' % (path, (r.stderr or r.stdout).strip())
    found, others, nested = None, [], []
    for dp, dn, fn in os.walk(dest):
        for f in fn:
            fp = os.path.join(dp, f)
            if f == 'ATI Driver Update' and os.path.getsize(fp) == ATI_SIZE:
                found = fp
            elif 'ATI Driver Update' in f:
                others.append('%s (%d bytes)' % (f, os.path.getsize(fp)))
            elif f.lower().endswith(ARCHIVE_EXT):
                nested.append(fp)
    if found:
        return found, 'found in archive %s' % path
    if depth < 2:
        for n in nested:
            fp, note = ati_from_archive(n, workdir, depth + 1)
            if fp:
                return fp, note + ' (inside %s)' % path
    return None, ('archive %s has no %d-byte "ATI Driver Update"%s (installer applications inside an archive, such '
                  'as ATI\'s Installer VISE updates, are not unpacked)' % (path, ATI_SIZE,
                  ('; it has ' + ', '.join(others)) if others else ''))


IMAGE_EXT = ('.dmg', '.img', '.image', '.iso', '.toast', '.hfs', '.dsk', '.cdr')


def looks_like_image(path):
    """True if path is a UDIF .dmg, a disk image with an Apple partition map, or an HFS/HFS+ volume."""
    if udif.is_udif(path):
        return True
    with open(path, 'rb') as f:
        if macvol.partition_map(f):
            return True
        try:
            macvol.open_volume(f, 0)
            return True
        except Exception:
            return False


def ati_from_any(src, workdir, say=print):
    """"ATI Driver Update" from src: the file itself, a Mac OS 9 disk image, or an archive.
    Returns (path, note) or (None, why).  The path may be src itself or a file in workdir."""
    if os.path.getsize(src) == ATI_SIZE and not looks_like_image(src):
        return src, 'the file itself is %d bytes' % ATI_SIZE
    if src.lower().endswith(ARCHIVE_EXT):
        return ati_from_archive(src, workdir)
    if src.lower().endswith(IMAGE_EXT) or looks_like_image(src):
        try:
            return ati_from_os9(src, workdir, say)
        except Exception as e:                  # not a readable image after all
            return None, 'could not read %s as a Mac OS disk image (%s)' % (src, e)
    return ati_from_archive(src, workdir)
