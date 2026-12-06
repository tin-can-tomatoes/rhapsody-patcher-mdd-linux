#!/usr/bin/env python3
"""rhapsody-mdd-patcher - Rhapsody 5.6 (Mac OS X Server 1.2v3) on a Power Mac G4 MDD, from Linux.

The two main jobs:

  rhapsody-mdd-patcher disk DISK --os9 OS9_IMAGE
      patch a disk (or disk image) that already holds an installed Rhapsody 1.2v3:
      every patch in one pass, the Rage 128 driver taken from the Mac OS 9 image.
      Backups (undo needs them): DISK-backups next to an image, ./sdX-backups for
      /dev/sdX.  "disk DISK --undo" takes the patches off again.
  rhapsody-mdd-patcher installer CD_IMAGE OS9_IMAGE OUTPUT
      build an MDD-ready installer CD image to burn, from the 1.2v3 installer CD image
      and a Mac OS 9.2.2 disk image.  Its options (--no-rage, --no-os9-rage-timing,
      --ati FILE, ...) are those of make-mdd-installer.py: "installer --help".

Other commands:

  status DISK               show which patches are applied (read-only)
  patch DISK ARGS...        run rhap-mdd-patch itself (per-patch use; see "patch --help")
  get-ati SOURCE -o FILE    extract "ATI Driver Update" from a Mac OS 9 image or archive
  mark-target DISK ...      mark the installer's target partition from Linux (dry run
                            unless --write)

"rhapsody-mdd-patcher COMMAND --help" describes each command.

This front end calls the same code as the separate scripts in the project's installer/
directory and the rhap-mdd-patch program.  Run as the single-file release, it unpacks
its rhap-mdd-patch (x86-64 Linux) into a private temporary directory, removed on exit,
checks that it runs, and otherwise builds it there from the bundled C sources with
the C compiler (cc, gcc, clang or $CC).  It uses no network.
"""
import argparse
import glob
import importlib
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VERSION = '0.10'
PROG = 'rhapsody-mdd-patcher'
BUNDLE = 'tree/'               # inside the single file: bin/, src/, common/ as in the repository


class Fail(Exception):
    pass


def say(*a):
    print(*a, flush=True)


def wrapper():
    return importlib.import_module('make-mdd-installer')


# ---------------------------------------------------------------------------------- the native tool
class Tool:
    """Finds (or builds) rhap-mdd-patch once, lazily; owns the private temporary directory."""

    def __init__(self, rebuild=False):
        self.rebuild = rebuild
        self.tmp = None
        self.path = None

    def tempdir(self):
        if self.tmp is None:
            self.tmp = tempfile.mkdtemp(prefix=PROG + '-')
        return self.tmp

    def cleanup(self):
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None

    def get(self):
        if self.path:
            return self.path
        w = wrapper()
        archive = HERE if zipfile.is_zipfile(HERE) else None
        if archive:                          # the single file: unpack bin/, src/, common/
            tree = os.path.join(self.tempdir(), 'tree')
            with zipfile.ZipFile(archive) as z:
                for m in z.infolist():
                    if not m.filename.startswith(BUNDLE) or m.is_dir():
                        continue
                    dst = os.path.join(tree, *m.filename[len(BUNDLE):].split('/'))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with z.open(m) as s, open(dst, 'wb') as d:
                        shutil.copyfileobj(s, d)
                    os.chmod(dst, 0o755 if m.filename.endswith('/rhap-mdd-patch') else 0o644)
            w.REPO = tree                    # the wrapper's lookup and build then use this tree
            where = 'bundled in this file'
        else:
            where = 'in %s' % w.REPO
        tool = None
        if self.rebuild:
            say('--rebuild-tool: not using a prebuilt rhap-mdd-patch')
        else:
            tool = w.find_prebuilt_tool()
        if tool is None:
            say('building rhap-mdd-patch from the sources %s' % where)
            try:
                tool = w.build_patch_tool(self.tempdir())
            except w.Fail as e:
                raise Fail('%s\nNo usable rhap-mdd-patch: the prebuilt one is for x86-64 Linux with glibc 2.34 or '
                           'later, and building one needs a C compiler.' % e)
        if w.tool_runs(tool):
            raise Fail('the rhap-mdd-patch just built does not run: %s' % w.tool_runs(tool))
        say('rhap-mdd-patch: %s' % (tool if not archive else 'ready (%s)' % os.path.relpath(tool, self.tmp)))
        self.path = tool
        return tool


def run(tool, args, cwd=None):
    """Runs rhap-mdd-patch with its output passed straight through; returns its exit status."""
    sys.stdout.flush()
    return subprocess.run([tool] + args, cwd=cwd).returncode


# ---------------------------------------------------------------------------------- mounted?
def mounted_parts(disk):
    """Mount points and swap areas using DISK (Linux).  Checked: DISK itself if it is a block device,
    or the loop devices backed by DISK if it is a file; with their partitions (/sys/class/block);
    against /proc/self/mounts and /proc/swaps."""
    real = os.path.realpath(disk)
    try:
        st = os.stat(real)
    except OSError:
        return []
    devs = set()
    if stat.S_ISBLK(st.st_mode):
        devs.add(real)
    else:
        for bf in glob.glob('/sys/block/loop*/loop/backing_file'):
            try:
                with open(bf) as f:
                    if os.path.realpath(f.read().strip()) == real:
                        devs.add('/dev/' + bf.split('/')[3])
            except OSError:
                pass
    for d in list(devs):
        n = os.path.basename(d)
        for p in glob.glob('/sys/class/block/%s/%s*' % (n, n)):
            if os.path.exists(os.path.join(p, 'partition')):
                devs.add('/dev/' + os.path.basename(p))
    hits = []
    for table, col in (('/proc/self/mounts', 1), ('/proc/swaps', None)):
        try:
            with open(table) as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            w = line.split()
            if not w or w[0] == 'Filename':
                continue
            src = w[0].replace('\\040', ' ')
            if src.startswith('/') and os.path.realpath(src) in devs:
                hits.append('%s on %s' % (src, w[col]) if col else '%s (swap)' % src)
    return hits


# ---------------------------------------------------------------------------------- commands
def default_backups(disk):
    real = os.path.realpath(disk)
    if os.path.exists(real) and stat.S_ISBLK(os.stat(real).st_mode):
        return os.path.abspath(os.path.basename(real) + '-backups')      # ./sdX-backups
    return os.path.abspath(disk) + '-backups'                            # next to the image


def cmd_disk(argv, tool):
    ap = argparse.ArgumentParser(prog=PROG + ' disk', formatter_class=argparse.RawDescriptionHelpFormatter,
                                 description='''\
Every MDD patch in one pass on a disk or disk image that holds an installed
Rhapsody 1.2v3 (bootx clock nvram mode1080 rage; on the installer CD image
also booterimg), then the status. This runs "rhap-mdd-patch DISK apply all"
(or "undo all" with --undo).

The Rage 128 driver patch needs ATI's "ATI Driver Update" 2.4.4: give a Mac OS 9
image that has it (--os9; OS9General does), or the file (--ati), or leave the
driver out with --no-rage.

Backups of originals, which undo needs, are kept in a folder printed at the
start: by default DISK-backups next to an image file, or ./sdX-backups in the
current directory for a device /dev/sdX; --backups DIR to choose. Keep it:
--undo with the same DISK finds it again.''',
                                 epilog='''\
examples:
  sudo %(p)s disk /dev/sdX --os9 OS9General_0.dmg
  %(p)s disk hd.img --ati "ATI Driver Update"
  %(p)s disk hd.img --undo

Exit status: that of rhap-mdd-patch (0 done, 1 failed or refused, 2 bad
command line, 3 undo finished but something could not be undone); 1 also for
an error found here (e.g. the disk is mounted).''' % {'p': PROG})
    ap.add_argument('disk', metavar='DISK', help='disk device (/dev/sdX) or disk image')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--os9', metavar='IMAGE', help='Mac OS 9 disk image (or archive) to take "ATI Driver Update" from')
    g.add_argument('--ati', metavar='FILE', help='"ATI Driver Update" itself (or an image or archive holding it)')
    g.add_argument('--no-rage', action='store_true', help='apply everything except the Rage 128 driver')
    ap.add_argument('--undo', action='store_true', help='undo every patch that can be undone (undo all)')
    ap.add_argument('--backups', metavar='DIR', help='folder for the backup files (default: see above)')
    ap.add_argument('--dry-run', action='store_true',
                    help='check everything and show the plan and the current status; write nothing')
    a = ap.parse_args(argv)

    if a.undo and (a.os9 or a.ati or a.no_rage):
        raise Fail('--undo takes no --os9, --ati or --no-rage')
    disk = os.path.abspath(a.disk)
    if not os.path.exists(disk):
        raise Fail('not found: %s' % a.disk)
    users = mounted_parts(disk)
    if users:
        raise Fail('%s is in use: %s.\nUnmount it (and turn off swap on it) first.' % (a.disk, '; '.join(users)))
    backups = os.path.abspath(a.backups) if a.backups else default_backups(disk)
    if a.undo and not os.path.isdir(backups):
        say('note: the backup folder %s does not exist; undo of bootx and rage will need it' % backups)

    ati = None
    if a.os9 or a.ati:
        src = a.os9 or a.ati
        if not os.path.isfile(src):
            raise Fail('not found: %s' % src)
        import atifile
        work = tempfile.mkdtemp(prefix='ati-', dir=tool.tempdir())
        ati, note = atifile.ati_from_any(src, work, say)
        if ati is None:
            raise Fail('%s.\nNo "ATI Driver Update" 2.4.4 (%d bytes) found; nothing written. Give another\n'
                       'source, or --no-rage to apply everything except the Rage 128 driver.'
                       % (note.rstrip('.'), atifile.ATI_SIZE))
        say('ATI Driver Update: %s' % note)

    args = [disk, 'undo' if a.undo else 'apply', 'all']
    if ati:
        args += ['--ati', os.path.abspath(ati)]
    if a.no_rage:
        args += ['--no-rage']
    t = tool.get()
    say('backups:  %s' % backups)
    if a.dry_run:
        say('dry run: would run  rhap-mdd-patch %s  (in the backup folder); current status:' %
            ' '.join(('"%s"' % x) if ' ' in x else x for x in args))
        return run(t, [disk, 'status'])
    os.makedirs(backups, exist_ok=True)
    say('$ rhap-mdd-patch %s' % ' '.join(('"%s"' % x) if ' ' in x else x for x in args))
    rc = run(t, args, cwd=backups)
    if not os.listdir(backups):
        os.rmdir(backups)                     # nothing was saved: do not leave an empty folder
    else:
        say('backups kept in %s (undo needs them)' % backups)
    return rc


def cmd_status(argv, tool):
    ap = argparse.ArgumentParser(prog=PROG + ' status', description='Show which patches are applied on DISK '
                                 '(read-only; the same as "rhap-mdd-patch DISK status").')
    ap.add_argument('disk', metavar='DISK', help='disk device, disk image or installer CD image')
    a = ap.parse_args(argv)
    return run(tool.get(), [a.disk, 'status'])


def cmd_patch(argv, tool):
    if not argv or argv[0] in ('-h', '--help') and len(argv) == 1:
        say('usage: %s patch DISK COMMAND ...\n\nRuns rhap-mdd-patch with these arguments, unchanged, in the current\n'
            'directory (which is where it keeps and looks for its backup files). Its help:\n' % PROG)
    return run(tool.get(), argv or ['--help'])


def cmd_script(module, prog, argv):
    """Runs one of the installer scripts' main() with argv; returns its exit status."""
    m = importlib.import_module(module)
    old = sys.argv
    sys.argv = [prog] + argv
    try:
        rc = m.main()
    except SystemExit as e:
        rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        if not isinstance(e.code, (int, type(None))):
            print(e.code, file=sys.stderr)
    finally:
        sys.argv = old
    return rc or 0


def cmd_installer(argv, tool):
    if any(x in ('-h', '--help') for x in argv) or '--patch-tool' in argv or any(x.startswith('--patch-tool=') for x in argv):
        return cmd_script('make-mdd-installer', PROG + ' installer', argv)
    if not [x for x in argv if not x.startswith('-')]:
        return cmd_script('make-mdd-installer', PROG + ' installer', argv)   # let it print its usage error
    return cmd_script('make-mdd-installer', PROG + ' installer', argv + ['--patch-tool', tool.get()])


COMMANDS = {
    'disk': cmd_disk,
    'installer': cmd_installer,
    'status': cmd_status,
    'patch': cmd_patch,
    'get-ati': lambda argv, tool: cmd_script('get-ati-driver-update', PROG + ' get-ati', argv),
    'mark-target': lambda argv, tool: cmd_script('rhap_inst_partition', PROG + ' mark-target', argv),
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    rebuild = False
    while argv and argv[0].startswith('-'):
        if argv[0] in ('-h', '--help'):
            say(__doc__.strip('\n'))
            say('\nOptions before the command:\n'
                '  --rebuild-tool  build rhap-mdd-patch from the sources even if the prebuilt one runs\n'
                '  --version       the version')
            return 0
        if argv[0] == '--version':
            say('%s %s' % (PROG, VERSION))
            return 0
        if argv[0] == '--rebuild-tool':
            rebuild = True
            argv = argv[1:]
            continue
        print('%s: unknown option %s (see %s --help)' % (PROG, argv[0], PROG), file=sys.stderr)
        return 2
    if not argv or argv[0] not in COMMANDS:
        print('usage: %s disk DISK (--os9 OS9_IMAGE | --ati FILE | --no-rage) [--undo]\n'
              '       %s installer CD_IMAGE OS9_IMAGE OUTPUT\n'
              '       %s status DISK | patch DISK ... | get-ati SOURCE -o FILE | mark-target DISK ...\n'
              '%s"%s --help" explains the commands.' % (PROG, PROG, PROG, ('unknown command "%s"; ' % argv[0]) if argv else '', PROG),
              file=sys.stderr)
        return 2
    tool = Tool(rebuild)

    def on_term(signum, frame):
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, on_term)
    try:
        return COMMANDS[argv[0]](argv[1:], tool)
    except Fail as e:
        print('ERROR: %s' % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('\ninterrupted', file=sys.stderr)
        return 1
    finally:
        tool.cleanup()


if __name__ == '__main__':
    sys.exit(main())
