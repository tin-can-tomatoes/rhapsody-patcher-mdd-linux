#!/usr/bin/env python3
"""build-single-file.py - build the single-file rhapsody-mdd-patcher (a Python zip application).

  python3 tools/build-single-file.py --binary build/rhap-mdd-patch --out rhapsody-mdd-patcher

The file holds installer/*.py (its entry point is installer/mdd_patcher.py), and under tree/
the prebuilt rhap-mdd-patch (tree/bin/) and the C sources the installer script's build uses
(tree/src/, tree/common/src/, tree/common/tools/gen-bootx-data.py).  Members are sorted and
dated SOURCE_DATE_EPOCH (default 2000-01-01), so the same inputs give the same file.
"""
import argparse
import os
import sys
import time
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = 'import sys\nimport mdd_patcher\nsys.exit(mdd_patcher.main())\n'


def members(binary):
    inst = os.path.join(REPO, 'installer')
    for f in sorted(os.listdir(inst)):
        if f.endswith('.py'):
            yield f, os.path.join(inst, f), 0o644
    yield 'tree/bin/rhap-mdd-patch', binary, 0o755
    yield 'LICENSE', os.path.join(REPO, 'LICENSE'), 0o644
    yield 'tree/common/LICENSE', os.path.join(REPO, 'common', 'LICENSE'), 0o644
    yield 'tree/src/rhap-mdd-patch.c', os.path.join(REPO, 'src', 'rhap-mdd-patch.c'), 0o644
    csrc = os.path.join(REPO, 'common', 'src')
    for f in sorted(os.listdir(csrc)):
        if f.endswith(('.c', '.h', '.fs')):
            yield 'tree/common/src/' + f, os.path.join(csrc, f), 0o644
    yield 'tree/common/tools/gen-bootx-data.py', os.path.join(REPO, 'common', 'tools', 'gen-bootx-data.py'), 0o644


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--binary', required=True, help='the rhap-mdd-patch to bundle (x86-64 Linux for the release)')
    ap.add_argument('--out', required=True, help='file to write')
    a = ap.parse_args()
    epoch = int(os.environ.get('SOURCE_DATE_EPOCH', '946684800'))
    date = time.gmtime(max(epoch, 315532800))[:6]
    tmp = a.out + '.tmp'
    with open(tmp, 'wb') as raw:
        raw.write(b'#!/usr/bin/env python3\n')
        with zipfile.ZipFile(raw, 'w', zipfile.ZIP_DEFLATED) as z:
            def add(name, data, mode):
                zi = zipfile.ZipInfo(name, date)
                zi.compress_type = zipfile.ZIP_DEFLATED
                zi.external_attr = (0o100000 | mode) << 16
                zi.create_system = 3
                z.writestr(zi, data)
            add('__main__.py', MAIN.encode(), 0o644)
            for name, path, mode in members(a.binary):
                if not os.path.isfile(path):
                    sys.exit('missing: %s (is common/ populated? git submodule update --init)' % path)
                with open(path, 'rb') as f:
                    add(name, f.read(), mode)
    os.chmod(tmp, 0o755)
    os.replace(tmp, a.out)
    print('wrote %s' % a.out)


if __name__ == '__main__':
    main()
