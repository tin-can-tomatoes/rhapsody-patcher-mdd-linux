"""Write a complete classic HFS volume image from a tree of macvol.Node objects.

Pure Python 3.  Every fork is written contiguously (one extent per fork), so the
extents overflow file is empty.  The catalog B*-tree is built with proper index
levels.  Catalog node IDs (CNIDs) given on the input nodes are preserved, which
keeps aliases, the Desktop database and the blessed folder of an existing volume
valid for the files that are carried over.

The catalog sort order table below is taken from machfs 1.3
(https://github.com/elliotnunn/machfs, MIT licence, (c) Elliot Nunn); it was
checked against the key order of the installer CD's own catalog (329 keys,
including accented names) before use.  That table (_ORDER) is used under
machfs's licence:

    MIT License

    Copyright (c) 2018 Elliot Nunn

    Permission is hereby granted, free of charge, to any person obtaining a
    copy of this software and associated documentation files (the
    "Software"), to deal in the Software without restriction, including
    without limitation the rights to use, copy, modify, merge, publish,
    distribute, sublicense, and/or sell copies of the Software, and to permit
    persons to whom the Software is furnished to do so, subject to the
    following conditions:

    The above copyright notice and this permission notice shall be included
    in all copies or substantial portions of the Software.

    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS
    OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
    MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN
    NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM,
    DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
    OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE
    USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
import struct

_ORDER = [
    0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e, 0x0f,
    0x10, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19, 0x1a, 0x1b, 0x1c, 0x1d, 0x1e, 0x1f,
    0x20, 0x22, 0x23, 0x28, 0x29, 0x2a, 0x2b, 0x2c, 0x2f, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36,
    0x37, 0x38, 0x39, 0x3a, 0x3b, 0x3c, 0x3d, 0x3e, 0x3f, 0x40, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46,
    0x47, 0x48, 0x58, 0x5a, 0x5e, 0x60, 0x67, 0x69, 0x6b, 0x6d, 0x73, 0x75, 0x77, 0x79, 0x7b, 0x7f,
    0x8d, 0x8f, 0x91, 0x93, 0x96, 0x98, 0x9f, 0xa1, 0xa3, 0xa5, 0xa8, 0xaa, 0xab, 0xac, 0xad, 0xae,
    0x54, 0x48, 0x58, 0x5a, 0x5e, 0x60, 0x67, 0x69, 0x6b, 0x6d, 0x73, 0x75, 0x77, 0x79, 0x7b, 0x7f,
    0x8d, 0x8f, 0x91, 0x93, 0x96, 0x98, 0x9f, 0xa1, 0xa3, 0xa5, 0xa8, 0xaf, 0xb0, 0xb1, 0xb2, 0xb3,
    0x4c, 0x50, 0x5c, 0x62, 0x7d, 0x81, 0x9a, 0x55, 0x4a, 0x56, 0x4c, 0x4e, 0x50, 0x5c, 0x62, 0x64,
    0x65, 0x66, 0x6f, 0x70, 0x71, 0x72, 0x7d, 0x89, 0x8a, 0x8b, 0x81, 0x83, 0x9c, 0x9d, 0x9e, 0x9a,
    0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9, 0xba, 0x95, 0xbb, 0xbc, 0xbd, 0xbe, 0xbf, 0xc0, 0x52, 0x85,
    0xc1, 0xc2, 0xc3, 0xc4, 0xc5, 0xc6, 0xc7, 0xc8, 0xc9, 0xca, 0xcb, 0x57, 0x8c, 0xcc, 0x52, 0x85,
    0xcd, 0xce, 0xcf, 0xd0, 0xd1, 0xd2, 0xd3, 0x26, 0x27, 0xd4, 0x20, 0x4a, 0x4e, 0x83, 0x87, 0x87,
    0xd5, 0xd6, 0x24, 0x25, 0x2d, 0x2e, 0xd7, 0xd8, 0xa7, 0xd9, 0xda, 0xdb, 0xdc, 0xdd, 0xde, 0xdf,
    0xe0, 0xe1, 0xe2, 0xe3, 0xe4, 0xe5, 0xe6, 0xe7, 0xe8, 0xe9, 0xea, 0xeb, 0xec, 0xed, 0xee, 0xef,
    0xf0, 0xf1, 0xf2, 0xf3, 0xf4, 0xf5, 0xf6, 0xf7, 0xf8, 0xf9, 0xfa, 0xfb, 0xfc, 0xfd, 0xfe, 0xff,
]

NODE = 512


class OutOfSpace(Exception):
    pass


def sort_key(parent, name):
    return (parent, bytes(_ORDER[c] for c in name))


def _pstr(b, width):
    return (bytes([len(b)]) + b).ljust(width, b'\0')


def _build_btree(records, max_key_len, nodes_total, is_catalog):
    """records: sorted list of (keybytes_without_len, databytes).  Returns file bytes."""
    # leaf nodes
    leaves = []
    cur = []
    cur_size = 0
    for k, d in records:
        kb = bytes([len(k)]) + k
        if len(kb) % 2:
            kb += b'\0'
        rec = kb + d
        if len(rec) % 2:
            rec += b'\0'
        if cur and 14 + cur_size + len(rec) + 2 * (len(cur) + 2) > NODE:
            leaves.append(cur)
            cur, cur_size = [], 0
        cur.append((k, rec))
        cur_size += len(rec)
    if cur:
        leaves.append(cur)

    levels = [leaves]   # each level: list of nodes, node = list of (firstkey, recbytes)
    while len(levels[-1]) > 1:
        below = levels[-1]
        idx_nodes = []
        cur = []
        cur_size = 0
        for _ in below:
            pass
        levels.append(None)
        levels[-1] = []
        # node numbers are assigned later; store placeholders (index of child in level below)
        for ci, child in enumerate(below):
            k = child[0][0]
            if is_catalog:
                # HFS catalog index keys are always max length (37) with the name zero padded
                kb = bytes([max_key_len]) + (k[:5] + _pstr(k[6:6 + k[5]], 32))[:max_key_len]
            else:
                kb = bytes([max_key_len]) + k.ljust(max_key_len, b'\0')
            if len(kb) % 2:
                kb += b'\0'
            rec = (kb, ci)
            reclen = len(kb) + 4
            if cur and 14 + cur_size + reclen + 2 * (len(cur) + 2) > NODE:
                levels[-1].append(cur)
                cur, cur_size = [], 0
            cur.append((k, rec))
            cur_size += reclen
        if cur:
            levels[-1].append(cur)

    # assign node numbers: header = 0, then leaves, then index levels bottom-up
    numbers = []
    n = 1
    for lvl in levels:
        numbers.append(list(range(n, n + len(lvl))))
        n += len(lvl)
    used = n
    if records == []:
        used = 1
        levels = []
        numbers = []
    if used > nodes_total:
        raise OutOfSpace('B-tree needs %d nodes, only %d allocated' % (used, nodes_total))
    if nodes_total > (NODE - 256) * 8 + 0:
        pass
    out = bytearray(nodes_total * NODE)

    def put_node(num, flink, blink, kind, height, recs):
        nd = bytearray(NODE)
        struct.pack_into('>IIbBH', nd, 0, flink, blink, kind, height, len(recs))
        off = 14
        offs = []
        for r in recs:
            offs.append(off)
            nd[off:off + len(r)] = r
            off += len(r)
        offs.append(off)
        assert off <= NODE - 2 * len(offs)
        for i, o in enumerate(offs):
            struct.pack_into('>H', nd, NODE - 2 * (i + 1), o)
        out[num * NODE:(num + 1) * NODE] = nd

    for li, lvl in enumerate(levels):
        nums = numbers[li]
        for i, node in enumerate(lvl):
            flink = nums[i + 1] if i + 1 < len(nums) else 0
            blink = nums[i - 1] if i > 0 else 0
            if li == 0:
                recs = [r for _, r in node]
                put_node(nums[i], flink, blink, -1, 1, recs)
            else:
                recs = [kb + struct.pack('>I', numbers[li - 1][ci]) for _, (kb, ci) in node]
                put_node(nums[i], flink, blink, 0, li + 1, recs)

    depth = len(levels)
    root = numbers[-1][0] if levels else 0
    first_leaf = numbers[0][0] if levels else 0
    last_leaf = numbers[0][-1] if levels else 0
    hdr = struct.pack('>HIIIIHHII', depth, root, len(records), first_leaf, last_leaf,
                      NODE, max_key_len, nodes_total, nodes_total - used) + bytes(76)
    user = bytes(128)
    maplen = NODE - 14 - len(hdr) - len(user) - 2 * 4
    if nodes_total > maplen * 8:
        raise OutOfSpace('B-tree too large for a single map record')
    bm = bytearray(maplen)
    for i in range(used):
        bm[i // 8] |= 0x80 >> (i % 8)
    put_node(0, 0, 0, 1, 0, [hdr, user, bytes(bm)])
    return bytes(out)


def write_volume(root, size, *, name, crdate, mddate, bkdate=0, blksz=1536, attrib=0x0100,
                 clpsiz=None, xtclp=None, ctclp=None, finder_info=(0,) * 8, wrcnt=0, vseq=0,
                 bootblocks=bytes(1024), next_cnid=16, catalog_slack=1.25):
    """Return the bytes of an HFS volume of exactly `size` bytes.

    root: macvol.Node (is_dir) whose descendants have .cnid set (root itself must have cnid 2).
    Every file node must have .data and .rsrc loaded (bytes) or be loadable via read_data/read_rsrc.
    """
    if size % 512:
        raise ValueError('size must be a multiple of 512')
    total_sectors = size // 512
    # bitmap and allocation area geometry
    nbm = 0
    while True:
        alblst = 3 + nbm
        nblocks = (size - alblst * 512 - 1024) // blksz
        if nblocks > 65535:
            raise ValueError('allocation block size too small for this volume size')
        if (nblocks + 4095) // 4096 <= nbm:
            break
        nbm += 1
    clpsiz = clpsiz or blksz * 4
    # gather nodes
    nodes = []
    for n in root.walk():
        nodes.append(n)
    cnids = set()
    for n in nodes:
        if n.cnid in cnids or n.cnid < 2 or (n.cnid < 16 and n.cnid != 2):
            raise ValueError('bad or duplicate CNID %d at %s' % (n.cnid, n.path()))
        cnids.add(n.cnid)
    for n in nodes:
        if n is not root and not (1 <= len(n.name) <= 31) or b':' in n.name:
            raise ValueError('name not valid for HFS: %r' % n.name)

    alloc = bytearray(nblocks * blksz)
    used = 0

    def take(nbytes):
        nonlocal used
        cnt = (nbytes + blksz - 1) // blksz
        if used + cnt > nblocks:
            raise OutOfSpace('volume full: need %d more allocation blocks' % (used + cnt - nblocks))
        st = used
        used += cnt
        return st, cnt

    # extents overflow file: header node only
    xt_nodes = max(blksz // NODE, 1) * 1
    xt_nodes = ((4 * NODE + blksz - 1) // blksz) * blksz // NODE
    xt_bytes = _build_btree([], 7, xt_nodes, False)
    xt_st, xt_cnt = take(len(xt_bytes))
    alloc[xt_st * blksz:xt_st * blksz + len(xt_bytes)] = xt_bytes

    # estimate catalog size and reserve space for it
    est = 0
    for n in nodes:
        est += 8 + len(n.name) + (70 if n.is_dir else 102)
        if n.is_dir or (n.flags & 2):
            est += 8 + 46
    est_nodes = int(est / (NODE - 40) * catalog_slack) + 8
    ct_nodes = ((est_nodes * NODE + blksz - 1) // blksz) * blksz // NODE
    ct_st, ct_cnt = take(ct_nodes * NODE)

    # write forks
    ext = {}
    for n in nodes:
        if n.is_dir:
            continue
        d = n.read_data()
        r = n.read_rsrc()
        if d:
            st, cnt = take(len(d))
            alloc[st * blksz:st * blksz + len(d)] = d
            ext[(n.cnid, 0)] = (st, cnt, len(d))
        else:
            ext[(n.cnid, 0)] = (0, 0, 0)
        if r:
            st, cnt = take(len(r))
            alloc[st * blksz:st * blksz + len(r)] = r
            ext[(n.cnid, 1)] = (st, cnt, len(r))
        else:
            ext[(n.cnid, 1)] = (0, 0, 0)

    # catalog records
    recs = []
    nfiles = ndirs = 0
    for n in nodes:
        parent = n.parent.cnid if n.parent is not None else 1
        nm = n.name if n is not root else name
        key = struct.pack('>BI', 0, parent) + bytes([len(nm)]) + nm
        if n.is_dir:
            if n is not root:
                ndirs += 1
            val = struct.pack('>BBHHIIII', 1, 0, n.flags & 0xFFFF, len(n.children), n.cnid,
                              n.crdate, n.mddate, n.bkdate) + n.finfo + n.fxinfo + bytes(16)
            recs.append((sort_key(parent, nm), key, val))
            tkey = struct.pack('>BI', 0, n.cnid) + b'\0'
            tval = struct.pack('>BB8sI', 3, 0, bytes(8), parent) + _pstr(nm, 32)
            recs.append((sort_key(n.cnid, b''), tkey, tval))
        else:
            nfiles += 1
            ds, dc, dl = ext[(n.cnid, 0)]
            rs, rc, rl = ext[(n.cnid, 1)]
            flags = n.flags & 0x83
            val = struct.pack('>BBBB', 2, 0, flags, 0) + n.finfo + struct.pack(
                '>IHIIHIIIII', n.cnid, 0, dl, dc * blksz, 0, rl, rc * blksz,   # filStBlk/filRStBlk unused: 0
                n.crdate, n.mddate, n.bkdate) + n.fxinfo + struct.pack(
                '>H6H6HI', 0, ds, dc, 0, 0, 0, 0, rs, rc, 0, 0, 0, 0, 0)
            assert len(val) == 102, len(val)
            recs.append((sort_key(parent, nm), key, val))
            if flags & 2:
                tkey = struct.pack('>BI', 0, n.cnid) + b'\0'
                tval = struct.pack('>BB8sI', 4, 0, bytes(8), parent) + _pstr(nm, 32)
                recs.append((sort_key(n.cnid, b''), tkey, tval))
    recs.sort(key=lambda r: r[0])
    for a, b in zip(recs, recs[1:]):
        if a[0] == b[0]:
            raise ValueError('duplicate catalog key %r' % (b[1],))
    ct_bytes = _build_btree([(k, v) for _, k, v in recs], 37, ct_nodes, True)
    alloc[ct_st * blksz:ct_st * blksz + len(ct_bytes)] = ct_bytes

    # bitmap
    bitmap = bytearray(nbm * 512)
    for i in range(used):
        bitmap[i // 8] |= 0x80 >> (i % 8)

    maxcnid = max(cnids)
    nxt = max(next_cnid, maxcnid + 1)
    nmfls = sum(1 for c in root.children.values() if not c.is_dir)
    nmrtdirs = sum(1 for c in root.children.values() if c.is_dir)
    mdb = bytearray(512)
    struct.pack_into('>2sIIHHHHHIIHIH', mdb, 0, b'BD', crdate, mddate, attrib, nmfls, 3, used,
                     nblocks, blksz, clpsiz, alblst, nxt, nblocks - used)
    mdb[0x24:0x24 + 28] = _pstr(name, 28)
    struct.pack_into('>IHIIIHII', mdb, 0x40, bkdate, vseq, wrcnt, xtclp or len(xt_bytes),
                     ctclp or ct_nodes * NODE, nmrtdirs, nfiles, ndirs)
    struct.pack_into('>8I', mdb, 0x5C, *finder_info)
    struct.pack_into('>I6H', mdb, 0x82, len(xt_bytes), xt_st, xt_cnt, 0, 0, 0, 0)
    struct.pack_into('>I6H', mdb, 0x92, ct_nodes * NODE, ct_st, ct_cnt, 0, 0, 0, 0)

    out = bytearray(size)
    out[0:1024] = bootblocks[:1024].ljust(1024, b'\0')
    out[1024:1536] = mdb
    out[1536:1536 + len(bitmap)] = bitmap
    out[alblst * 512:alblst * 512 + len(alloc)] = alloc
    out[size - 1024:size - 512] = mdb
    stats = dict(nblocks=nblocks, used=used, free=nblocks - used, blksz=blksz, files=nfiles,
                 dirs=ndirs, catalog_nodes=ct_nodes, next_cnid=nxt, alblst=alblst)
    return bytes(out), stats
