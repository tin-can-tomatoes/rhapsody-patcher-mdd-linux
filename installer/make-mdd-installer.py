#!/usr/bin/env python3
"""make-mdd-installer.py - turn the Mac OS X Server 1.2v3 installer CD image into an image to
burn for a Power Mac G4 MDD, in one step.

  python3 installer/make-mdd-installer.py \\
      'Mac OS X Server 1.2, MOSX_Booter.toast' OS9General_0.dmg MOSXS-1.2v3-MDD.toast

What the output gets
  * Mac OS side (partition 8): its Mac OS 9.0.4 System Folder is replaced by a trimmed
    Mac OS 9.2.2 System Folder taken from your OS 9 image (os9_slipstream.py), so an MDD
    can start the disc's Mac OS (hold C) and run "Install Mac OS X Server"; the installer's
    list of supported models gets PowerMac3,4/3,5/3,6.  The "ATI Driver Update" in that System
    Folder gets the standard 1920x1080 60 Hz timing in its four Rage 128 drivers (8 bytes each,
    in place; --no-os9-rage-timing leaves it as ATI shipped it).
  * Rhapsody side, with rhap-mdd-patch: bootx booterimg clock nvram mode1080 rage.
    booterimg patches the booter image the installer copies to the new disk, and the
    installer copies the disc's own /mach_kernel and drivers, so the installed system
    comes out patched.

The inputs are only read.  The CD image is copied to OUTPUT.partial, everything is done on
that copy, and it is renamed to OUTPUT only when every step succeeded.  The patch tool's
backup files (needed to undo its patches) are put in OUTPUT-backups/.

The patch tool used is --patch-tool PATH if given; otherwise a prebuilt bin/rhap-mdd-patch
(release tarball) or an up-to-date Meson build/rhap-mdd-patch, if it runs on this machine;
otherwise it is built from the sources here with a C compiler (cc, gcc or clang, or $CC).
Needs Python 3.8+ (standard library).
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import os9_slipstream  # noqa: E402
from atifile import ATI_SIZE, ati_from_archive, ati_from_os9, os9_timing_on_volume  # noqa: E402
RHAP_PATCHES = ['bootx', 'booterimg', 'clock', 'nvram', 'mode1080']
ROWS = ['clock fix', 'boot loader', 'Rage 128 driver', 'kernel 1080p', 'kernel NVRAM', 'booter image']


class Fail(Exception):
    pass


def say(*a):
    print(*a, flush=True)


def banner(t):
    say('\n=== %s ===' % t)


def md5_file(path, chunk=1 << 22):
    h = hashlib.md5()
    with open(path, 'rb') as f:
        while True:
            d = f.read(chunk)
            if not d:
                break
            h.update(d)
    return h.hexdigest()


def same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.realpath(a) == os.path.realpath(b)


# ---------------------------------------------------------------------------------- patch tool
def tool_sources():
    # The CLI front end is in src/; the patch logic is rhapsody-patcher-common, kept in common/.
    cli = os.path.join(REPO, 'src')
    src = os.path.join(REPO, 'common', 'src')
    tools = os.path.join(REPO, 'common', 'tools')
    return [os.path.join(cli, 'rhap-mdd-patch.c'), os.path.join(src, 'core.c'), os.path.join(src, 'rhapdisk.c'),
            os.path.join(src, 'md5.c'), os.path.join(src, 'bootx-additions.fs'), os.path.join(tools, 'gen-bootx-data.py'),
            os.path.join(src, 'core.h'), os.path.join(src, 'md5.h')]


def tool_runs(path):
    """'' if path is an rhap-mdd-patch that runs on this machine (wrong architecture or C library: it does
    not), else why not."""
    try:
        r = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    if r.returncode or not r.stdout.startswith('rhap-mdd-patch '):
        return 'exit status %d: %s' % (r.returncode, (r.stderr or r.stdout).strip().splitlines()[:1])
    return ''


def find_prebuilt_tool():
    """A prebuilt rhap-mdd-patch shipped with these scripts that runs here, or None.  Looked for: bin/ (the
    release tarball) and build/ (a Meson build, used only if it is newer than every source file)."""
    newest = max((os.path.getmtime(n) for n in tool_sources() if os.path.isfile(n)), default=0)
    for path, what in ((os.path.join(REPO, 'bin', 'rhap-mdd-patch'), 'prebuilt'),
                       (os.path.join(REPO, 'build', 'rhap-mdd-patch'), 'Meson build output')):
        if not os.path.isfile(path):
            continue
        rel = os.path.relpath(path, REPO)
        if what != 'prebuilt' and os.path.getmtime(path) < newest:
            say('%s is older than the sources; not using it' % rel)
            continue
        why = tool_runs(path)
        if why:
            say('%s does not run on this machine (%s); not using it' % (rel, why))
            continue
        say('found %s %s, which runs on this machine' % (what, rel))
        return path
    return None


def build_patch_tool(workdir):
    need = tool_sources()
    src = os.path.dirname(need[1])
    tools = os.path.dirname(need[5])
    for n in need:
        if not os.path.isfile(n):
            raise Fail('cannot build rhap-mdd-patch: %s is missing (if common/ is empty, run\n'
                       '"git submodule update --init"; or give --patch-tool PATH instead)' % n)
    cc = None
    for c in ([os.environ['CC']] if os.environ.get('CC') else []) + ['cc', 'gcc', 'clang']:
        if shutil.which(c.split()[0]):
            cc = c
            break
    if cc is None:
        raise Fail('no C compiler found (tried $CC, cc, gcc, clang).\n'
                   'Install one (e.g. "sudo apt install gcc") or build rhap-mdd-patch as described in the\n'
                   'repository README and pass it with --patch-tool PATH.')
    bdir = os.path.join(workdir, 'build')
    os.makedirs(bdir, exist_ok=True)
    hdr = os.path.join(bdir, 'bootx_additions.h')
    # Same generation step as common/meson.build ("additions"); built without Apple's original header,
    # as the meson build does when no original is given (no -DBOOTX_EMBED_ORIGINAL).
    r = subprocess.run([sys.executable, '-I', os.path.join(tools, 'gen-bootx-data.py'), 'additions',
                        os.path.join(src, 'bootx-additions.fs'), hdr], capture_output=True, text=True)
    if r.returncode:
        raise Fail('generating bootx_additions.h failed:\n%s' % r.stderr)
    exe = os.path.join(bdir, 'rhap-mdd-patch')
    cmd = cc.split() + ['-O2', '-D_FILE_OFFSET_BITS=64', '-Wall', '-Wno-pointer-sign', '-I', src, '-I', bdir,
                        '-o', exe, need[0], need[1], need[2], need[3]]
    say('building rhap-mdd-patch: %s' % ' '.join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise Fail('compiling rhap-mdd-patch failed:\n%s%s' % (r.stdout, r.stderr))
    return exe


def run_tool(tool, args, cwd):
    say('$ rhap-mdd-patch %s' % ' '.join(('"%s"' % a) if ' ' in a else a for a in args))
    r = subprocess.run([tool] + args, cwd=cwd, capture_output=True, text=True)
    out = r.stdout + r.stderr
    for line in out.rstrip().splitlines():
        say('  ' + line)
    return r.returncode, out


def parse_status(out):
    st = {}
    for line in out.splitlines():
        m = re.match(r'^([A-Za-z0-9 ]+?):\s+(.+)$', line)
        if m and m.group(1) in ROWS:
            st[m.group(1)] = m.group(2).strip()
    return st


# ---------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cd', help='Mac OS X Server 1.2v3 installer CD image (e.g. "Mac OS X Server 1.2, MOSX_Booter.toast")')
    ap.add_argument('os9', help='Mac OS 9.2.2 image with an MDD-capable System Folder (UDIF .dmg or raw image)')
    ap.add_argument('output', help='image to create (must not exist unless --force)')
    ap.add_argument('--ati', help='"ATI Driver Update" (data fork, %d bytes) for the rage patch; default: '
                                  'taken from the OS 9 image if it has that exact file' % ATI_SIZE)
    ap.add_argument('--no-rage', action='store_true', help='skip the Rage 128 driver patch')
    ap.add_argument('--no-os9-rage-timing', action='store_true',
                    help='leave the disc\'s Mac OS 9 "ATI Driver Update" with ATI\'s own 1920x1080 timing')
    ap.add_argument('--patch-tool', help='rhap-mdd-patch program to use (default: build it from this repository)')
    ap.add_argument('--profile', help='System Folder profile file (default: os9_slipstream\'s built-in one)')
    ap.add_argument('--any-rom', action='store_true', help='accept a "Mac OS ROM" file that does not list the MDD')
    ap.add_argument('--force', action='store_true', help='replace an existing output and backup folder')
    ap.add_argument('--keep-workdir', action='store_true', help='keep the temporary directory (for debugging)')
    a = ap.parse_args()

    out = os.path.abspath(a.output)
    partial = out + '.partial'
    backups = out + '-backups'
    workdir = None
    ok = False
    try:
        # ---- checks before any work
        for p, what in ((a.cd, 'CD image'), (a.os9, 'OS 9 image')):
            if not os.path.isfile(p):
                raise Fail('%s not found: %s' % (what, p))
        for p in (a.cd, a.os9) + ((a.ati,) if a.ati else ()):
            if os.path.exists(out) and same_file(out, p) or os.path.realpath(out) == os.path.realpath(p):
                raise Fail('the output path is one of the inputs (%s); give a new file name' % p)
            if os.path.realpath(partial) == os.path.realpath(p):
                raise Fail('the output path would overwrite an input (%s)' % p)
        if os.path.exists(out) and not a.force:
            raise Fail('%s already exists (use --force to replace it)' % out)
        if os.path.exists(backups) and not a.force:
            raise Fail('%s already exists; it may hold backups of an earlier run (move it away or use --force)' % backups)
        if not os.path.isdir(os.path.dirname(out)):
            raise Fail('output directory does not exist: %s' % os.path.dirname(out))
        if a.patch_tool and not (os.path.isfile(a.patch_tool) and os.access(a.patch_tool, os.X_OK)):
            raise Fail('--patch-tool %s is not an executable file' % a.patch_tool)
        if a.ati and not os.path.isfile(a.ati):
            raise Fail('--ati file not found: %s' % a.ati)
        profile = open(a.profile, encoding='utf-8').read() if a.profile else None
        cd_md5_before = md5_file(a.cd)
        os9_md5_before = md5_file(a.os9)

        workdir = tempfile.mkdtemp(prefix='.mdd-installer-', dir=os.path.dirname(out))
        rundir = os.path.join(workdir, 'run')      # the patch tool's current directory (backups land here)
        os.mkdir(rundir)

        # ---- patch tool
        banner('rhap-mdd-patch')
        tool = os.path.abspath(a.patch_tool) if a.patch_tool else (find_prebuilt_tool() or build_patch_tool(workdir))
        say('using %s' % tool)

        # ---- ATI Driver Update
        banner('ATI Driver Update (for the rage patch)')
        ati = None
        if a.no_rage:
            say('--no-rage given: the Rage 128 driver will NOT be patched')
        elif a.ati:
            sz = os.path.getsize(a.ati)
            note = ''
            if sz != ATI_SIZE:
                fp, note = ati_from_archive(a.ati, workdir) if sz > 1000 else (None, '')
                if fp:
                    say(note)
                    a.ati, sz = fp, ATI_SIZE
            if sz != ATI_SIZE:
                raise Fail(((note + '.\n') if note else '') +
                           '--ati %s is %d bytes; the rage patch needs the %d-byte "ATI Driver Update" (ATI 2.4.4).\n'
                           'Give the file\'s data fork (on Linux, a copy made from a Mac OS volume keeps only the\n'
                           'data fork, which is what is needed).' % (a.ati, sz, ATI_SIZE))
            ati = os.path.abspath(a.ati)
            say('using %s (md5 %s)' % (ati, md5_file(ati)))
        else:
            ati, note = ati_from_os9(a.os9, workdir, say)
            if ati is None:
                raise Fail('cannot apply the rage patch: %s.\n'
                           'On a Mac OS 9 system the file is System Folder:Extensions:"ATI Driver Update"\n'
                           '(ATI\'s 2.4.4 release, %d bytes in its data fork). Give it with --ati PATH, or\n'
                           'run again with --no-rage to make the image without the Rage 128 driver patch.'
                           % (note, ATI_SIZE))
            say(note)

        # ---- slipstream (copies the CD to OUTPUT.partial)
        banner('Mac OS 9 slipstream (partition 8)')
        if os.path.exists(partial):
            os.remove(partial)
        src_for_slip = os.path.join(workdir, 'source.img') if os.path.exists(os.path.join(workdir, 'source.img')) else a.os9
        try:
            info = os9_slipstream.build(a.cd, src_for_slip, partial, profile=profile, workdir=workdir)
        except os9_slipstream.SlipstreamError as e:
            raise Fail('slipstream: %s' % e)
        p8 = (info['pstart'], info['psize'])
        rom = info['source_sf'].get('Mac OS ROM').read_data()
        i, j = rom.find(b'<COMPATIBLE>'), rom.find(b'</COMPATIBLE>')
        compat = rom[i + 12:j].decode('latin-1').split() if 0 <= i < j else []
        if not ({'MacRISC', 'MacRISC3', 'PowerMac3,6'} & set(compat)) and not a.any_rom:
            raise Fail('the OS 9 image\'s "Mac OS ROM" file does not list the MDD (its <COMPATIBLE> is %s);\n'
                       'an MDD\'s Open Firmware would refuse it. Use a Mac OS 9.2.2 image made for 2002-2003\n'
                       'machines (Mac OS ROM 10.2.1, as in OS9General), or --any-rom to go ahead anyway.' % ' '.join(compat))
        say('Mac OS ROM <COMPATIBLE>: %s (accepted for the MDD)' % ' '.join(compat))

        # ---- Mac OS 9 "ATI Driver Update" on the disc: standard 1920x1080 timing (not fatal)
        banner('Mac OS 9 ATI Driver Update: 1920x1080 timing (partition 8)')
        if a.no_os9_rage_timing:
            os9_timing = ('off', 'left with ATI\'s own 1920x1080 timing (--no-os9-rage-timing)')
        else:
            try:
                os9_timing = os9_timing_on_volume(partial, *p8)
            except ValueError as e:
                raise Fail('Mac OS 9 ATI timing: %s' % e)
        say('ATI Driver Update: %s%s' % ('' if os9_timing[0] in ('patched', 'already', 'off') else 'NOT CHANGED: ',
                                        os9_timing[1]))

        def hash_range(path, start, length):
            h = hashlib.md5()
            with open(path, 'rb') as f:
                f.seek(start)
                left = length
                while left:
                    d = f.read(min(1 << 22, left))
                    h.update(d)
                    left -= len(d)
            return h.hexdigest()
        p8_hash = hash_range(partial, *p8)

        # ---- Rhapsody-side patches
        banner('Rhapsody-side patches')
        rc, st_out = run_tool(tool, [partial, 'status'], rundir)
        if rc:
            raise Fail('rhap-mdd-patch could not read the image (see above)')
        st0 = parse_status(st_out)
        notorig = [k for k, v in st0.items() if v != 'not applied' and not (k == 'Rage 128 driver' and a.no_rage)]
        if notorig:
            raise Fail('the CD image is not in its original state (%s); start from an unpatched copy' %
                       ', '.join('%s: %s' % (k, st0[k]) for k in notorig))
        if ati:
            rc, _ = run_tool(tool, [partial, 'apply', 'rage', ati], rundir)
            if rc:
                raise Fail('the rage patch failed (see above); nothing else was patched yet.\n'
                           'Run again with --no-rage to make the image without it.')
        rc, _ = run_tool(tool, [partial, 'apply'] + RHAP_PATCHES, rundir)
        if rc:
            raise Fail('applying %s failed (see above)' % ' '.join(RHAP_PATCHES))
        rc, st_out = run_tool(tool, [partial, 'status'], rundir)
        st = parse_status(st_out)
        want = [r for r in ROWS if not (r == 'Rage 128 driver' and not ati)]
        bad = [r for r in want if st.get(r) != 'applied']
        if rc or bad:
            raise Fail('after patching, not applied: %s' % ', '.join(bad))
        if hash_range(partial, *p8) != p8_hash:
            raise Fail('BUG: the patch tool changed the Mac OS partition')

        # ---- finish: backups, rename
        banner('Finishing')
        if os.path.exists(backups):
            shutil.rmtree(backups)
        os.mkdir(backups)
        saved = []
        for fn in sorted(os.listdir(rundir)):
            shutil.move(os.path.join(rundir, fn), os.path.join(backups, fn))
            saved.append(fn)
        with open(os.path.join(backups, 'README.txt'), 'w') as f:
            f.write('Backups made by rhap-mdd-patch while patching %s.\n'
                    'To undo a patch on that image (or on a disk installed from it), run rhap-mdd-patch\n'
                    'from THIS directory, e.g.:  cd "%s" && rhap-mdd-patch IMAGE undo rage\n'
                    'Files: %s\n' % (os.path.basename(out), backups, ', '.join(saved)))
        if md5_file(a.cd) != cd_md5_before or md5_file(a.os9) != os9_md5_before:
            raise Fail('BUG: an input changed')
        os.replace(partial, out)
        out_md5 = md5_file(out)
        ok = True

        # ---- summary
        banner('Summary')
        say('output:   %s' % out)
        say('size:     %d bytes (%d sectors of 2048)%s' % (os.path.getsize(out), os.path.getsize(out) // 2048,
            '' if os.path.getsize(out) % 2048 == 0 else '  WARNING: not a multiple of 2048'))
        say('md5:      %s' % out_md5)
        say('Mac OS:   partition %d: Mac OS 9.2.2 System Folder (%d items, %.1f MB), %.1f MB free (was %.1f MB)' % (
            info['partition'], sum(1 for _ in info['new_sf'].walk()) - 1, info['sf_bytes'] / 1e6,
            info['free_after'] / 1e6, info['free_before'] / 1e6))
        say('          ' + info['verify'])
        say('Rhapsody: ' + ', '.join('%s: %s' % (r, st.get(r, '?')) for r in ROWS))
        if not ati:
            say('          *** the Rage 128 driver patch was NOT applied (--no-rage) ***')
        say('Mac OS 9: ATI Driver Update: %s%s' % ('' if os9_timing[0] in ('patched', 'already', 'off') else
                                                  '*** NOT CHANGED *** ', os9_timing[1]))
        say('backups:  %s  (%s) - keep them: undo needs them' % (backups, ', '.join(saved)))
        say('inputs:   unchanged (md5 checked)')
        say('''
Next steps
  1. Burn the image as it is, as one data track (do not put the file on a disc), e.g.:
       wodim -v dev=/dev/sr0 -dao -data "%(o)s"
       xorriso -as cdrecord -v dev=/dev/sr0 -dao "%(o)s"
     Use a 700 MB (80 min) CD-R; the image is %(mb).0f MB.  Check the disc afterwards:
       dd if=/dev/sr0 bs=2048 count=%(sec)d status=none | md5sum     # expect %(md5)s
  2. On the MDD, insert the disc and hold C while it starts: it starts the disc's Mac OS 9.2.2.
  3. Partition the target disk if needed (Utilities:Drive Setup 2.1, "Mac OS Server UFS" scheme,
     or keep an existing Rhapsody partition), then open "Install Mac OS X Server", choose the
     language, and select the Mac OS X Server partition as destination.  The app then sets
     Open Firmware to start the disc's Rhapsody side and restarts (if it reports an NVRAM error,
     start the disc's Rhapsody side from Open Firmware by hand).
  4. The Rhapsody installer and the package installer run, restarting as they go; the installed
     system carries the patched boot loader, kernel and Rage 128 driver.''' % dict(
            o=out, mb=os.path.getsize(out) / 1048576.0, sec=os.path.getsize(out) // 2048, md5=out_md5))
        return 0
    except Fail as e:
        say('\nERROR: %s' % e)
        return 1
    except KeyboardInterrupt:
        say('\ninterrupted')
        return 1
    finally:
        if not ok and os.path.exists(partial):
            os.remove(partial)
        if workdir and not a.keep_workdir:
            shutil.rmtree(workdir, ignore_errors=True)
        elif workdir:
            say('work directory kept: %s' % workdir)


if __name__ == '__main__':
    sys.exit(main())
