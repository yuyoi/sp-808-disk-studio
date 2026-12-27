"""WAV in/out, sample rate conversion and channel conversion (numpy when available)."""
import os
import struct
import wave

try:
    import numpy as np
except ImportError:                       # pragma: no cover
    np = None


def read_wav(path):
    """Any PCM/float WAV -> (channels as lists/arrays of floats in 16-bit range, sample rate)."""
    data = open(path, 'rb').read()
    if data[:4] != b'RIFF' or data[8:12] != b'WAVE': raise ValueError('%s is not a WAV file' % path)
    pos, fmt, raw = 12, None, None
    while pos + 8 <= len(data):
        cid, size = data[pos:pos + 4], struct.unpack_from('<I', data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + size]
        if cid == b'fmt ': fmt = body
        elif cid == b'data': raw = body
        pos += 8 + size + (size & 1)
    if fmt is None or raw is None: raise ValueError('%s: no fmt/data chunk' % path)
    tag, nch, rate, _br, align, bits = struct.unpack_from('<HHIIHH', fmt)
    if tag == 0xFFFE and len(fmt) >= 26: tag = struct.unpack_from('<H', fmt, 24)[0]
    bps = bits // 8
    n = len(raw) // (bps * nch)
    raw = raw[:n * bps * nch]
    if tag == 1 and bits == 8:
        x = (np.frombuffer(raw, np.uint8).astype(np.float64) - 128) * 256 if np else [(b - 128) * 256 for b in raw]
    elif tag == 1 and bits == 16:
        x = np.frombuffer(raw, '<i2').astype(np.float64) if np else list(struct.unpack('<%dh' % (n * nch), raw))
    elif tag == 1 and bits == 24:
        if np:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
            x = (((b[:, 2] << 24) | (b[:, 1] << 16) | (b[:, 0] << 8)) >> 8).astype(np.float64) / 256.0
        else:
            x = [struct.unpack('<i', raw[i:i + 3] + (b'\xff' if raw[i + 2] & 0x80 else b'\0'))[0] / 256.0 for i in range(0, len(raw), 3)]
    elif tag == 1 and bits == 32:
        x = np.frombuffer(raw, '<i4').astype(np.float64) / 65536.0 if np else [v / 65536.0 for v in struct.unpack('<%di' % (n * nch), raw)]
    elif tag == 3 and bits == 32:
        x = np.frombuffer(raw, '<f4').astype(np.float64) * 32768.0 if np else [v * 32768.0 for v in struct.unpack('<%df' % (n * nch), raw)]
    elif tag == 3 and bits == 64:
        x = np.frombuffer(raw, '<f8') * 32768.0 if np else [v * 32768.0 for v in struct.unpack('<%dd' % (n * nch), raw)]
    else:
        raise ValueError('%s: unsupported WAV format (tag %d, %d bits)' % (path, tag, bits))
    if np: chans = [x[c::nch] for c in range(nch)]
    else: chans = [x[c::nch] for c in range(nch)]
    return chans, rate


def write_wav(path, chans, rate=44100):
    """Channel sample sequences (ints) -> 16-bit PCM WAV."""
    n = min(len(c) for c in chans)
    with wave.open(path, 'wb') as w:
        w.setnchannels(len(chans)); w.setsampwidth(2); w.setframerate(rate)
        if np:
            a = np.stack([np.asarray(c[:n]) for c in chans], axis=1)
            w.writeframes(np.clip(np.rint(a), -32768, 32767).astype('<i2').tobytes())
        else:
            import array
            inter = array.array('h')
            for i in range(n):
                for c in chans: inter.append(max(-32768, min(32767, int(round(c[i])))))
            w.writeframes(inter.tobytes())


def mix(chans, nout):
    """Channel count conversion: any -> mono (average) or stereo (first two, mono duplicated)."""
    if nout == 1:
        if len(chans) == 1: return chans
        if np: return [sum(np.asarray(c, dtype=np.float64) for c in chans) / len(chans)]
        return [[sum(c[i] for c in chans) / len(chans) for i in range(len(chans[0]))]]
    if len(chans) == 1: return [chans[0], chans[0]]
    return chans[:2]


def resample(x, src, dst, taps=32):
    """Windowed-sinc sample rate conversion (Kaiser window, anti-aliased when going down). Linear without numpy."""
    if src == dst: return x
    if np is None:
        r = src / dst; n = int(len(x) * dst / src); out = []
        for j in range(n):
            t = j * r; i = int(t); f = t - i
            a = x[i]; b = x[i + 1] if i + 1 < len(x) else a
            out.append(a + (b - a) * f)
        return out
    x = np.asarray(x, dtype=np.float64)
    r = src / dst
    n = int(len(x) * dst / src)
    fc = min(1.0, dst / src)
    K = taps // 2
    xp = np.concatenate([np.zeros(K), x, np.zeros(K + 1)])
    win = np.kaiser(2 * K, 8.0)
    out = np.empty(n)
    for j0 in range(0, n, 65536):
        j = np.arange(j0, min(n, j0 + 65536))
        t = j * r
        i0 = np.floor(t).astype(np.int64)
        offs = np.arange(-K + 1, K + 1)
        idx = i0[:, None] + offs[None, :]
        h = np.sinc((idx - t[:, None]) * fc) * fc * win[None, :]
        out[j0:j0 + len(j)] = (xp[idx + K] * h).sum(axis=1)
    return out


def to_int16(x):
    if np: return np.clip(np.rint(np.asarray(x, dtype=np.float64)), -32768, 32767).astype(np.int64)
    return [max(-32768, min(32767, int(round(v)))) for v in x]


def pad16(chans, mult=16):
    """Zero-pad to a multiple of 16 frames (one R-DAC frame)."""
    n = max(len(c) for c in chans)
    m = (n + mult - 1) // mult * mult
    if np: return [np.concatenate([np.asarray(c, dtype=np.int64), np.zeros(m - len(c), np.int64)]) for c in chans]
    return [list(c) + [0] * (m - len(c)) for c in chans]


def import_many(song, paths, bank, pad, mono=None, play='GATE', level=100, say=print):
    """WAV files -> new takes on the free pads from bank / pad (0-based) on. Returns [(path, PadEntry)]. Checks pads and room first."""
    free = [(b, p) for b in range(bank, 64) for p in range(16) if (b, p) >= (bank, pad) and song.pads[b][p].empty]
    if len(free) < len(paths): raise ValueError('only %d free pads from bank %d pad %d on, %d files' % (len(free), bank + 1, pad + 1, len(paths)))
    out = []
    for path, (b, p) in zip(paths, free):
        chans, m = prepare(path, mono)
        wave, units = song.add_take(chans, m)
        e = song.set_pad(b, p, wave, units, m, play, level)
        say('%s -> bank %d pad %d, %s, %.2f s' % (os.path.basename(path), b + 1, p + 1, 'mono' if m else 'stereo', e.seconds))
        out.append((path, e))
    return out


def prepare(path, mono=None, rate=44100):
    """WAV file -> (int16 channel arrays ready for R-DAC, mono flag). mono None = keep the file's channel count."""
    chans, src = read_wav(path)
    if mono is None: mono = len(chans) == 1
    chans = mix(chans, 1 if mono else 2)
    chans = [to_int16(resample(c, src, rate)) for c in chans]
    return pad16(chans), mono
