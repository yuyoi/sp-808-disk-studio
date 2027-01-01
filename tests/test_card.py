"""Import onto a mounted card, on a made-up SP-808 partition in a temporary folder (no Roland data).
usage: python tests/test_card.py"""
import contextlib, io, math, os, random, struct, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from sp808studio import audio, cli, folder, image, rdac, vs2

bad = 0


def check(ok, what):
    global bad
    bad += not ok; print('OK  ' if ok else 'FAIL', what)


def make(root):
    """What the SP-808's FORMAT leaves behind, as far as this tool reads it."""
    song = os.path.join(root, 'SONG0000.VS2'); os.makedirs(song)
    def put(p, d):
        with open(p, 'wb') as f: f.write(d)
    put(os.path.join(root, 'SONGLIST.VS2'), bytes(322))
    put(os.path.join(song, 'SAMPLE__.VS2'), vs2.PadEntry().pack() * 1024)
    put(os.path.join(song, 'WAVELIST.VS2'), b'\0\0' + bytes.fromhex('0000ffffffff0000') * 2048)
    put(os.path.join(song, 'PADBANK_.VS2'), (b' ' * 10 + bytes(6)) * 64)


def tree(root):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            with open(os.path.join(d, f), 'rb') as h: out[os.path.relpath(os.path.join(d, f), root).replace('\\', '/')] = h.read()
    return out


def sine(path, secs, freq, nch, rate=44100):
    n = int(secs * rate); x = [12000 * math.sin(2 * math.pi * freq * i / rate) for i in range(n)]
    audio.write_wav(path, [x] * nch, rate); return x


def refused(f):
    try: f()
    except (image.FatError, ValueError, OSError) as ex: return str(ex)
    return ''


def main():
    with tempfile.TemporaryDirectory() as t:
        card, back = os.path.join(t, 'card'), os.path.join(t, 'backups'); os.makedirs(card); make(card); before = tree(card)
        a, b, c = (os.path.join(t, n) for n in ('kick.wav', 'pad.wav', 'odd.wav'))
        sine(a, .3, 110, 1); x = sine(b, 2.5, 440, 2); sine(c, .2, 220, 1, 48000)

        d = folder.FolderDisk(card, back); s = vs2.songs(d)[0]
        audio.import_many(s, [a, b, c], 0, 14, say=lambda m: None)
        check(tree(card) == before, 'nothing on the card before Save')
        d.save(); now = tree(card); s = vs2.songs(folder.FolderDisk(card, back))[0]
        check([(p.bank, p.pad, p.wave, p.mono) for p in s.used_pads()] == [(0, 14, 0, True), (0, 15, 1, False), (1, 0, 2, True)], 'three files on the next free pads, over the bank edge')
        w = now['SONG0000.VS2/WAVELIST.VS2']
        check(w[:2] == b'\0\3' and len(w) == 16386 and [w[2 + 8 * i:8 + 8 * i].hex() for i in range(4)] == ['8000ffffffff', '0000ffffffff', '8000ffffffff', '0000ffffffff'], 'wave list: 3 takes, clusters left to the SP-808')
        check(all(len(now['SONG0000.VS2/TAKE%04d.VS2' % i]) % 32768 == 0 for i in range(3)) and s.take_units(1) == s.pads[0][15].end == vs2.LEAD + math.ceil(len(x) / 16), 'takes are whole 32 KB blocks, length right')
        p = s.pads[0][15]; y = vs2.decode_take(s.take_bytes(1), p.start, p.end, False)
        check(all((q.start, q.loop, q.rec_start) == (vs2.LEAD,) * 3 and not any(any(ch) for ch in vs2.decode_take(s.take_bytes(q.wave), 0, q.start, q.mono)) for q in s.used_pads()), 'every take starts with silence, the pad starts after it')
        noise = sum((y[0][i] - x[i]) ** 2 for i in range(len(x))) / sum(v * v for v in x)
        check(noise < 1e-5 and y[0] == y[1], 'the stereo take decodes to the WAV again (%.0f dB)' % (10 * math.log10(noise or 1e-20)))
        check(tree(d.last_backup) == {k: before[k] for k in ('SONG0000.VS2/SAMPLE__.VS2', 'SONG0000.VS2/WAVELIST.VS2')}, 'old pad table and wave list are in the backup')

        # a take with a block the recorder never wrote (random old card data in block 1 of 2+)
        raw = bytearray(s.take_bytes(1)); raw[32768:65536] = random.Random(4).randbytes(32768); good = vs2.read_pad_audio(s.take_bytes(1), p.start, p.end, False)
        check(good == (y, []), 'a sound take: exported as before, no damage reported')
        check('not decodable' in refused(lambda: vs2.decode_take(bytes(raw), p.start, p.end, False)), 'junk in a take: the plain decoder refuses it')
        z, spans = vs2.read_pad_audio(bytes(raw), p.start, p.end, False); i, j = ((k * 1365 - p.start) * 16 for k in (1, 2))
        check(spans == [(i / 44100, j / 44100)] and len(z[0]) == len(y[0]) and z[0][:i] == y[0][:i] and not any(z[0][i:j]) and not any(z[1][i:j]) and z[0][j + 256:] == y[0][j + 256:],
              'export: that half second is silent and named (%s), the rest is as recorded' % vs2.damage_text(spans))

        key = next(k for k in range(256) if k not in rdac._load()); raw = bytearray(s.take_bytes(1)); o = 32768 + 24 * 100; struct.pack_into('>HH', raw, o, key >> 4 << 12, (key & 15) << 12)
        z, spans = vs2.read_pad_audio(bytes(raw), p.start, p.end, False); i = (1465 - p.start) * 16
        check(spans == [(i / 44100, (i + 16) / 44100)] and not any(z[0][i:i + 16]) and any(z[0][i - 16:i]) and z[0][i + 272:] == y[0][i + 272:], 'one unknown unit: only those 16 samples are silent')

        # things that go wrong
        for fail in ('TAKE0004', 'WAVELIST', 'SAMPLE__'):
            d = folder.FolderDisk(card, back); s = vs2.songs(d)[0]; audio.import_many(s, [a, c], 0, 0, say=lambda m: None); put = d._put; n = [0]
            def broken(rel, data):
                if fail in rel and not n[0]:
                    n[0] = 1; put(rel, data[:100]); raise IOError('card pulled')
                put(rel, data)
            d._put = broken
            check(refused(d.save) == 'card pulled' and tree(card) == now, 'write error in %s: the card is as before' % fail)
        d = folder.FolderDisk(card, back); s = vs2.songs(d)[0]; audio.import_many(s, [a], 0, 0, say=lambda m: None)
        f = os.path.join(card, 'SONG0000.VS2', 'SAMPLE__.VS2')
        with open(f, 'r+b') as h: h.seek(40); h.write(b'x')
        mid = tree(card); check('has changed' in refused(d.save) and tree(card) == mid, 'card changed since it was opened: refused, nothing written')
        with open(f, 'wb') as h: h.write(now['SONG0000.VS2/SAMPLE__.VS2'])
        d = folder.FolderDisk(card, back); s = vs2.songs(d)[0]; d.free_bytes = lambda: 40000
        check('not enough room' in refused(lambda: s.add_take(audio.prepare(b)[0])), 'card full: refused')
        check('free pads' in refused(lambda: audio.import_many(s, [a] * 3, 63, 14)), 'more files than free pads: refused')
        d = folder.FolderDisk(card, back); s = vs2.songs(d)[0]; s.clear_pad(0, 15); gone = s.clean(); wave, units = s.add_take(audio.prepare(a)[0]); s.set_pad(0, 0, wave, units, True); d.save(); after = tree(card)
        check(gone == [1] and wave == 1 and after['SONG0000.VS2/WAVELIST.VS2'][:2] == b'\0\3' and tree(d.last_backup)['SONG0000.VS2/TAKE0001.VS2'] == now['SONG0000.VS2/TAKE0001.VS2'], 'deleted take: in the backup, its number is used again')
        d = folder.FolderDisk(card, back); s = vs2.songs(d)[0]; s.clear_pad(0, 0); s.clean(); d.save()
        check('SONG0000.VS2/TAKE0001.VS2' not in tree(card) and tree(card)['SONG0000.VS2/WAVELIST.VS2'][:2] == b'\0\2', 'clean deletes the file, 2 takes left')
        os.makedirs(os.path.join(t, 'empty')); check('LAB > PARTITIONS' in refused(lambda: folder.FolderDisk(os.path.join(t, 'empty'))), 'partition without song files: says what to do')
        folder.default_backup_dir = lambda: back; o = io.StringIO()
        with contextlib.redirect_stdout(o): cli.main(['import', card, a, c, '-b', '5', '-p', '1']); cli.main(['pads', card]); cli.main(['info', card])
        was = tree(card)
        with contextlib.redirect_stdout(o): cli.main(['clear-bank', card, '-b', '5'])
        now2 = tree(card); s = vs2.songs(folder.FolderDisk(card, back))[0]; i = 4 * 16 * 32
        check('cleared bank 5 (2 pads)' in o.getvalue() and not [p for p in s.used_pads() if p.bank == 4] and [p for p in s.used_pads() if p.bank != 4], 'clear a whole bank: its pads are empty, the other banks are not')
        T = 'SONG0000.VS2/SAMPLE__.VS2'; check({k for k in was if was[k] != now2.get(k)} == {T} and was.keys() == now2.keys() and was[T][:i] + was[T][i + 512:] == now2[T][:i] + now2[T][i + 512:] and now2[T][i:i + 512] == vs2.PadEntry().pack() * 16, 'only those 16 entries of the pad table changed, every take is still there')
        try: cli.main(['clear-bank', card, '-b', '5']); again = ''
        except SystemExit as ex: again = str(ex)
        check('already empty' in again and tree(card) == now2, 'an empty bank: says so, nothing written')
        check('imported 2 files' in o.getvalue() and 'bank  5' in o.getvalue(), 'the same from the command line')

        # an image with several partitions
        part = 40000; vol = bytearray(part * 512); struct.pack_into('<3s8sHBHBHHBHHHI', vol, 0, b'\xeb\x3c\x90', b'TEST    ', 512, 64, 1, 2, 512, part, 0xF8, 3, 63, 255, 0)
        img = bytearray(63 * 512) + vol + vol; img[510:512] = b'\x55\xaa'
        for i in range(2): struct.pack_into('<BI', img, 0x1BE + 16 * i + 4, 6, 0); struct.pack_into('<II', img, 0x1BE + 16 * i + 8, 63 + i * part, part)
        im = image.Image(data=img, part=2); im.add('X.BIN', b'hello'); one = image.Image(data=im.img)
        check(len(one.volumes) == 2 and one.listdir() == [] and im.find('X.BIN') is not None, 'image: partition 2 written, partition 1 untouched')
        check('no partition 3' in refused(lambda: image.Image(data=img, part=3)), 'image: partition 3 does not exist')
    print('ALL OK' if not bad else '%d FAILED' % bad); sys.exit(bool(bad))


if __name__ == '__main__': main()
