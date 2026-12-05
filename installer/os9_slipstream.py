#!/usr/bin/env python3
"""os9_slipstream.py - put a newer Mac OS 9 System Folder onto the Mac OS partition of the
Mac OS X Server 1.2 (Rhapsody 5.6) installer CD image, so that the CD's Mac OS side can start
New World Macs that its own Mac OS 9.0.4 cannot (for example the Power Mac G4 MDD).

It copies files only from the images you give it at run time; it contains no Apple data.

  python3 -I os9_slipstream.py --cd 'Mac OS X Server 1.2.toast' --os9 OS9General_0.dmg \
          --out MOSXS12-os922.toast

What it does (all on the --out copy; the input images are opened read-only):
  1. finds the CD's Mac OS partition (the Apple_HFS partition holding "Mac OS X Server Install");
  2. reads the Mac OS 9 source (UDIF .dmg, raw disk image or bare HFS/HFS+ volume image) and
     finds its blessed System Folder;
  3. builds a new HFS volume of exactly the same size: everything from the CD's Mac OS partition
     except its old System Folder, plus a System Folder made of the items in the profile;
     catalog IDs of the CD's own files and of the System Folder are kept (aliases and the
     Desktop database stay valid), the System Folder is blessed, Finder metadata and both forks
     are copied as they are;
  4. optionally adds Mac models to the installer's list of supported New World models
     (STR# 3000 in each "Install Mac OS X Server data"-type file, see --add-model);
  5. writes the new volume over that one partition, verifies it by reading it back and checks
     that every byte outside the partition is unchanged.
"""
import argparse
import fnmatch
import hashlib
import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import macvol      # noqa: E402
import hfswrite    # noqa: E402
import udif        # noqa: E402

# Default selection, relative to the source System Folder.  One entry per line:
#   name              file, or folder with everything in it
#   name:*            (glob patterns allowed in the last component)
#   dir name          the folder only, empty
#   !name             exclude (applies to the entries above it)
DEFAULT_PROFILE = """
# core: these four are required
System
System Resources
Finder
Mac OS ROM
# appearance and text
Appearance:Theme Files:Apple platinum
Fonts:Charcoal
Fonts:Chicago
Fonts:Geneva
Fonts:Monaco
Fonts:New York
Fonts:Helvetica
Fonts:Times
Fonts:Courier
Fonts:Palatino
Fonts:Symbol
Fonts:Gadget
Fonts:Textile
Fonts:Techno
Fonts:Capitals
Fonts:Sand
Text Encodings
# control panels useful while installing
Control Panels:Appearance
Control Panels:Date & Time
Control Panels:Extensions Manager
Control Panels:General Controls
Control Panels:Keyboard
Control Panels:Memory
Control Panels:Monitors
Control Panels:Mouse
Control Panels:Numbers
Control Panels:Sound
Control Panels:Startup Disk
Control Panels:Text
# extensions: drivers for the machine and the minimum the Finder and control panels use
# video: the MDD's Radeon 9000 Pro / GeForce4 MX and PCI Rage 128 cards start with the
# driver in their own ROM; these update it (ATI 2.4.4 covers Radeon and Rage 128)
Extensions:Apple CD/DVD Driver
Extensions:Multiprocessing
Extensions:Apple Monitor Plugins
Extensions:System Monitor Plugins
Extensions:ATI Driver Update
Extensions:NVIDIA Driver
Extensions:AppleScript
Extensions:Color Picker
Extensions:ColorSync Extension
Extensions:Contextual Menu Extension
Extensions: EM Extension
Extensions:SOMobjects™ for Mac OS
Extensions:Shared Library Manager
Extensions:Shared Library Manager PPC
Extensions:Text Encoding Converter
Extensions:USB Device Extension
Extensions:USB Software Locator
Extensions:HID Library
Extensions:Foreign File Access
Extensions:ISO 9660 File Access
# small items found in every System Folder
Apple Menu Items:Chooser
Apple Menu Items:Apple System Profiler
dir Preferences
dir Startup Items
dir Shutdown Items
dir Control Strip Modules
dir Contextual Menu Items
dir Scripting Additions
dir Launcher Items
dir Help
# outside the System Folder: Drive Setup 2.1 (2002) next to the CD's 2.0.1 (2000), for
# partitioning the target disk on newer machines
@ Applications (Mac OS 9):Utilities:Drive Setup ƒ => Utilities:Drive Setup 2.1
"""

REQUIRED = ['System', 'Finder', 'Mac OS ROM', 'System Resources']
DEFAULT_ADD_MODELS = ['PowerMac3,4', 'PowerMac3,5', 'PowerMac3,6']


def log(*a):
    print(*a, flush=True)


def find_volume_in_image(path, want):
    """Return (file, partition dict or None, volume) for the first HFS/HFS+ volume satisfying want(vol, root)."""
    f = open(path, 'rb')
    pm = macvol.partition_map(f)
    cands = [p for p in pm if p['type'] == 'Apple_HFS'] if pm else [None]
    for p in cands:
        off = p['start'] * 512 if p else 0
        try:
            v = macvol.open_volume(f, off)
            root = v.tree()
        except Exception:
            continue
        if want(v, root):
            return f, p, v, root
    raise SystemExit('no suitable HFS/HFS+ volume found in %s' % path)


def clone(node, parent):
    """Deep copy of a macvol.Node subtree with forks loaded."""
    n = macvol.Node(node.name, node.is_dir)
    for a in ('cnid', 'finfo', 'fxinfo', 'crdate', 'mddate', 'bkdate', 'flags'):
        setattr(n, a, getattr(node, a))
    n.parent = parent
    if node.is_dir:
        for k in sorted(node.children):
            n.children[k] = clone(node.children[k], n)
    else:
        n.data = node.read_data()
        n.rsrc = node.read_rsrc()
        n.data_len, n.rsrc_len = len(n.data), len(n.rsrc)
    return n


def parse_profile(text):
    inc, dirs, exc = [], [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or line.startswith('@'):
            continue
        if line.startswith('!'):
            exc.append(line[1:].strip())
        elif line.startswith('dir '):
            dirs.append(line[4:].strip())
        else:
            inc.append(line)
    return inc, dirs, exc


def lookup_glob(root, pattern):
    """Return list of nodes under root matching a ':'-separated path whose components may be globs."""
    parts = pattern.split(':')
    cur = [root]
    for comp in parts:
        nxt = []
        for c in cur:
            if not c.is_dir:
                continue
            for k, v in c.children.items():
                nm = k.decode('mac_roman')
                if fnmatch.fnmatchcase(nm.lower(), comp.lower()):
                    nxt.append(v)
        cur = nxt
    return cur


def select_system_folder(src_sf, profile_text):
    """Return a new Node tree (folder) holding the profile's selection from source System Folder."""
    inc, dirs, exc = parse_profile(profile_text)
    excluded = set()
    for pat in exc:
        for n in lookup_glob(src_sf, pat):
            for m in n.walk():
                excluded.add(id(m))
    chosen = {}   # id(node) -> node
    missing = []
    for pat in inc:
        hits = lookup_glob(src_sf, pat)
        if not hits:
            missing.append(pat)
        for n in hits:
            for m in n.walk():
                if id(m) not in excluded:
                    chosen[id(m)] = m
            p = n.parent
            while p is not None and p is not src_sf:
                chosen.setdefault(id(p), p)
                p = p.parent
    folder_only = set()
    for pat in dirs:
        hits = lookup_glob(src_sf, pat)
        if not hits:
            missing.append('dir ' + pat)
        for n in hits:
            if n.is_dir:
                chosen.setdefault(id(n), n)
                folder_only.add(id(n))
    new_sf = macvol.Node(src_sf.name, True)
    for a in ('finfo', 'fxinfo', 'crdate', 'mddate', 'bkdate'):
        setattr(new_sf, a, getattr(src_sf, a))

    def build(src, dst):
        for k in sorted(src.children):
            c = src.children[k]
            if id(c) not in chosen:
                continue
            n = macvol.Node(c.name, c.is_dir)
            for a in ('finfo', 'fxinfo', 'crdate', 'mddate', 'bkdate'):
                setattr(n, a, getattr(c, a))
            n.parent = dst
            if c.is_dir:
                n.flags = 0
                if id(c) not in folder_only or any(id(x) in chosen for x in c.children.values()):
                    build(c, n)
            else:
                n.flags = c.flags & 0x01
                if isinstance(c._vol, macvol.HFSPlusVolume):
                    n.flags |= 0x02        # HFS+ files always have thread records; keep file IDs resolvable
                else:
                    n.flags = c.flags & 0x83
                n.data = c.read_data()
                n.rsrc = c.read_rsrc()
                n.data_len, n.rsrc_len = len(n.data), len(n.rsrc)
            dst.children[n.name] = n
    build(src_sf, new_sf)
    return new_sf, missing


def patch_model_lists(root, models):
    """Add model names to STR# 3000 of the installer's data files; return list of (path, before, after)."""
    changes = []
    if not models:
        return changes
    for n in root.walk():
        if n.is_dir or n.creator != b'chsk' or n.type != b'data' or not n.rsrc:
            continue
        try:
            res = macvol.parse_resources(n.rsrc)
        except Exception:
            continue
        out = []
        changed = False
        for (t, rid, name, attrs, d) in res:
            if t == b'STR#' and rid == 3000:
                cnt, = struct.unpack_from('>H', d, 0)
                p = 2
                items = []
                for _ in range(cnt):
                    items.append(d[p + 1:p + 1 + d[p]])
                    p += 1 + d[p]
                if not any(i.startswith(b'PowerMac') or i.startswith(b'AAPL,') for i in items):
                    out.append((t, rid, name, attrs, d))
                    continue
                before = [i.decode('mac_roman') for i in items]
                for m in models:
                    mb = m.encode('mac_roman')
                    if mb not in items:
                        items.append(mb)
                        changed = True
                nd = struct.pack('>H', len(items)) + b''.join(bytes([len(i)]) + i for i in items)
                out.append((t, rid, name, attrs, nd))
                if changed:
                    changes.append((n.path(), before, [i.decode('mac_roman') for i in items]))
            else:
                out.append((t, rid, name, attrs, d))
        if changed:
            n.rsrc = macvol.build_resources(out, macvol.resource_map_attrs(n.rsrc))
            n.rsrc_len = len(n.rsrc)
    return changes


def hash_outside(path, start, length, chunk=1 << 20):
    h = hashlib.md5()
    with open(path, 'rb') as f:
        size = os.fstat(f.fileno()).st_size
        for a, b in ((0, start), (start + length, size)):
            f.seek(a)
            left = b - a
            while left > 0:
                d = f.read(min(chunk, left))
                if not d:
                    break
                h.update(d)
                left -= len(d)
    return h.hexdigest(), size


def tree_size(n):
    return sum(len(x.data or b'') + len(x.rsrc or b'') for x in n.walk() if not x.is_dir)


class SlipstreamError(Exception):
    pass


def parse_copies(text):
    """Profile lines '@ SOURCE PATH => CD PATH': copy an item from anywhere on the source volume
    to the CD volume (CD PATH is the full path of the new item; its parent must exist)."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('@'):
            src, _, dst = line[1:].partition('=>')
            out.append((src.strip(), dst.strip()))
    return out


def build(cd, os9, out, profile=None, models=None, partition=None, workdir=None, keep_source=False):
    """Copy CD image `cd` to `out` and replace its Mac OS partition's System Folder.

    Returns a dict describing the result.  Raises SlipstreamError (nothing is left at `out`
    on failure; the caller decides about the final name).  `os9` may be UDIF, raw disk or volume.
    """
    profile = DEFAULT_PROFILE if profile is None else profile
    models = DEFAULT_ADD_MODELS if models is None else models
    info = {}
    for p in (cd, os9):
        if not os.path.isfile(p):
            raise SlipstreamError('not found: %s' % p)

    # --- CD side ------------------------------------------------------------------------------
    cdf = open(cd, 'rb')
    pm = macvol.partition_map(cdf)
    if not pm:
        raise SlipstreamError('%s has no Apple partition map: not the Mac OS X Server CD image?' % cd)
    log('CD partition map:')
    for p in pm:
        log('  %2d %-22s %-24s start %8d size %8d' % (p['index'], p['type'], p['name'], p['start'], p['size']))
    part = None
    for p in pm:
        if partition and p['index'] != partition:
            continue
        if p['type'] != 'Apple_HFS':
            continue
        try:
            v = macvol.open_volume(cdf, p['start'] * 512)
            r = v.tree()
        except Exception:
            continue
        if isinstance(v, macvol.HFSVolume) and (partition or r.get('Mac OS X Server Install')):
            part, cdvol, cdroot = p, v, r
            break
    if part is None:
        raise SlipstreamError('could not find the CD\'s Mac OS partition (classic HFS with "Mac OS X Server Install")')
    pstart, psize = part['start'] * 512, part['size'] * 512
    old_sf = cdvol.nodes.get(cdvol.blessed)
    if old_sf is None or not old_sf.is_dir:
        raise SlipstreamError('CD volume has no blessed System Folder')
    log('CD Mac OS partition: #%d "%s", %d bytes at %d; volume "%s", %d x %d-byte blocks, %d free (%d bytes)'
        % (part['index'], part['name'], psize, pstart, cdvol.name.decode('mac_roman'), cdvol.nblocks,
           cdvol.blksz, cdvol.free, cdvol.free * cdvol.blksz))
    log('  blessed folder: %s (CNID %d), %d bytes of forks' % (old_sf.path(), old_sf.cnid,
        sum(x.data_len + x.rsrc_len for x in old_sf.walk() if not x.is_dir)))
    for nm in ('System', 'Finder', 'Mac OS ROM'):
        x = old_sf.get(nm)
        if x:
            log('  old %-11s %s' % (nm, macvol.vers_string(x.read_rsrc(), long=True)))
    info.update(partition=part['index'], pstart=pstart, psize=psize, free_before=cdvol.free * cdvol.blksz)

    # --- source side --------------------------------------------------------------------------
    tmpdir = None
    src_path = os9
    if udif.is_udif(os9):
        if workdir is None:
            tmpdir = workdir = tempfile.mkdtemp(prefix='os9slip-', dir=os.path.dirname(os.path.abspath(out)))
        os.makedirs(workdir, exist_ok=True)
        src_path = os.path.join(workdir, 'source.img')
        log('expanding UDIF image to %s ...' % src_path)
        try:
            udif.expand(os9, src_path)
        except Exception as e:
            raise SlipstreamError('could not expand %s: %s' % (os9, e))

    def has_sf(v, r):
        sf = v.nodes.get(v.blessed)
        return sf is not None and sf.is_dir and sf.get('Mac OS ROM') is not None and sf.get('System') is not None
    try:
        srcf, spart, svol, sroot = find_volume_in_image(src_path, has_sf)
    except SystemExit:
        raise SlipstreamError('%s: no HFS/HFS+ volume with a blessed System Folder containing "System" and '
                              '"Mac OS ROM" was found' % os9)
    src_sf = svol.nodes[svol.blessed]
    log('source volume: %s "%s" (%s), blessed folder "%s"' % (
        type(svol).__name__, (svol.name or b'?').decode('mac_roman'),
        ('partition #%d' % spart['index']) if spart else 'bare volume', src_sf.path()))
    for nm in ('System', 'Finder', 'Mac OS ROM'):
        x = src_sf.get(nm)
        log('  new %-11s %s' % (nm, macvol.vers_string(x.read_rsrc(), long=True)))
    rom = src_sf.get('Mac OS ROM').read_data()
    i, j = rom.find(b'<COMPATIBLE>'), rom.find(b'</COMPATIBLE>')
    if i >= 0 and j > i:
        log('  new Mac OS ROM <COMPATIBLE>: %s' % rom[i + 12:j].decode('latin-1').split())
    info.update(source_root=sroot, source_sf=src_sf, source_path=src_path)

    new_sf, missing = select_system_folder(src_sf, profile)
    for m in missing:
        log('  note: profile entry not found in source: %s' % m)
    for r in REQUIRED:
        if new_sf.get(r) is None:
            raise SlipstreamError('required item missing from the source System Folder: %s' % r)
    if hasattr(svol, 'bad_names') and svol.bad_names:
        log('  warning: names not representable in MacRoman: %r' % svol.bad_names)

    # --- merge ----------------------------------------------------------------------------------
    newroot = clone(cdroot, None)
    sf_name = old_sf.name
    del newroot.children[sf_name]
    new_sf.name = sf_name
    new_sf.parent = newroot
    new_sf.cnid = old_sf.cnid
    new_sf.finfo, new_sf.fxinfo = old_sf.finfo, old_sf.fxinfo
    newroot.children[sf_name] = new_sf
    added = [new_sf]
    for src, dst in parse_copies(profile):
        s_node = sroot.get(*src.split(':'))
        if s_node is None:
            log('  note: profile copy source not found: %s' % src)
            continue
        parts = dst.split(':')
        parent = newroot.get(*parts[:-1]) if len(parts) > 1 else newroot
        if parent is None or not parent.is_dir:
            raise SlipstreamError('profile copy destination folder not on the CD: %s' % ':'.join(parts[:-1]))
        nm = parts[-1].encode('mac_roman')
        if parent.get(nm) is not None:
            raise SlipstreamError('profile copy destination exists: %s' % dst)
        c = select_system_folder(s_node.parent, '\n'.join([s_node.name.decode('mac_roman').replace(':', '?')]))[0]
        c = c.children[s_node.name]
        c.name = nm
        c.parent = parent
        parent.children[nm] = c
        added.append(c)
        log('  copied "%s" from the source volume to "%s"' % (src, dst))
    next_cnid = max(cdvol.nxtcnid, max(n.cnid for n in newroot.walk() if n.cnid) + 1)
    for top in added:
        for n in top.walk():
            if n is new_sf:
                continue
            n.cnid = next_cnid
            next_cnid += 1
    for n in newroot.walk():
        if n is not newroot and not (1 <= len(n.name) <= 31):
            raise SlipstreamError('name too long for HFS: %r' % n.name)

    changes = patch_model_lists(newroot, models)
    for path, before, after in changes:
        log('model list patched in "%s": %s -> added %s' % (path, before, after[len(before):]))
    info['model_changes'] = changes

    # --- write -----------------------------------------------------------------------------------
    cdf.seek(pstart)
    bootblocks = cdf.read(1024)
    fi = list(cdvol.finder_info)
    fi[0] = new_sf.cnid
    m = cdvol.mdb
    clpsiz, = struct.unpack_from('>I', m, 0x18)
    vseq, wrcnt, xtclp, ctclp = struct.unpack_from('>HIII', m, 0x44)
    log('building HFS volume ...')
    try:
        image, st = hfswrite.write_volume(
            newroot, psize, name=cdvol.name, crdate=cdvol.crdate, mddate=cdvol.mddate + 1, bkdate=0,
            blksz=cdvol.blksz, attrib=cdvol.attrib, clpsiz=clpsiz, xtclp=None, ctclp=None,
            finder_info=tuple(fi), wrcnt=wrcnt + 1, vseq=vseq, bootblocks=bootblocks, next_cnid=next_cnid)
    except hfswrite.OutOfSpace as e:
        raise SlipstreamError('the selection does not fit in the CD\'s Mac OS partition: %s' % e)
    log('  %d files, %d folders, %d of %d blocks used, %d free (%d bytes)' % (
        st['files'], st['dirs'], st['used'], st['nblocks'], st['free'], st['free'] * st['blksz']))
    log('  new System Folder: %d items, %d bytes of forks' % (
        sum(1 for _ in new_sf.walk()) - 1, tree_size(new_sf)))
    info.update(stats=st, free_after=st['free'] * st['blksz'], new_sf=new_sf, sf_bytes=tree_size(new_sf))

    before_hash, cdsize = hash_outside(cd, pstart, psize)
    shutil.copyfile(cd, out)
    with open(out, 'r+b') as o:
        o.seek(pstart)
        o.write(image)

    # --- verify ----------------------------------------------------------------------------------
    after_hash, outsize = hash_outside(out, pstart, psize)
    if after_hash != before_hash or outsize != cdsize:
        raise SlipstreamError('BUG: bytes outside the Mac OS partition changed')
    vf = open(out, 'rb')
    vv = macvol.open_volume(vf, pstart)
    vr = vv.tree()
    errs = 0
    want = {n.path(): n for n in newroot.walk()}
    got = {n.path(): n for n in vr.walk()}
    if set(want) != set(got):
        log('verify: path sets differ')
        errs += 1
    for pth, w in want.items():
        g = got.get(pth)
        if g is None:
            continue
        if (w.cnid, w.finfo, w.fxinfo, w.crdate, w.mddate) != (g.cnid, g.finfo, g.fxinfo, g.crdate, g.mddate):
            errs += 1
            log('verify: metadata differs: %s' % pth)
        if not w.is_dir and (w.data != g.read_data() or w.rsrc != g.read_rsrc()):
            errs += 1
            log('verify: forks differ: %s' % pth)
    if vv.blessed != new_sf.cnid or vv.nodes[vv.blessed].path() != new_sf.path():
        errs += 1
        log('verify: blessed folder wrong')
    vf.close()
    if errs:
        raise SlipstreamError('verification of the new Mac OS partition failed (%d problems)' % errs)
    msg = ('verified: %d items read back identical, blessed folder CNID %d, bytes outside partition #%d '
           'unchanged (md5 %s)' % (len(want), vv.blessed, part['index'], after_hash))
    log(msg)
    info.update(verify=msg, items=len(want))
    if tmpdir and not keep_source:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--cd', required=True, help='Mac OS X Server 1.2 CD image (read only)')
    ap.add_argument('--os9', required=True, help='Mac OS 9 source: UDIF .dmg, raw disk image or HFS/HFS+ volume image (read only)')
    ap.add_argument('--out', required=True, help='output CD image (created; must not exist unless --force)')
    ap.add_argument('--profile', help='file with the System Folder selection (default: built-in list)')
    ap.add_argument('--print-profile', action='store_true', help='print the built-in profile and exit')
    ap.add_argument('--add-model', action='append', default=None,
                    help='model name to add to the installer\'s supported-model list (repeatable; default: %s)'
                         % ' '.join(DEFAULT_ADD_MODELS))
    ap.add_argument('--no-model-patch', action='store_true', help='leave the installer\'s model list alone')
    ap.add_argument('--partition', type=int, help='index of the CD\'s Mac OS partition (default: found automatically)')
    ap.add_argument('--force', action='store_true', help='overwrite --out if it exists')
    ap.add_argument('--workdir', help='directory for the expanded .dmg (default: a temporary directory next to --out)')
    a = ap.parse_args()
    if a.print_profile:
        print(DEFAULT_PROFILE.strip())
        return
    profile = open(a.profile, encoding='utf-8').read() if a.profile else DEFAULT_PROFILE
    models = [] if a.no_model_patch else (a.add_model or DEFAULT_ADD_MODELS)
    if os.path.abspath(a.out) in (os.path.abspath(a.cd), os.path.abspath(a.os9)):
        raise SystemExit('--out must be a new file')
    if os.path.exists(a.out) and not a.force:
        raise SystemExit('%s exists (use --force)' % a.out)
    tmp_out = a.out + '.partial'
    try:
        build(a.cd, a.os9, tmp_out, profile, models, a.partition, a.workdir)
    except SlipstreamError as e:
        if os.path.exists(tmp_out):
            os.remove(tmp_out)
        raise SystemExit('error: %s' % e)
    os.replace(tmp_out, a.out)
    log('wrote %s' % a.out)


if __name__ == '__main__':
    main()
