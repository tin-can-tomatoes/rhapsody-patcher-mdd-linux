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
ATI_PATH = ('System Folder', 'Extensions', 'ATI Driver Update')
ARCHIVE_EXT = ('.sit', '.sitx', '.sea', '.hqx', '.bin', '.zip', '.cpt')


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
