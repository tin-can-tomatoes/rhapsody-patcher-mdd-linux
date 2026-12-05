"""Minimal reader for Apple UDIF disk images (.dmg): expands the image to a raw disk image file.

Supports the chunk types found in Mac OS 9 era and later read-only images:
zero fill (0x0, 0x2), raw (0x1), zlib (0x80000005), bzip2 (0x80000006), comments (0x7ffffffe) and
the terminator (0xffffffff).  ADC (0x80000004) and LZFSE are not supported (an error is raised).
Encrypted or sparse images are not supported.  Pure Python 3 standard library.
"""
import bz2
import plistlib
import struct
import zlib


def is_udif(path):
    with open(path, 'rb') as f:
        f.seek(0, 2)
        if f.tell() < 512:
            return False
        f.seek(-512, 2)
        return f.read(4) == b'koly'


def expand(path, out_path):
    """Write the raw disk image contained in UDIF `path` to `out_path`; return its size in bytes."""
    with open(path, 'rb') as f:
        f.seek(-512, 2)
        k = f.read(512)
        if k[:4] != b'koly':
            raise ValueError('not a UDIF image (no koly trailer)')
        data_fork_off, = struct.unpack_from('>Q', k, 0x18)
        xml_off, xml_len = struct.unpack_from('>QQ', k, 0xD8)
        f.seek(xml_off)
        plist = plistlib.loads(f.read(xml_len))
        blkx = plist['resource-fork']['blkx']
        total = 0
        with open(out_path, 'wb') as out:
            for b in blkx:
                d = b['Data']
                if d[:4] != b'mish':
                    raise ValueError('bad blkx entry')
                first_sector, = struct.unpack_from('>Q', d, 8)
                base_off, = struct.unpack_from('>Q', d, 24)
                n, = struct.unpack_from('>I', d, 200)
                for i in range(n):
                    typ, _cm, sec, nsec, coff, clen = struct.unpack_from('>IIQQQQ', d, 204 + 40 * i)
                    if typ in (0x7ffffffe, 0xffffffff):
                        continue
                    pos = (first_sector + sec) * 512
                    size = nsec * 512
                    if typ in (0, 2):
                        pass    # left as a hole: reads back as zeros (chunks never overlap)
                    else:
                        f.seek(data_fork_off + base_off + coff)
                        raw = f.read(clen)
                        if typ == 1:
                            chunk = raw
                        elif typ == 0x80000005:
                            chunk = zlib.decompress(raw)
                        elif typ == 0x80000006:
                            chunk = bz2.decompress(raw)
                        else:
                            raise ValueError('unsupported UDIF chunk type 0x%x' % typ)
                        if len(chunk) != size:
                            raise ValueError('chunk size mismatch')
                        out.seek(pos)
                        out.write(chunk)
                    total = max(total, pos + size)
            out.truncate(total)
    return total
