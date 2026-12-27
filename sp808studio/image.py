"""FAT12 / FAT16 disk image access for Roland SP-808 Zip disks (and ZuluIDE / Zip-emulator .img files).

The SP-808 formats a 100 MB Zip as one FAT12 volume with 32 KB clusters inside an MBR partition. This module reads
and writes such images in place: directory walk, file read, file add/replace/delete, free space. Files are written
as one contiguous run of clusters (what an old embedded FAT reader expects; the SP-808 records takes that way too).
"""
import os
import shutil
import struct
import time

ATTR_DIR, ATTR_VOLUME, ATTR_LFN = 0x10, 0x08, 0x0F


class FatError(Exception):
    pass


class Entry:
    """One directory entry (8.3 name)."""
    __slots__ = ('name', 'attr', 'cluster', 'size', 'offset', 'parent')

    def __init__(self, name, attr, cluster, size, offset, parent):
        self.name, self.attr, self.cluster, self.size, self.offset, self.parent = name, attr, cluster, size, offset, parent

    @property
    def is_dir(self): return bool(self.attr & ATTR_DIR)

    def __repr__(self): return '<%s %s %d bytes @clus %d>' % ('dir' if self.is_dir else 'file', self.name, self.size, self.cluster)


def name83(name):
    """'TAKE0001.VS2' -> b'TAKE0001VS2' (11 bytes, upper case, space padded)."""
    name = name.upper()
    base, _, ext = name.partition('.')
    if len(base) > 8 or len(ext) > 3 or not base: raise FatError('bad 8.3 name %r' % name)
    return base.ljust(8).encode('ascii') + ext.ljust(3).encode('ascii')


def pretty(raw11):
    base, ext = raw11[:8].decode('latin1').rstrip(), raw11[8:11].decode('latin1').rstrip()
    return base + ('.' + ext if ext else '')


class Image:
    def __init__(self, path=None, data=None, part=None):
        """part: which FAT volume of the image, 1 = first (default). 'disk.img#2' works as a path too."""
        if path and part is None and not os.path.exists(path) and '#' in path:
            path, _, n = path.rpartition('#')
            if not n.isdigit(): raise FatError('no partition %r' % n)
            part = int(n)
        self.path = path
        self.img = bytearray(data if data is not None else open(path, 'rb').read())
        self.volumes = self._find_volumes()
        self.part = part or 1
        if not 1 <= self.part <= len(self.volumes): raise FatError('no partition %d (the image has %d)' % (self.part, len(self.volumes)))
        self.base = self.volumes[self.part - 1]
        b = self.base
        (self.bps, self.spc, self.res, self.nfats, self.rootents, ts16, _media, self.spf) = struct.unpack_from('<HBHBHHBH', self.img, b + 11)
        ts32 = struct.unpack_from('<I', self.img, b + 32)[0]
        self.total = ts16 or ts32
        self.fat0 = b + self.res * self.bps
        self.root = self.fat0 + self.nfats * self.spf * self.bps
        self.rootsz = self.rootents * 32
        self.data = self.root + ((self.rootsz + self.bps - 1) // self.bps) * self.bps
        self.csize = self.spc * self.bps
        data_secs = self.total - (self.data - b) // self.bps
        self.nclus = data_secs // self.spc
        self.fat12 = self.nclus < 4085
        if self.nclus >= 65525: raise FatError('FAT32 is not supported')
        self.eoc = 0xFF8 if self.fat12 else 0xFFF8
        self.label = self.img[b + 43:b + 54].decode('latin1').rstrip() if self.img[b + 38] == 0x29 else ''

    # ------------------------------------------------------------ geometry
    def _find_volumes(self):
        img = self.img
        def bpb_ok(o):
            if o + 512 > len(img): return False
            bps, spc = struct.unpack_from('<HB', img, o + 11)
            return (img[o] in (0xEB, 0xE9) and bps in (512, 1024, 2048, 4096)
                    and spc in (1, 2, 4, 8, 16, 32, 64, 128) and img[o + 16] in (1, 2))
        if bpb_ok(0): return [0]
        out = []
        if img[510:512] == b'\x55\xaa':
            for i in range(4):
                e = 0x1BE + 16 * i
                ptype, lba = img[e + 4], struct.unpack_from('<I', img, e + 8)[0]
                if ptype in (0x01, 0x04, 0x06, 0x0E) and bpb_ok(lba * 512): out.append(lba * 512)
        if out: return out
        raise FatError('no FAT12/16 volume found (not a superfloppy, no FAT partition in the MBR)')

    def cluster_offset(self, n): return self.data + (n - 2) * self.csize

    # ------------------------------------------------------------ FAT
    def get(self, n):
        if self.fat12:
            v = struct.unpack_from('<H', self.img, self.fat0 + n * 3 // 2)[0]
            return v >> 4 if n & 1 else v & 0xFFF
        return struct.unpack_from('<H', self.img, self.fat0 + n * 2)[0]

    def set(self, n, val):
        for k in range(self.nfats):
            f = self.fat0 + k * self.spf * self.bps
            if self.fat12:
                o = f + n * 3 // 2
                v = struct.unpack_from('<H', self.img, o)[0]
                v = (v & 0x000F) | (val << 4) if n & 1 else (v & 0xF000) | val
                struct.pack_into('<H', self.img, o, v)
            else:
                struct.pack_into('<H', self.img, f + n * 2, val)

    def chain(self, first):
        out, c = [], first
        while 2 <= c < self.eoc:
            out.append(c)
            c = self.get(c)
            if len(out) > self.nclus: raise FatError('FAT chain loop at cluster %d' % first)
        return out

    def take_clusters(self, entry):
        c = self.chain(entry.cluster)
        return c[0], c[-1]

    def free_clusters(self): return [c for c in range(2, self.nclus + 2) if self.get(c) == 0]
    def free_bytes(self): return len(self.free_clusters()) * self.csize

    # ------------------------------------------------------------ directories
    def _dir_bytes(self, entry):
        if entry is None: return bytes(self.img[self.root:self.root + self.rootsz])
        return b''.join(bytes(self.img[self.cluster_offset(c):self.cluster_offset(c) + self.csize]) for c in self.chain(entry.cluster))

    def _dir_offsets(self, entry):
        """Absolute image offsets of the 32-byte slots of a directory."""
        if entry is None: return [self.root + i for i in range(0, self.rootsz, 32)]
        out = []
        for c in self.chain(entry.cluster):
            o = self.cluster_offset(c)
            out += [o + i for i in range(0, self.csize, 32)]
        return out

    def listdir(self, parent=None):
        """Entries of a directory (parent None = root). Skips '.', '..', deleted and long-name entries."""
        out = []
        for o in self._dir_offsets(parent):
            e = self.img[o:o + 32]
            if e[0] == 0: break
            if e[0] == 0xE5 or e[11] & ATTR_LFN == ATTR_LFN or e[11] & ATTR_VOLUME: continue
            if e[:1] == b'.': continue
            out.append(Entry(pretty(e[:11]), e[11], struct.unpack_from('<H', e, 26)[0], struct.unpack_from('<I', e, 28)[0], o, parent))
        return out

    def find(self, name, parent=None):
        want = name83(name)
        for e in self.listdir(parent):
            if name83(e.name) == want: return e
        return None

    def walk(self, parent=None, path=''):
        for e in self.listdir(parent):
            p = path + '/' + e.name
            yield p, e
            if e.is_dir: yield from self.walk(e, p)

    # ------------------------------------------------------------ files
    def read(self, entry):
        if entry.size == 0 or entry.cluster < 2: return b''
        data = bytearray()
        for c in self.chain(entry.cluster):
            data += self.img[self.cluster_offset(c):self.cluster_offset(c) + self.csize]
            if len(data) >= entry.size: break
        return bytes(data[:entry.size])

    def read_clusters(self, first, nbytes):
        """Raw read following the chain from `first` (takes are addressed by first cluster in the wave list)."""
        data = bytearray()
        for c in self.chain(first):
            data += self.img[self.cluster_offset(c):self.cluster_offset(c) + self.csize]
            if len(data) >= nbytes: break
        return bytes(data[:nbytes])

    def _free_run(self, n):
        free = self.free_clusters()
        run = []
        for c in free:
            if run and c != run[-1] + 1: run = []
            run.append(c)
            if len(run) == n: return run
        raise FatError('no contiguous run of %d free clusters (%d free in total)' % (n, len(free)))

    def _free_slot(self, parent):
        for o in self._dir_offsets(parent):
            if self.img[o] in (0, 0xE5): return o
        raise FatError('directory is full')

    def add(self, name, data, parent=None, replace=False, attr=0x20, when=None):
        """Add a file as one contiguous run of clusters. Returns the new Entry."""
        old = self.find(name, parent)
        if old is not None:
            if not replace: raise FatError('%s exists' % name)
            self.delete(old)
        n = max(1, (len(data) + self.csize - 1) // self.csize)
        run = self._free_run(n)
        for i, c in enumerate(run):
            o = self.cluster_offset(c)
            chunk = data[i * self.csize:(i + 1) * self.csize]
            self.img[o:o + self.csize] = chunk.ljust(self.csize, b'\0')
            self.set(c, run[i + 1] if i + 1 < n else (0xFFF if self.fat12 else 0xFFFF))
        slot = self._free_slot(parent)
        t = time.localtime(when) if when else time.localtime()
        dos_t = (t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2)
        dos_d = ((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday
        e = bytearray(32)
        e[:11] = name83(name); e[11] = attr
        struct.pack_into('<HHHHHH', e, 14, dos_t, dos_d, dos_d, 0, dos_t, dos_d)
        struct.pack_into('<H', e, 26, run[0]); struct.pack_into('<I', e, 28, len(data))
        self.img[slot:slot + 32] = e
        return Entry(pretty(e[:11]), attr, run[0], len(data), slot, parent)

    def delete(self, entry):
        if entry.is_dir:
            for sub in self.listdir(entry): self.delete(sub)
        for c in self.chain(entry.cluster): self.set(c, 0)
        self.img[entry.offset] = 0xE5

    def rewrite_in_place(self, entry, data):
        """Overwrite a file's content without moving it (same length). Used for the SP-808's fixed tables."""
        if len(data) != entry.size: raise FatError('size must stay %d' % entry.size)
        off = 0
        for c in self.chain(entry.cluster):
            o = self.cluster_offset(c); chunk = data[off:off + self.csize]
            self.img[o:o + len(chunk)] = chunk; off += self.csize
            if off >= len(data): break

    # ------------------------------------------------------------ save
    def save(self, path=None, backup=True):
        path = path or self.path
        if backup and os.path.exists(path) and path == self.path: shutil.copyfile(path, path + '.bak')
        with open(path, 'wb') as f: f.write(self.img)
        self.path = path

    def info(self):
        return {'label': self.label, 'fat': 'FAT12' if self.fat12 else 'FAT16', 'cluster_bytes': self.csize,
                'clusters': self.nclus, 'free_bytes': self.free_bytes(), 'size': len(self.img), 'volume_offset': self.base}
