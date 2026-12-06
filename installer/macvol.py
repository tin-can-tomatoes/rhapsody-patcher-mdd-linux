"""Read-only readers for classic HFS and HFS+ volumes, plus a resource fork parser.

Pure Python 3, no dependencies.  Every file and folder is returned as a Node with
all the Mac metadata the Finder and the boot process care about:
data fork, resource fork, FInfo/FXInfo (type, creator, Finder flags, location,
extended flags), DInfo/DXInfo for folders, creation/modification/backup dates.

Untrusted input: these readers only parse; nothing found in a volume is executed.
"""
import struct
import unicodedata

HFS_EPOCH_TO_UNIX = 2082844800


class Node:
    __slots__ = ('name', 'is_dir', 'cnid', 'parent', 'children', 'data', 'rsrc',
                 'finfo', 'fxinfo', 'crdate', 'mddate', 'bkdate', 'flags',
                 'data_len', 'rsrc_len', '_vol', '_dext', '_rext')

    def __init__(self, name, is_dir):
        self.name = name            # bytes, MacRoman, as HFS stores it
        self.is_dir = is_dir
        self.cnid = 0
        self.parent = None
        self.children = {} if is_dir else None
        self.finfo = bytes(16)      # FInfo (file) or DInfo (folder)
        self.fxinfo = bytes(16)     # FXInfo (file) or DXInfo (folder)
        self.crdate = self.mddate = self.bkdate = 0
        self.flags = 0              # catalog record flags (bit 0 = locked)
        self.data_len = self.rsrc_len = 0
        self._vol = None
        self._dext = self._rext = None
        self.data = None
        self.rsrc = None

    # lazy fork loading
    def read_data(self):
        if self.data is None:
            self.data = self._vol._fork(self.cnid, 0x00, self.data_len, self._dext) if self.data_len else b''
        return self.data

    def read_rsrc(self):
        if self.rsrc is None:
            self.rsrc = self._vol._fork(self.cnid, 0xFF, self.rsrc_len, self._rext) if self.rsrc_len else b''
        return self.rsrc

    @property
    def type(self):
        return self.finfo[0:4]

    @property
    def creator(self):
        return self.finfo[4:8]

    @property
    def fdflags(self):
        return struct.unpack('>H', self.finfo[8:10])[0]

    def path(self):
        parts = []
        n = self
        while n.parent is not None:
            parts.append(n.name.decode('mac_roman'))
            n = n.parent
        return ':'.join(reversed(parts))

    def walk(self):
        yield self
        if self.is_dir:
            for k in sorted(self.children, key=lambda b: b.lower()):
                yield from self.children[k].walk()

    def get(self, *names):
        n = self
        for nm in names:
            if isinstance(nm, str):
                nm = nm.encode('mac_roman')
            hit = None
            for k, v in n.children.items():
                if k.lower() == nm.lower():
                    hit = v
                    break
            if hit is None:
                return None
            n = hit
        return n


def _btree_leaf_records(fork):
    """Yield raw leaf records of a B*-tree (works for HFS and HFS+)."""
    first_leaf, = struct.unpack_from('>I', fork, 14 + 10)
    node_size, = struct.unpack_from('>H', fork, 14 + 18)
    if node_size == 0:
        node_size = 512
    n = first_leaf
    seen = set()
    while n and n not in seen:
        seen.add(n)
        nd = fork[n * node_size:(n + 1) * node_size]
        flink, blink, kind, height, nrec = struct.unpack_from('>IIbBH', nd, 0)
        if kind != -1:
            raise ValueError('B-tree leaf chain hits a non-leaf node')
        offs = [struct.unpack_from('>H', nd, node_size - 2 * (i + 1))[0] for i in range(nrec + 1)]
        for i in range(nrec):
            yield nd[offs[i]:offs[i + 1]]
        n = flink


class _VolBase:
    def __init__(self, img, offset):
        self.img = img          # file object (opened 'rb'), random access
        self.off = offset       # byte offset of the volume (its block 0)

    def rd(self, pos, n):
        self.img.seek(self.off + pos)
        b = self.img.read(n)
        if len(b) != n:
            raise ValueError('short read')
        return b

    def tree(self):
        """Return root Node with children populated (forks loaded lazily)."""
        nodes = {}
        pending = []
        for parent, name, node in self._catalog():
            nodes[node.cnid] = node
            pending.append((parent, name, node))
        root = nodes[2]
        root.parent = None
        for parent, name, node in pending:
            if node.cnid == 2:
                continue
            p = nodes.get(parent)
            if p is None:
                continue
            node.parent = p
            p.children[name] = node
        self.root = root
        self.nodes = nodes
        return root

    def _extents(self, cnid, ftype, size, first):
        """The fork's extents [(start block, block count), ...], overflow extents included."""
        exts = [e for e in first if e[1]]
        have = sum(c for s, c in exts)
        need = (size + self.blksz - 1) // self.blksz
        while have < need:
            more = self.ovfl.get((ftype, cnid, have))
            if not more:
                raise ValueError('missing overflow extents for cnid %d' % cnid)
            for e in more:
                if e[1]:
                    exts.append(e)
                    have += e[1]
        return exts

    def data_fork_offset(self, node, pos):
        """Byte offset, in the image file, of byte `pos` of node's data fork (for in-place edits)."""
        if not 0 <= pos < node.data_len:
            raise ValueError('offset %d outside the data fork (%d bytes)' % (pos, node.data_len))
        blk, within = divmod(pos, self.blksz)
        for s, c in self._extents(node.cnid, 0x00, node.data_len, node._dext):
            if blk < c:
                return self.off + self.alloc_off + (s + blk) * self.blksz + within
            blk -= c
        raise ValueError('offset %d not covered by the extents of cnid %d' % (pos, node.cnid))

    def _fork(self, cnid, ftype, size, first):
        exts = self._extents(cnid, ftype, size, first)
        out = bytearray()
        for s, c in exts:
            out += self.rd(self.alloc_off + s * self.blksz, c * self.blksz)
            if len(out) >= size:
                break
        return bytes(out[:size])


class HFSVolume(_VolBase):
    """Classic HFS ('BD') volume."""

    def __init__(self, img, offset):
        super().__init__(img, offset)
        m = self.rd(1024, 512)
        if m[:2] != b'BD':
            raise ValueError('not an HFS volume')
        self.mdb = m
        (self.crdate, self.mddate, self.attrib, self.nmfls, self.vbmst, _alloc,
         self.nblocks, self.blksz, _clp, self.alblst, self.nxtcnid, self.free) = \
            struct.unpack_from('>IIHHHHHIIHIH', m, 2)
        self.name = m[37:37 + m[36]]
        self.finder_info = struct.unpack_from('>8I', m, 0x5C)
        self.embed_sig = m[0x7C:0x7E]
        self.embed_ext = struct.unpack_from('>HH', m, 0x7E)
        self.alloc_off = self.alblst * 512
        self.size_bytes = None
        xtsize, = struct.unpack_from('>I', m, 0x82)
        xtext = self._ext3(m[0x86:0x92])
        ctsize, = struct.unpack_from('>I', m, 0x92)
        ctext = self._ext3(m[0x96:0xA2])
        self.ovfl = {}
        xt = self._fork_raw(xtext, xtsize)
        for rec in _btree_leaf_records(xt):
            kl = rec[0]
            if kl < 7:
                continue
            ftype, fnum, fabn = struct.unpack_from('>BIH', rec, 1)
            self.ovfl[(ftype, fnum, fabn)] = self._ext3(rec[8:20])
        self.ovfl_ct = [v for (t, f, a), v in self.ovfl.items() if f == 4]
        self.ctsize, self.ctext = ctsize, ctext

    @staticmethod
    def _ext3(b):
        v = struct.unpack('>6H', b)
        return [(v[0], v[1]), (v[2], v[3]), (v[4], v[5])]

    def _fork_raw(self, exts, size):
        out = bytearray()
        for s, c in exts:
            if c:
                out += self.rd(self.alloc_off + s * self.blksz, c * self.blksz)
        return bytes(out[:size])

    def _catalog(self):
        ct = self._fork(4, 0, self.ctsize, self.ctext)
        for rec in _btree_leaf_records(ct):
            kl = rec[0]
            if kl == 0:
                continue
            parent, = struct.unpack_from('>I', rec, 2)
            nl = rec[6]
            name = rec[7:7 + nl]
            d = 1 + kl
            if d % 2:
                d += 1
            v = rec[d:]
            t = v[0]
            if t == 1:
                n = Node(name, True)
                n.flags, _val, n.cnid, n.crdate, n.mddate, n.bkdate = struct.unpack_from('>HHIIII', v, 2)
                n.finfo = v[22:38]
                n.fxinfo = v[38:54]
            elif t == 2:
                n = Node(name, False)
                n.flags = v[2]
                n.finfo = v[4:20]
                n.cnid, = struct.unpack_from('>I', v, 20)
                n.data_len, = struct.unpack_from('>I', v, 26)
                n.rsrc_len, = struct.unpack_from('>I', v, 36)
                n.crdate, n.mddate, n.bkdate = struct.unpack_from('>III', v, 44)
                n.fxinfo = v[56:72]
                n._dext = self._ext3(v[74:86])
                n._rext = self._ext3(v[86:98])
            else:
                continue
            n._vol = self
            yield parent, name, n

    @property
    def blessed(self):
        return self.finder_info[0]


class HFSPlusVolume(_VolBase):
    """HFS+ ('H+') volume (pass the offset of the H+ volume itself, not of a wrapper)."""

    def __init__(self, img, offset):
        super().__init__(img, offset)
        h = self.rd(1024, 512)
        if h[:2] not in (b'H+', b'HX'):
            raise ValueError('not an HFS+ volume')
        self.hdr = h
        self.blksz, self.nblocks, self.free = struct.unpack_from('>III', h, 0x28)
        self.crdate, self.mddate = struct.unpack_from('>II', h, 0x10)
        self.finder_info = struct.unpack_from('>8I', h, 0x50)
        self.alloc_off = 0
        self.ovfl = {}
        xt = self._forkdata(h[0xC0:0xC0 + 80], 3)
        for rec in _btree_leaf_records(xt):
            kl, = struct.unpack_from('>H', rec, 0)
            if kl < 10:
                continue
            ftype, fid, start = struct.unpack_from('>BxII', rec, 2)
            self.ovfl[(ftype, fid, start)] = self._ext8(rec[2 + kl:2 + kl + 64])
        self.ctfork = h[0x110:0x110 + 80]
        self.name = None

    @staticmethod
    def _ext8(b):
        v = struct.unpack('>16I', b)
        return [(v[i], v[i + 1]) for i in range(0, 16, 2)]

    def _forkdata(self, fd, cnid, ftype=0):
        size, = struct.unpack_from('>Q', fd, 0)
        return self._fork(cnid, ftype, size, self._ext8(fd[16:80]))

    @staticmethod
    def _uniname(rec, off):
        n, = struct.unpack_from('>H', rec, off)
        s = rec[off + 2:off + 2 + 2 * n].decode('utf-16-be')
        s = unicodedata.normalize('NFC', s)
        return s

    def _catalog(self):
        ct = self._forkdata(self.ctfork, 4)
        self.bad_names = []
        for rec in _btree_leaf_records(ct):
            kl, = struct.unpack_from('>H', rec, 0)
            parent, = struct.unpack_from('>I', rec, 2)
            uname = self._uniname(rec, 6)
            v = rec[2 + kl:]
            t, = struct.unpack_from('>h', v, 0)
            try:
                name = uname.encode('mac_roman')
            except UnicodeEncodeError:
                name = uname.encode('mac_roman', 'replace')
                self.bad_names.append(uname)
            if t == 1:
                n = Node(name, True)
                n.flags, _val, n.cnid = struct.unpack_from('>HII', v, 2)
                n.crdate, n.mddate = struct.unpack_from('>II', v, 12)
                n.bkdate, = struct.unpack_from('>I', v, 28)
                n.finfo = v[48:64]
                n.fxinfo = v[64:80]
            elif t == 2:
                n = Node(name, False)
                n.flags, = struct.unpack_from('>H', v, 2)
                n.cnid, = struct.unpack_from('>I', v, 8)
                n.crdate, n.mddate = struct.unpack_from('>II', v, 12)
                n.bkdate, = struct.unpack_from('>I', v, 28)
                n.finfo = v[48:64]
                n.fxinfo = v[64:80]
                n.data_len, = struct.unpack_from('>Q', v, 88)
                n._dext = self._ext8(v[88 + 16:88 + 80])
                n.rsrc_len, = struct.unpack_from('>Q', v, 168)
                n._rext = self._ext8(v[168 + 16:168 + 80])
            else:
                if t == 3 and parent == 1:
                    pass
                continue
            if n.cnid == 2:
                self.name = name
            n._vol = self
            yield parent, name, n

    @property
    def blessed(self):
        return self.finder_info[0]


def open_volume(img, offset):
    """Open the HFS or HFS+ volume at byte offset; an HFS wrapper is unwrapped to its HFS+ volume."""
    img.seek(offset + 1024)
    sig = img.read(2)
    if sig == b'BD':
        v = HFSVolume(img, offset)
        if v.embed_sig == b'H+':
            start, count = v.embed_ext
            return HFSPlusVolume(img, offset + v.alloc_off + start * v.blksz)
        return v
    if sig in (b'H+', b'HX'):
        return HFSPlusVolume(img, offset)
    raise ValueError('no HFS/HFS+ signature at offset %d' % offset)


def partition_map(img):
    """Return list of Apple partition map entries as dicts (offsets in 512-byte blocks)."""
    img.seek(0)
    b0 = img.read(512)
    out = []
    if b0[:2] != b'ER':
        return out
    img.seek(512)
    first = img.read(512)
    if first[:2] != b'PM':
        return out
    count, = struct.unpack_from('>I', first, 4)
    for i in range(1, count + 1):
        img.seek(512 * i)
        e = img.read(512)
        if e[:2] != b'PM':
            break
        start, size = struct.unpack_from('>II', e, 8)
        out.append(dict(index=i, start=start, size=size,
                        name=e[16:48].split(b'\0')[0].decode('mac_roman'),
                        type=e[48:80].split(b'\0')[0].decode('mac_roman'),
                        status=struct.unpack_from('>I', e, 88)[0], raw=e))
    return out


def parse_resources(rsrc):
    """Parse a resource fork; return list of (type, id, name, attrs, data)."""
    if len(rsrc) < 16:
        return []
    doff, moff, dlen, mlen = struct.unpack_from('>IIII', rsrc, 0)
    m = rsrc[moff:moff + mlen]
    tl_off, nl_off = struct.unpack_from('>HH', m, 24)
    ntypes = struct.unpack_from('>H', m, tl_off)[0] + 1
    out = []
    for i in range(ntypes):
        rtype, cnt, ref = struct.unpack_from('>4sHH', m, tl_off + 2 + 8 * i)
        for j in range(cnt + 1):
            rid, noff, attr_off = struct.unpack_from('>hHI', m, tl_off + ref + 12 * j)
            attrs = attr_off >> 24
            off = attr_off & 0xFFFFFF
            ln, = struct.unpack_from('>I', rsrc, doff + off)
            data = rsrc[doff + off + 4:doff + off + 4 + ln]
            name = None
            if noff != 0xFFFF:
                p = nl_off + noff
                name = m[p + 1:p + 1 + m[p]]
            out.append((rtype, rid, name, attrs, data))
    return out


def vers_string(rsrc, long=False):
    """Return the short (or short + long) version string of 'vers' 1 (or 2) in a resource fork, or None."""
    try:
        res = parse_resources(rsrc)
    except Exception:
        return None
    for want in (1, 2):
        for t, i, n, a, d in res:
            if t == b'vers' and i == want and len(d) > 7:
                s = d[6:7 + d[6]]
                short = s[1:].decode('mac_roman', 'replace')
                if long:
                    l = d[7 + d[6]:]
                    return '%s (%s)' % (short, l[1:1 + l[0]].decode('mac_roman', 'replace')) if l else short
                return short
    return None


def build_resources(res, map_attrs=0):
    """Serialise a list of (type, id, name, attrs, data) into a resource fork (type order kept)."""
    types = []
    by_type = {}
    for r in res:
        if r[0] not in by_type:
            by_type[r[0]] = []
            types.append(r[0])
        by_type[r[0]].append(r)
    data = bytearray()
    names = bytearray()
    reflists = bytearray()
    typelist = bytearray(struct.pack('>H', (len(types) - 1) & 0xFFFF))
    ref_base = 2 + 8 * len(types)
    for t in types:
        lst = by_type[t]
        typelist += struct.pack('>4sHH', t, len(lst) - 1, ref_base + len(reflists))
        for (_t, rid, name, attrs, d) in lst:
            if name is None:
                noff = 0xFFFF
            else:
                noff = len(names)
                names += bytes([len(name)]) + name
            reflists += struct.pack('>hHII', rid, noff, (attrs << 24) | len(data), 0)
            data += struct.pack('>I', len(d)) + d
    tl_off = 28
    nl_off = tl_off + len(typelist) + len(reflists)
    m = bytearray(28)
    m += typelist + reflists + names
    struct.pack_into('>HHH', m, 22, map_attrs, tl_off, nl_off)
    doff = 256
    moff = doff + len(data)
    hdr = struct.pack('>IIII', doff, moff, len(data), len(m))
    m[0:16] = hdr
    return hdr + bytes(240) + bytes(data) + bytes(m)


def resource_map_attrs(rsrc):
    doff, moff, dlen, mlen = struct.unpack_from('>IIII', rsrc, 0)
    return struct.unpack_from('>H', rsrc, moff + 22)[0]
