"""An SP-808 disk that the computer has mounted itself: a partition of an SD / CF card (its own drive letter), or a
folder with a copy of one. Same interface as image.Image, but the operating system does the file system work: nothing
is written to the raw card and no administrator rights are needed.

Changes stay in memory until save(). save() first copies every file it is going to change or delete to a backup folder
on the computer, writes the new takes and reads them back, then the tables, and deletes last. If a step fails, the old
tables go back and the new takes are removed.

Cluster numbers are not known here, and not needed: when the SP-808 loads a song it walks the song directory and looks up
the first and last cluster of every TAKEnnnn.VS2 itself (OS 1.05: 0x10B300). New wave list entries carry FFFF there.
"""
import os
import shutil
import sys
import time

from .image import FatError, Image, name83
from .sdcard import drives

SONGLIST = 'SONGLIST.VS2'
LABEL = 'SP-808TS25E'


class FolderEntry:
    __slots__ = ('name', 'is_dir', 'size', 'path')
    cluster = 0

    def __init__(self, name, is_dir, size, path):
        self.name, self.is_dir, self.size, self.path = name, is_dir, size, path

    def __repr__(self): return '<%s %s %d bytes>' % ('dir' if self.is_dir else 'file', self.path, self.size)


def default_backup_dir(): return os.path.join(os.path.expanduser('~'), 'SP-808 backups')


class FolderDisk:
    def __init__(self, path, backup_dir=None):
        if sys.platform == 'win32' and len(path) == 2 and path[1] == ':': path += '\\'
        self.path = os.path.abspath(path)
        self.backup_dir = backup_dir or default_backup_dir()
        self.last_backup = None
        if not os.path.isdir(self.path): raise FatError('%s is not a drive or folder' % path)
        if not os.path.isfile(os.path.join(self.path, SONGLIST)):
            raise FatError('no %s in %s. An empty SP-808 partition gets its song files from the SP-808: open it there once '
                           '(Rosetta OS: LAB > PARTITIONS), then try again.' % (SONGLIST, self.path))
        self.writes, self.deletes, self.seen, self.over = {}, set(), {}, set()        # over: files we know are there and replace

    # ------------------------------------------------------------ paths ('' = root, 'SONG0000.VS2/TAKE0001.VS2')
    def _os(self, rel): return os.path.join(self.path, *rel.split('/')) if rel else self.path
    @staticmethod
    def _rel(name, parent): return (parent.path + '/' if parent else '') + name

    def _disk(self, rel):
        with open(self._os(rel), 'rb') as f: return f.read()

    # ------------------------------------------------------------ the image.Image interface
    def listdir(self, parent=None):
        base = parent.path if parent else ''
        out = {}
        with os.scandir(self._os(base)) as it:
            for d in it:
                name = d.name.upper()
                try: name83(name)
                except (FatError, UnicodeError): continue               # Windows' own folders and long names: not the SP-808's
                rel = self._rel(name, parent)
                if rel not in self.deletes: out[name] = FolderEntry(name, d.is_dir(), 0 if d.is_dir() else d.stat().st_size, rel)
        for rel, data in self.writes.items():
            head, _, name = rel.rpartition('/')
            if head == base: out[name] = FolderEntry(name, False, len(data), rel)
        return [out[n] for n in sorted(out)]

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

    def read(self, entry):
        if entry.path in self.writes: return self.writes[entry.path]
        data = self._disk(entry.path)
        if not is_take(entry.path): self.seen.setdefault(entry.path, data)
        return data

    def add(self, name, data, parent=None, replace=False, attr=0x20, when=None):
        name = name.upper(); name83(name)
        if self.find(name, parent) is not None and not replace: raise FatError('%s exists' % name)
        rel = self._rel(name, parent)
        room = self.free_bytes() + (self.csize - 1 + len(self.writes.get(rel, b''))) // self.csize * self.csize
        if (len(data) + self.csize - 1) // self.csize * self.csize > room: raise FatError('not enough room for %s' % name)
        if os.path.exists(self._os(rel)): self.over.add(rel)
        self.deletes.discard(rel); self.writes[rel] = bytes(data)
        return FolderEntry(name, False, len(data), rel)

    def delete(self, entry):
        if entry.is_dir: raise FatError('deleting a whole song is not supported on a card')
        self.writes.pop(entry.path, None)
        if os.path.exists(self._os(entry.path)): self.deletes.add(entry.path)

    def rewrite_in_place(self, entry, data):
        if len(data) != entry.size: raise FatError('size must stay %d' % entry.size)
        self.read(entry)
        self.writes[entry.path] = bytes(data)

    def take_clusters(self, entry): return 0xFFFF, 0xFFFF

    # ------------------------------------------------------------ room
    @property
    def csize(self): return 32768

    def _blocks(self, n): return (n + self.csize - 1) // self.csize * self.csize

    def free_bytes(self):
        free = shutil.disk_usage(self.path).free
        for rel, data in self.writes.items():
            old = self._os(rel)
            free -= self._blocks(len(data)) - (self._blocks(os.path.getsize(old)) if os.path.exists(old) else 0)
        return max(0, free)                                             # deleted takes count only after the save: they go last

    def info(self):
        u = shutil.disk_usage(self.path)
        return {'label': volume_label(self.path), 'fat': 'mounted drive', 'cluster_bytes': self.csize, 'clusters': u.total // self.csize,
                'free_bytes': self.free_bytes(), 'size': u.total, 'volume_offset': 0}

    # ------------------------------------------------------------ save
    def _put(self, rel, data):
        """Write one file, out to the card, and read it back."""
        with open(self._os(rel), 'r+b' if os.path.exists(self._os(rel)) else 'xb') as f:
            f.write(data); f.truncate(); f.flush(); os.fsync(f.fileno())
        if self._disk(rel) != data: raise IOError('%s does not read back as written' % rel)

    def save(self, path=None, backup=True):
        if path and os.path.abspath(path) != self.path: raise FatError('a card is saved in place')
        if not self.writes and not self.deletes: return
        for rel, data in self.seen.items():                             # another card in the reader, or changed by someone else?
            if not os.path.exists(self._os(rel)) or self._disk(rel) != data:
                raise FatError('%s has changed on the card since it was opened. Nothing was written: open the card again.' % rel)
        for rel in self.writes:
            if is_take(rel) and rel not in self.over and os.path.exists(self._os(rel)): raise FatError('%s is on the card already. Nothing was written.' % rel)
        old = {rel: self._disk(rel) for rel in self.writes if os.path.exists(self._os(rel))}
        if backup and (old or self.deletes):
            base = os.path.join(self.backup_dir, time.strftime('%Y-%m-%d_%H%M%S')); out, n = base, 1
            while os.path.exists(out): n += 1; out = '%s_%d' % (base, n)
            for rel in sorted(set(old) | self.deletes):
                dst = os.path.join(out, *rel.split('/')); os.makedirs(os.path.dirname(dst), exist_ok=True)
                data = old[rel] if rel in old else self._disk(rel)
                with open(dst, 'xb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
            self.last_backup = out
        new = sorted(r for r in self.writes if r not in old)
        try:
            for rel in new + sorted(old, key=lambda r: (r.endswith('SAMPLE__.VS2'), r)): self._put(rel, self.writes[rel])     # takes, wave list, pads
        except BaseException:
            for rel, data in old.items():
                try: self._put(rel, data)
                except OSError: pass
            for rel in new:
                try: os.remove(self._os(rel))
                except OSError: pass
            raise
        for rel in self.deletes: os.remove(self._os(rel))
        for rel, data in self.writes.items():
            if rel in self.seen: self.seen[rel] = data
        self.writes, self.deletes, self.over = {}, set(), set()


def is_take(rel):
    name = rel.rpartition('/')[2]
    return name.startswith('TAKE') and name.endswith('.VS2')


def open_disk(path):
    """A drive letter or folder -> FolderDisk, a file -> image.Image ('disk.img#2' = its second partition)."""
    if os.path.isdir(path) or (sys.platform == 'win32' and len(path) in (2, 3) and path[1] == ':'): return FolderDisk(path)
    return Image(path)


def volume_label(path):
    if sys.platform != 'win32': return os.path.basename(path.rstrip('/'))
    import ctypes
    buf = ctypes.create_unicode_buffer(64)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(os.path.splitdrive(path)[0] + '\\', buf, 64, None, None, None, None, 0)
    return buf.value if ok else ''


def find_disks():
    """Every mounted SP-808 partition: [{path, label, free, total, ready}]. ready False = formatted, but no song files yet."""
    out = []
    for d in drives():
        try:
            ready = os.path.isfile(os.path.join(d, SONGLIST)); label = volume_label(d)
            if not ready and not label.upper().startswith(LABEL[:6]): continue
            u = shutil.disk_usage(d)
            out.append({'path': d, 'label': label, 'free': u.free, 'total': u.total, 'ready': ready})
        except OSError:
            continue
    return out
