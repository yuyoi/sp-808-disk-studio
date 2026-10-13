"""R-DAC encoder: our own. For every 16-sample frame it tries each distinct mode layout, quantizes the fields in the
decoder's order (anchors first, then each interpolated sample against its reconstructed neighbours) and keeps the
mode with the smallest squared error. The result decodes on the SP-808 exactly as modelled in rdac.py.

Two paths: a scalar reference (encode_frame) and a numpy one (encode_channel) that is about a thousand times
faster. The numpy path scores every layout with the previous frame's *input* sample 15 standing in for the decoder
state, picks the best layout per frame, then encodes exactly: because sample 7 of each half is absolute in every
mode, the real decoder state of a frame only depends on that frame's own layout, so the exact pass vectorizes too.
"""
import json
import os
import struct

from .rdac import M16, ORDER, PARENTS, _shar

try:
    import numpy as np
except ImportError:                       # pragma: no cover
    np = None

_LAYOUTS = None


class Layout:
    """One distinct bit allocation: header words, per-half fields (step, lo, hi, nbits, bit positions LSB first),
    rounding constants and interpolation flags. Every field is a contiguous two's complement (or unsigned) run."""
    __slots__ = ('w0', 'w1', 'halves', 'consts', 'interp')

    def __init__(self, w0, w1, bits1, bits2, c1, c2, interp):
        self.w0, self.w1 = w0, w1
        self.halves = ([_field(bits1[k]) for k in range(8)], [_field(bits2[k]) for k in range(8)])
        self.consts = (c1, c2)
        self.interp = interp


def _field(bits):
    ws = sorted(bits, key=lambda t: abs(t[2]))                     # ascending weight
    n = len(ws)
    if n == 0: return (1, 0, 0, 0, ())
    step = abs(ws[0][2])
    for i in range(n):
        assert abs(ws[i][2]) == step << i, 'non-contiguous field'
        assert (ws[i][2] < 0) == (i == n - 1 and ws[i][2] < 0), 'sign bit not on top'
    if ws[-1][2] < 0: lo, hi = -(step << (n - 1)), (step << (n - 1)) - step
    else: lo, hi = 0, (step << n) - step
    return (step, lo, hi, n, tuple((t[0], t[1]) for t in ws))


def layouts():
    """The distinct layouts of the mode table (payload-type header bits come from the fields themselves)."""
    global _LAYOUTS
    if _LAYOUTS is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rdac_modes.json')
        seen = {}
        for m in json.load(open(path)):
            a, b, v, e = m['a'], m['b'], m['v'], m.get('e', 0)
            top0, top1 = m['payload_top']
            w0 = (a & 6) << 13 if top0 >= 14 else ((a << 13) | (0 if top0 >= 13 else e << 12))
            w1 = (b & 6) << 13 if top1 >= 14 else ((b << 13) | (0 if top1 >= 13 else v << 12))
            bits1 = [[tuple(t) for t in m['bits1'][str(k)]] for k in range(8)]
            bits2 = [[tuple(t) for t in m['bits2'][str(k)]] for k in range(8)]
            interp = [bool(m['interp'][str(k)]) for k in range(8)]
            assert not interp[7], 'sample 7 must be absolute'
            sig = (w0, w1, repr(bits1), repr(bits2), repr(m['consts1']), repr(m['consts2']), repr(interp))
            if sig in seen: continue
            seen[sig] = Layout(w0, w1, bits1, bits2, m['consts1'], m['consts2'], interp)
        _LAYOUTS = list(seen.values())
    return _LAYOUTS


# ---------------------------------------------------------------- scalar reference
def _encode_half(x, half, consts, interp, prev, words, wmap):
    s = [0] * 8
    for k in ORDER:
        pred = consts[k]
        if interp[k]:
            for par in PARENTS[k]: pred += _shar(prev if par == 'p' else s[par])
        p = pred & M16; p = p - 0x10000 if p & 0x8000 else p
        step, lo, hi, n, pos = half[k]
        q = 0
        if n:
            q = (x[k] - p + step // 2) // step * step
            q = lo if q < lo else hi if q > hi else q
            code = q // step
            for i, (wi, b) in enumerate(pos):
                if (code >> i) & 1: words[wmap[wi]] |= 1 << b
        s[k] = (pred + q) & M16
    return s


def encode_frame_layout(x16, state, lay):
    """16 signed samples with one layout -> (6 words, new state, squared error)."""
    words = [lay.w0, lay.w1, 0, 0, 0, 0]
    h1 = _encode_half(x16[:8], lay.halves[0], lay.consts[0], lay.interp, state & M16, words, (0, 2, 4))
    h2 = _encode_half(x16[8:], lay.halves[1], lay.consts[1], lay.interp, h1[7], words, (1, 3, 5))
    out = [v - 0x10000 if v & 0x8000 else v for v in h1 + h2]
    return words, h2[7], sum((a - b) ** 2 for a, b in zip(out, x16))


def encode_frame(x16, state=0):
    """16 signed samples -> (12 bytes, new state, squared error). Tries every layout (slow, exact reference)."""
    best = None
    for lay in layouts():
        words, st, err = encode_frame_layout(x16, state, lay)
        if best is None or err < best[0]:
            best = (err, struct.pack('>6H', *words), st)
            if err == 0: break
    return best[1], best[2], best[0]


def encode_channel_scalar(samples, state=0):
    n = len(samples) // 16
    out = bytearray()
    for u in range(n):
        frame, state, _ = encode_frame(samples[16 * u:16 * u + 16], state)
        out += frame
    return bytes(out), state


# ---------------------------------------------------------------- numpy path
def _w16(a):
    return ((a + 0x8000) & M16) - 0x8000


def _vec_encode(X, prev, lay, want_words=True):
    """X (N,16) int64 samples, prev (N,) int64 16-bit state -> (words (N,6) or None, s15 (N,), err (N,))."""
    N = X.shape[0]
    words = np.zeros((N, 6), np.int64) if want_words else None
    if want_words: words[:, 0] = lay.w0; words[:, 1] = lay.w1
    err = np.zeros(N, np.int64)
    pv = prev & M16
    for h in (0, 1):
        wmap = (0, 2, 4) if h == 0 else (1, 3, 5)
        half, consts = lay.halves[h], lay.consts[h]
        xs = X[:, 8 * h:8 * h + 8]
        s = [None] * 8
        for k in ORDER:
            pred = np.full(N, consts[k], np.int64)
            if lay.interp[k]:
                for par in PARENTS[k]:
                    pred += (_w16(pv if par == 'p' else s[par]) >> 1) & M16
            step, lo, hi, n, pos = half[k]
            if n:
                q = np.floor_divide(xs[:, k] - _w16(pred) + step // 2, step) * step
                np.clip(q, lo, hi, out=q)
                if want_words:
                    code = q // step
                    for i, (wi, b) in enumerate(pos):
                        words[:, wmap[wi]] |= ((code >> i) & 1) << b
                s[k] = (pred + q) & M16
            else:
                s[k] = pred & M16
        out = np.stack([_w16(s[k]) for k in range(8)], axis=1)
        err += ((out - xs) ** 2).sum(axis=1)
        pv = s[7]
    return words, pv, err


def encode_channel(samples, state=0, chunk=32768):
    """One channel (ints, length a multiple of 16) -> (frame bytes, final state). numpy two-pass encoder."""
    if np is None: return encode_channel_scalar(list(samples), state)
    X = np.asarray(samples, dtype=np.int64).reshape(-1, 16)
    lays = layouts()
    out = bytearray()
    for c0 in range(0, X.shape[0], chunk):
        Xc = X[c0:c0 + chunk]
        N = Xc.shape[0]
        # pass 1: score every layout with the input's previous sample 15 standing in for the state
        prev_approx = np.empty(N, np.int64)
        prev_approx[0] = state if c0 == 0 else X[c0 - 1, 15]
        prev_approx[1:] = Xc[:-1, 15]
        errs = np.empty((N, len(lays)), np.int64)
        s15s = np.empty((N, len(lays)), np.int64)
        for li, lay in enumerate(lays):
            _, s15s[:, li], errs[:, li] = _vec_encode(Xc, prev_approx, lay, want_words=False)
        choice = errs.argmin(axis=1)
        # pass 2: exact state = previous frame's absolute sample 15 under its own layout
        s15 = s15s[np.arange(N), choice]
        prev = np.empty(N, np.int64); prev[0] = state; prev[1:] = s15[:-1]
        words = np.zeros((N, 6), np.int64)
        for li, lay in enumerate(lays):
            idx = np.nonzero(choice == li)[0]
            if len(idx) == 0: continue
            w, _, _ = _vec_encode(Xc[idx], prev[idx], lay)
            words[idx] = w
        out += words.astype('>u2').tobytes()
        state = int(s15[-1])
    return bytes(out), state


def encode_units(chans):
    """Channel sample sequences (equal length, multiple of 16) -> unit stream (L frame then R frame per unit)."""
    streams = [encode_channel(ch)[0] for ch in chans]
    if len(streams) == 1: return streams[0]
    n = len(streams[0]) // 12
    if np is not None:
        arrs = [np.frombuffer(s, np.uint8).reshape(n, 12) for s in streams]
        return np.concatenate(arrs, axis=1).tobytes()
    out = bytearray()
    for u in range(n):
        for s in streams: out += s[12 * u:12 * u + 12]
    return bytes(out)


def encode_stream(chans):           # old name
    return encode_units(chans)
