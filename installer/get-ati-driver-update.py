#!/usr/bin/env python3
"""get-ati-driver-update.py - extract ATI's "ATI Driver Update" (the file rhap-mdd-patch's rage
patch takes the Rage 128 driver from) out of a Mac OS 9 disk image or an archive.

  python3 installer/get-ati-driver-update.py OS9General_0.dmg -o "ATI Driver Update"
  bin/rhap-mdd-patch DISK apply all --ati "ATI Driver Update"     # in the release tarball
  # (from a Git checkout: build/rhap-mdd-patch after the Meson build; the single-file
  #  rhapsody-mdd-patcher does both steps: rhapsody-mdd-patcher disk DISK --os9 OS9General_0.dmg)

SOURCE is one of:
  * a Mac OS 9 disk image (UDIF .dmg, or a raw image with or without a partition map): the
    file is read from the blessed System Folder, Extensions:ATI Driver Update;
  * an archive (.sit, .zip, ...): unpacked with "unar" (must be installed), nested archives
    two levels deep; installer applications inside it are not unpacked or run;
  * the file itself (copied after the check).

Only the data fork is written, which is all the rage patch uses.  It must be the
3,010,576-byte data fork of version 2.4.4; any other version is refused with a message.
OUTPUT is written only when the right file was found (exit status 0); otherwise the exit
status is 1 and nothing is written.  The source is only read.
"""
import argparse
import hashlib
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from atifile import ATI_SIZE, ati_from_any  # noqa: E402

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('source', help='Mac OS 9 disk image, archive, or the file itself')
    ap.add_argument('-o', '--output', required=True, help='where to write "ATI Driver Update" (must not exist '
                                                           'unless --force)')
    ap.add_argument('--force', action='store_true', help='replace an existing OUTPUT')
    a = ap.parse_args()

    def fail(msg):
        print('ERROR: %s' % msg, file=sys.stderr)
        return 1

    src, out = a.source, os.path.abspath(a.output)
    if not os.path.isfile(src):
        return fail('not found: %s' % src)
    if os.path.exists(out) and (not a.force or os.path.samefile(out, src)):
        return fail('%s already exists%s' % (out, '' if os.path.samefile(out, src) else ' (use --force to replace it)'))
    if not os.path.isdir(os.path.dirname(out)):
        return fail('output directory does not exist: %s' % os.path.dirname(out))

    # Work next to the output: expanding a .dmg needs room (the expanded image is removed afterwards).
    workdir = tempfile.mkdtemp(prefix='.ati-', dir=os.path.dirname(out))
    try:
        found, note = ati_from_any(src, workdir)
        if found is None:
            return fail('%s.\nNo "ATI Driver Update" 2.4.4 (data fork of %d bytes) was found; nothing written.\n'
                        'On a Mac OS 9 system it is System Folder:Extensions:ATI Driver Update; a Mac OS 9.2.2\n'
                        'image such as OS9General carries it.' % (note.rstrip('.'), ATI_SIZE))
        with open(found, 'rb') as f:
            data = f.read()
        if len(data) != ATI_SIZE:                   # the helpers already check this; keep it certain
            return fail('%s is %d bytes, not %d (a different version); nothing written' % (found, len(data), ATI_SIZE))
        tmp = os.path.join(workdir, 'out')
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, out)
        print(note)
        print('wrote %s (%d bytes, md5 %s)' % (out, len(data), hashlib.md5(data).hexdigest()))
        print('use it with:  bin/rhap-mdd-patch DISK apply all --ati "%s"   (from the release tarball)' % a.output)
        print('          or: rhapsody-mdd-patcher disk DISK --ati "%s"' % a.output)
        return 0
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
