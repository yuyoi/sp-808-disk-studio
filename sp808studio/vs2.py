"""The SP-808's disk format (".VS2" files), as reverse engineered from the OS and real disks.

Root:   SONGLIST.VS2            16 song slots x 20 bytes (+2 header)
        SONGnnnn.VS2/           one directory per song:
          PADBANK_.VS2            64 pad banks x 16 bytes: 10-char name + 6 bytes
          SAMPLE__.VS2            64 banks x 16 pads x 32-byte pad entry (same layout the OS keeps in RAM)
          WAVELIST.VS2            2 + 2048 x 8 bytes: wave n describes TAKEnnnn.VS2 (flags, first cluster, ...)
          TAKEnnnn.VS2            the audio: R-DAC compressed, 32 KB blocks; 12 bytes per 16 frames mono, 24 stereo
          EFFECT__.VS2 / EFFECT1_ 100 effect patches x 256 bytes (the parameter records the OS loads into DSP1)
          VSNG0000.VS2, VSNGLIST  song (sequencer) data
          SAMPLE__.BAK            backup of the pad table

Pad entry (32 bytes, big endian): start, end, loop point (longs, in units of 16 frames), wave (word),
flags (bits 0-1 loop OFF/S-E/L-E, bits 2-3 pad play GATE 0 / TRIG 4 / DRUM 8, bit 7 mono), level (0-100),
then the recorded start/end (longs) and 4 setting bytes (seen: 3C 02 04 80). 0xFFFF... = empty pad.
"""
import struct

UNIT_FRAMES = 16                      # one unit = 16 sample frames
BLOCK = 32768                         # take files are made of 32 KB blocks
RATE = 44100


class PadEntry:
    SIZE = 32

    def __init__(self, raw=None, bank=0, pad=0):
        self.bank, self.pad = bank, pad
        raw = raw or b'\xff' * 14 + b'\x00\x64' + b'\xff' * 8 + b'\x3c\x02\x04\x80' + b'\0' * 4
        (self.start, self.end, self.loop, self.wave, self.flags, self.level,
         self.rec_start, self.rec_end) = struct.unpack('>IIIHBBII', raw[:24])
        self.tail = bytes(raw[24:32])

    @property
    def empty(self): return self.wave == 0xFFFF or self.start == 0xFFFFFFFF
    @property
    def mono(self): return bool(self.flags & 0x80)
    @property
    def loop_mode(self): return ('OFF', 'START-END', 'LOOP-END', '?')[self.flags & 3]
    @property
    def play_mode(self): return {0: 'GATE', 4: 'TRIGGER', 8: 'DRUM'}.get(self.flags & 0x0C, '?')
    @property
    def units(self): return 0 if self.empty else self.end - self.start
    @property
    def frames(self): return self.units * UNIT_FRAMES
    @property
    def seconds(self): return self.frames / RATE
    @property
    def bytes_per_unit(self): return 12 if self.mono else 24

    def pack(self):
        return struct.pack('>IIIHBBII', self.start, self.end, self.loop, self.wave, self.flags, self.level,
                           self.rec_start, self.rec_end) + self.tail

    def __repr__(self):
        if self.empty: return '<pad %d/%d empty>' % (self.bank + 1, self.pad + 1)
        return '<pad %d/%d wave %d %s %.2fs %s %s lvl %d>' % (self.bank + 1, self.pad + 1, self.wave, 'mono' if self.mono else 'stereo',
                                                           self.seconds, self.loop_mode, self.play_mode, self.level)


class WaveEntry:
    """8 bytes: flags (bit 15 set on every take seen), first cluster of TAKEnnnn.VS2, two more words (region end?,
    unknown)."""
    def __init__(self, raw, index):
        self.index = index
        self.flags, self.cluster, self.w2, self.w3 = struct.unpack('>HHHH', raw)
    @property
    def used(self): return self.cluster not in (0, 0xFFFF) and self.flags != 0xFFFF
    def pack(self): return struct.pack('>HHHH', self.flags, self.cluster, self.w2, self.w3)
    def __repr__(self): return '<wave %d clus %d flags %04X w2 %d w3 %d>' % (self.index, self.cluster, self.flags, self.w2, self.w3)


class Song:
    """One SONGnnnn.VS2 directory, read from an Image."""
    def __init__(self, image, entry):
        self.image, self.entry = image, entry
        self.name = entry.name
        self.files = {e.name: e for e in image.listdir(entry)}
        self.pads = [[None] * 16 for _ in range(64)]
        raw = self._read('SAMPLE__.VS2')
        if raw:
            for b in range(64):
                for p in range(16):
                    o = 32 * (16 * b + p)
                    self.pads[b][p] = PadEntry(raw[o:o + 32], b, p)
        raw = self._read('WAVELIST.VS2')
        self.wave_header = raw[:2] if raw else b'\0\0'
        self.waves = [WaveEntry(raw[2 + 8 * i:10 + 8 * i], i) for i in range(2048)] if raw else []
        raw = self._read('PADBANK_.VS2')
        self.bank_names = [raw[16 * i:16 * i + 10].decode('latin1') for i in range(64)] if raw else [''] * 64
        self.bank_extra = [raw[16 * i + 10:16 * i + 16] for i in range(64)] if raw else [b'\0' * 6] * 64
        raw = self._read('VSNGLIST.VS2')
        self.title = raw[:12].decode('latin1').rstrip() if raw else ''

    def _read(self, name):
        e = self.files.get(name)
        return self.image.read(e) if e else b''

    def take_entry(self, wave):
        return self.files.get('TAKE%04d.VS2' % wave)

    def take_bytes(self, wave):
        e = self.take_entry(wave)
        return self.image.read(e) if e else b''

    def used_pads(self):
        return [p for bank in self.pads for p in bank if p is not None and not p.empty]

    def waves_in_use(self):
        return sorted({p.wave for p in self.used_pads()})

    def takes(self):
        return sorted(int(n[4:8]) for n in self.files if n.startswith('TAKE') and n.endswith('.VS2'))

    def orphan_takes(self):
        return [t for t in self.takes() if t not in self.waves_in_use()]

    def pad_audio(self, p):
        """The compressed bytes of a pad's region (start..end units) out of its take."""
        data = self.take_bytes(p.wave)
        bpu = p.bytes_per_unit
        return data[p.start * bpu:p.end * bpu]

    def write_pads(self):
        """Pack the pad table back into SAMPLE__.VS2 (same size, in place)."""
        raw = b''.join(self.pads[b][p].pack() for b in range(64) for p in range(16))
        self.image.rewrite_in_place(self.files['SAMPLE__.VS2'], raw)

    def write_bank_names(self):
        raw = b''.join(self.bank_names[i].ljust(10)[:10].encode('latin1') + self.bank_extra[i] for i in range(64))
        self.image.rewrite_in_place(self.files['PADBANK_.VS2'], raw)


def songs(image):
    return [Song(image, e) for e in image.listdir() if e.is_dir and e.name.startswith('SONG') and e.name.endswith('.VS2')]


def fx_patches(song):
    """The 100 effect patch records (256 bytes each) of EFFECT__.VS2: algorithm number + 12-char name + params."""
    raw = song._read('EFFECT__.VS2')
    out = []
    for i in range(0, len(raw) - 255, 256):
        alg = struct.unpack('>H', raw[i:i + 2])[0]
        out.append((alg, raw[i + 2:i + 14].decode('latin1').rstrip('\0 '), raw[i:i + 256]))
    return out
