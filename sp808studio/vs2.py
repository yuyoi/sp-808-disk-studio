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

try:
    import numpy as np
except ImportError:                       # pragma: no cover
    np = None

UNIT_FRAMES = 16                      # one unit = 16 sample frames
BLOCK = 32768                         # take files are made of 32 KB blocks
RATE = 44100
LEAD = 128                            # silent units in front of an imported sample, see Song.add_sample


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
    """8 bytes: flags (0x8000 mono, 0x0000 stereo), first cluster of TAKEnnnn.VS2, last cluster of its FAT chain,
    bytes used in the last 32 KB block (= where the take ends). Free entry: 0000 FFFF FFFF 0000."""
    def __init__(self, raw, index):
        self.index = index
        self.has_file = False                 # set by Song: TAKEnnnn.VS2 is there (what counts for the SP-808)
        self.flags, self.cluster, self.w2, self.w3 = struct.unpack('>HHHH', raw)
    @property
    def used(self): return self.has_file or (self.cluster not in (0, 0xFFFF) and self.flags != 0xFFFF)
    @property
    def mono(self): return bool(self.flags & 0x8000)
    @property
    def last_cluster(self): return self.w2
    @property
    def end_bytes(self): return self.w3
    def pack(self): return struct.pack('>HHHH', self.flags, self.cluster, self.w2, self.w3)
    def free(self): self.flags, self.cluster, self.w2, self.w3, self.has_file = 0, 0xFFFF, 0xFFFF, 0, False
    def __repr__(self): return '<wave %d clus %d..%d flags %04X end %d>' % (self.index, self.cluster, self.w2, self.flags, self.w3)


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
        for t in self.takes():
            if t < len(self.waves): self.waves[t].has_file = True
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

    def write_waves(self):
        self.wave_header = struct.pack('>H', sum(w.used for w in self.waves))      # the SP-808 writes the number of takes here
        raw = self.wave_header + b''.join(w.pack() for w in self.waves)
        self.image.rewrite_in_place(self.files['WAVELIST.VS2'], raw)

    # ------------------------------------------------------------ takes
    def take_units(self, wave):
        """Length of a take in units, from its wave entry (blocks of the file, end offset in the last block)."""
        e, we = self.take_entry(wave), self.waves[wave]
        if e is None or not we.used: return 0
        nblocks = e.size // BLOCK
        return max(0, nblocks - 1) * per_block(we.mono) + we.w3 // (12 if we.mono else 24)

    def free_wave(self):
        for i, w in enumerate(self.waves):
            if not w.used and self.take_entry(i) is None: return i
        raise ValueError('no free wave slot (2048 takes)')

    def add_take(self, chans, mono=None):
        """Encode channel sample sequences (ints, multiple of 16 frames) into a new TAKEnnnn.VS2. Returns (wave, units)."""
        from . import rdac_enc
        if mono is None: mono = len(chans) == 1
        chans = chans[:1] if mono else (chans if len(chans) > 1 else [chans[0], chans[0]])
        units = len(chans[0]) // UNIT_FRAMES
        if units == 0: raise ValueError('empty sample')
        stream = rdac_enc.encode_units(chans)
        data = take_blocks(stream)
        n = self.free_wave()
        name = 'TAKE%04d.VS2' % n
        e = self.image.add(name, data, self.entry)
        self.files[name] = e
        we = self.waves[n]
        we.flags, we.has_file = (0x8000 if mono else 0), True
        we.cluster, we.w2 = self.image.take_clusters(e)
        we.w3 = (units - (len(data) // BLOCK - 1) * per_block(mono)) * (12 if mono else 24)
        self.write_waves()
        return n, units

    def add_sample(self, bank, pad, chans, mono=None, play='GATE', level=100):
        """A new take on a pad. Returns the PadEntry.
        The SP-808 stops a voice from its main program, up to a few frames after the pad's end point, and until then it
        plays the beginning of the take again. A recording starts nearly silent, a drum hit from a WAV starts at full
        level: a click. So the take gets LEAD silent units first and the pad starts after them (no delay when playing)."""
        if mono is None: mono = len(chans) == 1
        if len(chans[0]) == 0: raise ValueError('empty sample')
        chans = [np.concatenate([np.zeros(LEAD * UNIT_FRAMES, np.int64), c]) if np else [0] * (LEAD * UNIT_FRAMES) + list(c) for c in chans]
        wave, units = self.add_take(chans, mono)
        return self.set_pad(bank, pad, wave, units, mono, play, level, LEAD)

    def delete_take(self, wave):
        e = self.take_entry(wave)
        if e is not None:
            self.image.delete(e); del self.files[e.name]
        self.waves[wave].free()
        self.write_waves()

    def clean(self):
        """Delete takes no pad refers to. Returns the wave numbers removed."""
        gone = self.orphan_takes()
        for t in gone: self.delete_take(t)
        return gone

    # ------------------------------------------------------------ pads
    def set_pad(self, bank, pad, wave, units, mono, play='GATE', level=100, start=0):
        """Point a pad at a take from unit `start` on (0: the whole take, the way the SP-808 does after recording)."""
        p = PadEntry(None, bank, pad)
        p.start, p.end, p.loop, p.wave = start, units, start, wave
        p.flags = (0x80 if mono else 0) | 1 | PLAY_BITS[play.upper()[:4]]
        p.level = level
        p.rec_start, p.rec_end = start, units
        self.pads[bank][pad] = p
        self.write_pads()
        return p

    def clear_pad(self, bank, pad):
        self.pads[bank][pad] = PadEntry(None, bank, pad)
        self.write_pads()

    def clear_bank(self, bank):
        """Empty all 16 pads of a bank; the takes stay (clean() deletes them). Returns how many pads had a sound."""
        n = sum(not p.empty for p in self.pads[bank])
        self.pads[bank] = [PadEntry(None, bank, p) for p in range(16)]
        if n: self.write_pads()
        return n


PLAY_BITS = {'GATE': 0, 'TRIG': 4, 'DRUM': 8}


def per_block(mono):
    return 2730 if mono else 1365


def take_blocks(stream):
    """Unit stream -> take file bytes: 32760 bytes of units per 32 KB block, 8 zero bytes closing each block."""
    out = bytearray()
    for o in range(0, len(stream), BLOCK - 8):
        out += stream[o:o + BLOCK - 8].ljust(BLOCK, b'\0')
    return bytes(out)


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


def unit_offset(unit, mono):
    """Byte offset of a unit in a take file (32760 bytes of units per 32 KB block)."""
    per_block = 2730 if mono else 1365
    return (unit // per_block) * BLOCK + (unit % per_block) * (12 if mono else 24)


def read_pad_audio(data, start, end, mono):
    """Like decode_take, for export and preview -> (channels, [(from, to) in seconds of the blocks that are damaged]).
    A recording that skipped a 32 KB block keeps what was on the card before: junk, and very loud. Of random bytes about 1 unit in 50 (mono)
    or 25 (stereo) is refused; from 1 in 200 on the whole block becomes silence, else (a rare header we don't know?) only that unit."""
    bad = []; chans = decode_take(data, start, end, mono, bad); n = per_block(mono); have = len(chans[0]) // UNIT_FRAMES; spans = []; cuts = []
    for b in sorted({u // n for u in bad}):
        lo, hi = max(b * n, start), min((b + 1) * n, start + have); us = [u for u in bad if u // n == b]
        cuts += [(lo, hi)] if len(us) * 200 >= hi - lo else [(u, u + 1) for u in us]
    for lo, hi in cuts:
        i, j = (lo - start) * UNIT_FRAMES, (hi - start) * UNIT_FRAMES
        for c in chans: c[i:j] = [0] * (j - i)
        if spans and spans[-1][1] == i / RATE: spans[-1] = (spans[-1][0], j / RATE)
        else: spans.append((i / RATE, j / RATE))
    return chans, spans


def damage_text(spans):
    return 'Not sound data, silence in the WAV: ' + ', '.join('%.2f-%.2f s' % s for s in spans)


def decode_take(data, start=0, end=None, mono=True, bad=None):
    """Decode units start..end of a take's bytes -> channel sample lists.
    bad = a list: units that are not sound data become silence and their numbers go in there (without it: ValueError)."""
    from . import rdac
    nch = 1 if mono else 2
    per_block = 2730 if mono else 1365
    if end is None: end = (len(data) // BLOCK) * per_block
    chans = [[] for _ in range(nch)]; states = [0] * nch
    for u in range(start, end):
        o = unit_offset(u, mono)
        for c in range(nch):
            fr = data[o + 12 * c:o + 12 * c + 12]
            if len(fr) < 12: return chans
            try: smp, states[c] = rdac.decode_frame(fr, states[c])
            except ValueError:
                if bad is None: raise
                if not bad or bad[-1] != u: bad.append(u)
                smp, states[c] = [0] * UNIT_FRAMES, 0
            chans[c].extend(smp)
    return chans
