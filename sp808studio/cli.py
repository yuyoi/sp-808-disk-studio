"""Command line: info / ls / pads / fx / export-raw / add / rm / install-prg / sdcard."""
import argparse
import os
import sys

from . import __version__, image, vs2


def open_image(path):
    try:
        return image.Image(path)
    except image.FatError as ex:
        sys.exit('%s: %s' % (path, ex))


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB': return '%.1f %s' % (n, unit) if unit != 'B' else '%d B' % n
        n /= 1024.0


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
            if not pads and a.bank is None: continue
            if a.bank is not None and b != a.bank: continue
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
    im.save(backup=not a.no_backup)
    print('added %s (%d bytes at cluster %d)' % (e.name, e.size, e.cluster))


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
    im.delete(e); im.save(backup=not a.no_backup)
    print('deleted', a.path)


def cmd_install_prg(a):
    """Put SP808.PRG (a firmware build) in the root directory, the way the SP-808 expects it."""
    im = open_image(a.image)
    data = open(a.prg, 'rb').read()
    if data[:4] != b'\x00\x10\x00\x00' or len(data) != 8 + 0xC0000: sys.exit('%s does not look like an SP808.PRG' % a.prg)
    e = im.add('SP808.PRG', data, None, replace=True)
    im.save(backup=not a.no_backup)
    print('installed %s as SP808.PRG (%d bytes at cluster %d). Boot the SP-808 with the disk in and answer YES.' % (a.prg, e.size, e.cluster))


def cmd_sdcard(a):
    from . import sdcard
    for c in sdcard.find_cards():
        print('%s  %s  images: %s' % (c['drive'], c['kind'], ', '.join(c['images']) or '-'))


def main(argv=None):
    ap = argparse.ArgumentParser(prog='sp808studio', description='SP-808 Disk Studio %s: Roland SP-808 Zip disk images' % __version__)
    sub = ap.add_subparsers(dest='cmd')
    p = sub.add_parser('info', help='volume + songs summary'); p.add_argument('image'); p.set_defaults(fn=cmd_info)
    p = sub.add_parser('ls', help='list every file'); p.add_argument('image'); p.set_defaults(fn=cmd_ls)
    p = sub.add_parser('pads', help='pad banks'); p.add_argument('image'); p.add_argument('-s', '--song', type=int)
    p.add_argument('-b', '--bank', type=int, help='bank number 0-63'); p.set_defaults(fn=cmd_pads)
    p = sub.add_parser('fx', help='effect patches'); p.add_argument('image'); p.set_defaults(fn=cmd_fx)
    p = sub.add_parser('export-raw', help='copy files out (takes stay compressed)'); p.add_argument('image'); p.add_argument('out')
    p.add_argument('-m', '--match', help='only paths containing this'); p.set_defaults(fn=cmd_export_raw)
    p = sub.add_parser('add', help='add a file to the image'); p.add_argument('image'); p.add_argument('file')
    p.add_argument('-d', '--dir', help='target directory, e.g. SONG0000.VS2'); p.add_argument('-n', '--name')
    p.add_argument('--replace', action='store_true'); p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_add)
    p = sub.add_parser('rm', help='delete a file'); p.add_argument('image'); p.add_argument('path')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_rm)
    p = sub.add_parser('install-prg', help='install a firmware SP808.PRG on the disk'); p.add_argument('image'); p.add_argument('prg')
    p.add_argument('--no-backup', action='store_true'); p.set_defaults(fn=cmd_install_prg)
    p = sub.add_parser('sdcard', help='find ZuluIDE / Zip emulator SD cards'); p.set_defaults(fn=cmd_sdcard)
    a = ap.parse_args(argv)
    if not a.cmd:
        from . import gui
        gui.main()
        return
    a.fn(a)
