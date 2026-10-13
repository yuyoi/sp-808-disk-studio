"""Roland R-DAC (SP-808 flavour): the audio compression of SP-808 takes.

Format (reverse engineered from the SP-808, see docs/RDAC.md): a frame is 12 bytes = six big-endian words and holds
16 samples of one channel. Header: W0 bits 15-13 and W1 bits 15-13 (mode), W1 bit 12 (variant), W0 bit 12 (must be 0).
Half 1 = (W0 bits 11-0, W2, W4) gives samples 0-7, half 2 = (W1 bits 11-0, W3, W5) gives samples 8-15.
In a half every sample has a bit field (a mode-specific set of payload bits with power-of-two weights, the top bit
negative); sample 7 is an absolute value, and depending on the mode the others are either absolute too or
    s[k] = (left >> 1) + (right >> 1) + field[k] + rounding[k]
with the neighbours s3: (prev, s7), s1: (prev, s3), s5: (s3, s7), s0: (prev, s1), s2: (s1, s3), s4: (s3, s5),
s6: (s5, s7), evaluated in that order, 16-bit two's complement with arithmetic shifts; prev is the last sample of the
previous half (the decoder state, 0 at the start of a take). Stereo units are the L frame then the R frame.
The mode table (rdac_modes.json) was derived by probing the SP-808's decoder bit by bit and verified bit-exact.
"""
import json
import os
import struct

M16 = 0xFFFF
ORDER = (7, 3, 1, 5, 0, 2, 4, 6)
PARENTS = {7: (), 3: ('p', 7), 1: ('p', 3), 5: (3, 7), 0: ('p', 1), 2: (1, 3), 4: (3, 5), 6: (5, 7)}
FRAME = 12
_TABLE = None


def _load():
    global _TABLE
    if _TABLE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rdac_modes.json')
        _TABLE = {}
        for m in json.load(open(path)):
            key = (m['a'] << 5) | (m.get('e', 0) << 4) | (m['b'] << 1) | m['v']
            bits1 = [[tuple(t) for t in m['bits1'][str(k)]] for k in range(8)]
            bits2 = [[tuple(t) for t in m['bits2'][str(k)]] for k in range(8)]
            interp = [bool(m['interp'][str(k)]) for k in range(8)]
            _TABLE[key] = (bits1, bits2, m['consts1'], m['consts2'], interp, m.get('errors', 0))
    return _TABLE


def _shar(x):
    x &= M16
    return ((x - 0x10000 if x & 0x8000 else x) >> 1) & M16


def _half(words, bits, consts, interp, prev):
    s = [0] * 8
    for k in ORDER:
        f = consts[k]
        for wi, b, w in bits[k]:
            if (words[wi] >> b) & 1: f += w
        if interp[k]:
            for par in PARENTS[k]:
                f += _shar(prev if par == 'p' else s[par])
        s[k] = f & M16
    return s


def decode_frame(frame, state=0):
    """12 bytes -> (16 signed samples, new state). Raises ValueError on an invalid header."""
    w = struct.unpack('>6H', frame)
    key = ((w[0] >> 12) << 4) | (w[1] >> 12)
    tab = _load()
    if key not in tab: raise ValueError('R-DAC mode %02X is not decodable' % key)
    bits1, bits2, c1, c2, interp, _ = tab[key]
    h1 = _half((w[0], w[2], w[4]), bits1, c1, interp, state & M16)
    h2 = _half((w[1], w[3], w[5]), bits2, c2, interp, h1[7])
    out = [x - 0x10000 if x & 0x8000 else x for x in h1 + h2]
    return out, h2[7]


def decode_stream(data, channels, nunits=None):
    """R-DAC unit stream (12 bytes per channel per unit, L then R) -> list of channel sample lists."""
    chans = [[] for _ in range(channels)]
    states = [0] * channels
    bpu = FRAME * channels
    n = len(data) // bpu if nunits is None else min(nunits, len(data) // bpu)
    for u in range(n):
        for c in range(channels):
            o = u * bpu + c * FRAME
            smp, states[c] = decode_frame(data[o:o + FRAME], states[c])
            chans[c].extend(smp)
    return chans


def mode_of(frame):
    w0, w1 = struct.unpack('>2H', frame[:4])
    return ((w0 >> 12) << 4) | (w1 >> 12)
