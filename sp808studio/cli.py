"""Command line. Banks are 1-64 and pads 1-16, like the SP-808 shows them."""
import argparse
import os
import sys

from . import __version__, folder, image, vs2


def open_image(path):
    try:
        return folder.open_disk(path)
    except (image.FatError, OSError) as ex:
        sys.exit('%s: %s' % (path, ex))


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB': return '%.1f %s' % (n, unit) if unit != 'B' else '%d B' % n
        n /= 1024.0


def pick_song(im, number):
    songs = vs2.songs(im)
    if not songs: sys.exit('no SONGnnnn.VS2 directory in this image')
    if number is None:
        if len(songs) > 1: print('note: several songs, using %s (choose with --song)' % songs[0].name)
        return songs[0]
    for s in songs:
        if s.name == 'SONG%04d.VS2' % number: return s
    sys.exit('no song %d (have %s)' % (number, ', '.join(s.name for s in songs)))


def bank_pad(a):
    if not 1 <= a.bank <= 64: sys.exit('bank must be 1-64')
    if not 1 <= a.pad <= 16: sys.exit('pad must be 1-16')
    return a.bank - 1, a.pad - 1


def cmd_info(a):
    im = open_image(a.image)
    i = im.info()
    print('%s: %s, label %r, %d clusters of %d bytes, %s free of %s' % (
        a.image, i['fat'], i['label'], i['clusters'], i['cluster_bytes'], human(i['free_bytes']), human(i['size'])))
    for s in vs2.songs(im):
        used = s.used_pads()
        print('  %s %r: %d pads used in %d banks, %d takes (%d orphan), %s of takes' % (
            s.name, s.title, len(used), len({p.bank for p in used}), len(s.takes()), len(s.orphan_takes()),
            human(sum(s.files['TAKE%04d.VS2' % t].size for t in s.takes()))))


def cmd_ls(a):
    im = open_image(a.image)
    for path, e in im.walk():
        print('%-9s %10s  %s' % ('<dir>' if e.is_dir else '', '' if e.is_dir else e.size, path))


def cmd_pads(a):
    im = open_image(a.image)
    for s in vs2.songs(im):
        if a.song is not None and s.name != 'SONG%04d.VS2' % a.song: continue
        print('%s %r' % (s.name, s.title))
        for b in range(64):
            pads = [p for p in s.pads[b] if not p.empty]
            if a.bank is not None and b != a.bank - 1: continue
            if not pads and a.bank is None: continue
            print('  bank %2d %r' % (b + 1, s.bank_names[b].rstrip()))
            for p in pads:
                print('    pad %2d: wave %4d  %-6s %6.2f s  loop %-9s play %-7s level %3d' % (
                    p.pad + 1, p.wave, 'mono' if p.mono else 'stereo', p.seconds, p.loop_mode, p.play_mode, p.level))


def cmd_fx(a):
    im = open_image(a.image)
    for s in vs2.songs(im):
        print(s.name)
        for i, (alg, name, _raw) in enumerate(vs2.fx_patches(s)):
            print('  patch %3d: algorithm %2d  %s' % (i, alg, name))


def cmd_export_raw(a):
    """Copy files out of the image (takes are still R-DAC compressed)."""
    im = open_image(a.image)
    os.makedirs(a.out, exist_ok=True)
    n = 0
    for path, e in im.walk():
        if e.is_dir: continue
        if a.match and a.match.upper() not in path.upper(): continue
        dst = os.path.join(a.out, *path.strip('/').split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, 'wb') as f: f.write(im.read(e))
        n += 1
    print('wrote %d files to %s' % (n, a.out))


def cmd_add(a):
    im = open_image(a.image)
    parent = None
    if a.dir:
        parent = im.find(a.dir)
        if parent is None or not parent.is_dir: sys.exit('no directory %s' % a.dir)
    data = open(a.file, 'rb').read()
    e = im.add(a.name or os.path.basename(a.file), data, parent, replace=a.replace)
    save(im, a)
    print('added %s (%d bytes)' % (e.name, e.size))


def cmd_rm(a):
    im = open_image(a.image)
    parent = None
    if '/' in a.path.strip('/'):
        d, _, name = a.path.strip('/').rpartition('/')
        parent = im.find(d)
    else:
        name = a.path.strip('/')
    e = im.find(name, parent)
    if e is None: sys.exit('not found: %s' % a.path)
    im.delete(e); save(im, a)
    print('deleted', a.path)


def cmd_install_prg(a):
    """Put SP808.PRG (a firmware build) in the root directory, the way the SP-808 expects it."""
    im = open_image(a.image)
    data = open(a.prg, 'rb').read()
    if data[:4] != b'\x00\x10\x00\x00' or len(data) != 8 + 0xC0000: sys.exit('%s does not look like an SP808.PRG' % a.prg)
    e = im.add('SP808.PRG', data, None, replace=True)
    save(im, a)
    print('installed %s as SP808.PRG (%d bytes). Boot the SP-808 with the disk in and answer YES.' % (a.prg, e.size))


def cmd_export(a):
    """Decode pads (or whole takes) to WAV."""
    from . import audio
    im = open_image(a.image)
    os.makedirs(a.out, exist_ok=True)
    for s in vs2.songs(im):
        if a.song is not None and s.name != 'SONG%04d.VS2' % a.song: continue
        items = []
        if a.takes:
            for t in s.takes():
                items.append(('%s_take%04d.wav' % (s.name[:8], t), s.take_bytes(t), 0, s.take_units(t) or None, s.waves[t].mono))
        else:
            for p in s.used_pads():
                if a.bank is not None and p.bank != a.bank - 1: continue
                if a.pad is not None and p.pad != a.pad - 1: continue
                items.append(('%s_bank%02d_pad%02d.wav' % (s.name[:8], p.bank + 1, p.pad + 1), s.take_bytes(p.wave), p.start, p.end, p.mono))
        for name, data, start, end, mono in items:
            chans, damage = vs2.read_pad_audio(data, start, end, mono)
            path = os.path.join(a.out, name)
            audio.write_wav(path, chans, vs2.RATE)
            print('wrote %s (%.2f s, %s)' % (path, len(chans[0]) / vs2.RATE, 'mono' if mono else 'stereo'))
            if damage: print('  ! ' + vs2.damage_text(damage))


def cmd_import(a):
    """WAV -> new take + pad."""
    from . import audio
    im = open_image(a.image)
    s = pick_song(im, a.song)
    b, p = bank_pad(a)
    if len(a.wav) > 1 or a.next_free: return import_several(a, im, s, b, p)
    a.wav = a.wav[0]
    mono = True if a.mono else (False if a.stereo else None)
    chans, mono = audio.prepare(a.wav, mono, vs2.RATE)
    secs = len(chans[0]) / vs2.RATE
    if a.max_seconds and secs > a.max_seconds: sys.exit('%.1f s is longer than --max-seconds %g' % (secs, a.max_seconds))
    need = (vs2.LEAD + len(chans[0]) // 16) * (12 if mono else 24)
    if need > im.free_bytes(): sys.exit('not enough room: %s needed, %s free' % (human(need), human(im.free_bytes())))
    old = s.pads[b][p]
    pad = s.add_sample(b, p, chans, mono, a.play, a.level); wave = pad.wave
    if a.replace_take and not old.empty and old.wave not in s.waves_in_use():
        s.delete_take(old.wave); print('deleted the old take %d of that pad' % old.wave)
    save(im, a)
    print('imported %s -> %s bank %d pad %d: %s, wave %d (TAKE%04d.VS2, %.2f s), %s free' % (
        a.wav, s.name, a.bank, a.pad, 'mono' if mono else 'stereo', wave, wave, pad.seconds, human(im.free_bytes())))


def import_several(a, im, s, b, p):
    from . import audio
    try:
        audio.import_many(s, a.wav, b, p, True if a.mono else (False if a.stereo else None), a.play, a.level)
        save(im, a)
    except (ValueError, OSError, image.FatError) as ex:
        sys.exit('%s\nnothing was written' % ex)
    print('imported %d files, %s free' % (len(a.wav), human(im.free_bytes())))


def save(im, a):
    im.save(backup=not a.no_backup)
    if getattr(im, 'last_backup', None): print('old files kept in', im.last_backup)


def cmd_drives(a):
    """SP-808 partitions of an SD / CF card that this computer has mounted."""
    found = folder.find_disks()
    if not found: print('no SP-808 card found (a drive with %s in it)' % folder.SONGLIST)
    for d in found:
        print('%s  %-11s  %s free of %s%s' % (d['path'], d['label'], human(d['free']), human(d['total']), '' if d['ready'] else '  (empty: open it on the SP-808 once first)'))


def cmd_pad(a):
    """Edit a pad: level, play mode, or clear it."""
    im = open_image(a.image)
    s = pick_song(im, a.song)
    b, p = bank_pad(a)
    pad = s.pads[b][p]
    if a.clear:
        if pad.empty: sys.exit('pad %d/%d is already empty' % (a.bank, a.pad))
        s.clear_pad(b, p)
        if a.delete_take and pad.wave not in s.waves_in_use(): s.delete_take(pad.wave); print('deleted take %d' % pad.wave)
        print('cleared bank %d pad %d' % (a.bank, a.pad))
    else:
        if pad.empty: sys.exit('pad %d/%d is empty' % (a.bank, a.pad))
        if a.level is not None: pad.level = max(0, min(127, a.level))
        if a.play: pad.flags = (pad.flags & ~0x0C) | vs2.PLAY_BITS[a.play.upper()[:4]]
        s.write_pads()
        print('bank %d pad %d: %s' % (a.bank, a.pad, pad))
    save(im, a)


def cmd_clear_bank(a):
    """Empty a whole bank; the takes stay until `clean`."""
    im = open_image(a.image); s = pick_song(im, a.song)
    if not 1 <= a.bank <= 64: sys.exit('bank must be 1-64')
    n = s.clear_bank(a.bank - 1)
    if not n: sys.exit('bank %d is already empty' % a.bank)
    save(im, a); print('cleared bank %d (%d pads); the takes are still there, `clean` frees their space' % (a.bank, n))


def cmd_clean(a):
    im = open_image(a.image)
    total = 0
    for s in vs2.songs(im):
        orphans = s.orphan_takes()
        size = sum(s.files['TAKE%04d.VS2' % t].size for t in orphans)
        total += size
        print('%s: %d orphan takes, %s%s' % (s.name, len(orphans), human(size), '' if orphans else ''))
        if orphans and not a.dry_run: s.clean()
    if a.dry_run: print('dry run: nothing deleted')
    else:
        save(im, a); print('freed %s, now %s free' % (human(total), human(im.free_bytes())))


def cmd_sdcard(a):
    from . import sdcard
    cards = sdcard.find_cards()
    if a.action == 'list' or not a.action:
        if not cards: print('no ZuluIDE card found (looks for %s in a drive root)' % sdcard.MARKER)
        for c in cards:
            print('%s  %s  %s free  images: %s' % (c['drive'], c['kind'], human(c['free']), ', '.join(c['images']) or '-'))
        return
    try:
        c = sdcard.pick(cards, a.drive)
        if a.action == 'backup':
            name = sdcard.pick_image(c, a.name)
            out = sdcard.backup(c, name, a.dest)
            print('backed up %s%s -> %s (verified)' % (c['drive'], name, out))
        elif a.action == 'put':
            dst, bak = sdcard.put(c, a.src, a.name, a.replace, a.backup_dir)
            if bak: print('old image backed up to', bak)
            print('wrote %s (verified). %s' % (dst, sdcard.eject_hint(c)))
    except (ValueError, IOError) as ex:
        sys.exit(str(ex))


def main(argv=None):
    ap = argparse.ArgumentParser(prog='sp808studio', description='SP-808 Disk Studio %s: Roland SP-808 Zip disk images' % __version__)
    sub = ap.add_subparsers(dest='cmd')
    p = sub.add_parser('info', help='volume + songs summary'); p.add_argument('image'); p.set_defaults(fn=cmd_info)
    p = sub.add_parser('drives', help='SP-808 partitions of an SD / CF card in this computer'); p.set_defaults(fn=cmd_drives)
    p = sub.add_parser('ls', help='list every file'); p.add_argument('image'); p.set_defaults(fn=cmd_ls)
    p = sub.add_parser('pads', help='pad banks'); p.add_argument('image'); p.add_argument('-s', '--song', type=int)
    p.add_argument('-b', '--bank', type=int, help='bank 1-64'); p.set_defaults(fn=cmd_pads)
    p = sub.add_parser('fx', help='effect patches'); p.add_argument('image'); p.set_defaults(fn=cmd_fx)
    p = sub.add_parser('export', help='decode pads (or --takes) to WAV'); p.add_argument('image'); p.add_argument('out')
    p.add_argument('-s', '--song', type=int); p.add_argument('-b', '--bank', type=int, help='bank 1-64'); p.add_argument('-p', '--pad', type=int, help='pad 1-16')
    p.add_argument('--takes', action='store_true', help='whole takes instead of pads'); p.set_defaults(fn=cmd_export)
    p = sub.add_parser('import', help='WAV -> new take on a pad'); p.add_argument('image', help='image file, or the drive letter of an SD / CF card partition'); p.add_argument('wav', nargs='+')
    p.add_argument('--next-free', action='store_true', help='start at the first free pad from this one on (always so with several files)')
    p.add_argument('-b', '--bank', type=int, required=True, help='bank 1-64'); p.add_argument('-p', '--pad', type=int, required=True, help='pad 1-16')
    p.add_argument('-s', '--song', type=int); g = p.add_mutually_exclusive_group()
    g.add_argument('--mono', action='store_true', help='mix down to mono'); g.add_argument('--stereo', action='store_true', help='force stereo')
    p.add_argument('--play', default='GATE', choices=['GATE', 'TRIG', 'DRUM'], help='pad play mode'); p.add_argument('--level', type=int, default=100)
    p.add_argument('--max-seconds', type=float, default=0, help='refuse longer files (0 = no limit)')
    p.add_argument('--replace-take', action='store_true', help='delete the pad\'s old take if nothing else uses it')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_import)
    p = sub.add_parser('pad', help='edit a pad (level, play mode) or --clear it'); p.add_argument('image')
    p.add_argument('-b', '--bank', type=int, required=True); p.add_argument('-p', '--pad', type=int, required=True); p.add_argument('-s', '--song', type=int)
    p.add_argument('--level', type=int); p.add_argument('--play', choices=['GATE', 'TRIG', 'DRUM']); p.add_argument('--clear', action='store_true')
    p.add_argument('--delete-take', action='store_true', help='with --clear: also delete the take if no other pad uses it')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_pad)
    p = sub.add_parser('clear-bank', help='empty all 16 pads of a bank (the takes stay until clean)'); p.add_argument('image')
    p.add_argument('-b', '--bank', type=int, required=True); p.add_argument('-s', '--song', type=int)
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_clear_bank)
    p = sub.add_parser('clean', help='delete takes no pad uses'); p.add_argument('image'); p.add_argument('--dry-run', action='store_true')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_clean)
    p = sub.add_parser('export-raw', help='copy files out (takes stay compressed)'); p.add_argument('image'); p.add_argument('out')
    p.add_argument('-m', '--match', help='only paths containing this'); p.set_defaults(fn=cmd_export_raw)
    p = sub.add_parser('add', help='add a file to the image'); p.add_argument('image'); p.add_argument('file')
    p.add_argument('-d', '--dir', help='target directory, e.g. SONG0000.VS2'); p.add_argument('-n', '--name')
    p.add_argument('--replace', action='store_true'); p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_add)
    p = sub.add_parser('rm', help='delete a file'); p.add_argument('image'); p.add_argument('path')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_rm)
    p = sub.add_parser('install-prg', help='install a firmware SP808.PRG on the disk'); p.add_argument('image'); p.add_argument('prg')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_install_prg)
    p = sub.add_parser('sdcard', help='ZuluIDE SD card: list / backup / put'); p.set_defaults(fn=cmd_sdcard)
    ss = p.add_subparsers(dest='action')
    ss.add_parser('list', help='find cards and their images')
    q = ss.add_parser('backup', help='copy an image off the card'); q.add_argument('dest', help='folder to copy into')
    q.add_argument('--drive'); q.add_argument('--name', help='image file name on the card')
    q = ss.add_parser('put', help='copy an image onto the card'); q.add_argument('src'); q.add_argument('--drive'); q.add_argument('--name')
    q.add_argument('--replace', action='store_true', help='overwrite an existing image of that name')
    q.add_argument('--backup-dir', help='with --replace: back the old image up here first')
    a = ap.parse_args(argv)
    if not a.cmd:
        from . import gui
        gui.main()
        return
    try: a.fn(a)
    except (image.FatError, OSError, ValueError) as ex: sys.exit(str(ex))
