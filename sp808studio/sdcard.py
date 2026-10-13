"""ZuluIDE SD cards: find them (zuluide.ini in the root), list disk images, back an image up, put one back."""
import datetime
import filecmp
import os
import shutil
import string
import sys

MARKER = 'zuluide.ini'


def drives():
    if sys.platform == 'win32':
        return [d + ':\\' for d in string.ascii_uppercase if os.path.exists(d + ':\\')]
    roots = []
    for base in ('/media', '/mnt', '/Volumes', '/run/media'):
        if os.path.isdir(base):
            for a in os.listdir(base):
                p = os.path.join(base, a)
                roots.append(p)
                if os.path.isdir(p) and not os.path.exists(os.path.join(p, MARKER)):
                    roots += [os.path.join(p, b) for b in os.listdir(p)] if os.access(p, os.R_OK) else []
    return roots


def images(root):
    return sorted(f for f in os.listdir(root) if f.lower().endswith(('.img', '.ima', '.iso')))


def find_cards():
    """[{drive, kind, ini, images, free, total}] for every mounted card that carries zuluide.ini."""
    out = []
    for d in drives():
        try:
            if not os.path.exists(os.path.join(d, MARKER)): continue
            u = shutil.disk_usage(d)
            out.append({'drive': d, 'kind': 'ZuluIDE', 'ini': os.path.join(d, MARKER), 'images': images(d),
                        'free': u.free, 'total': u.total})
        except OSError:
            continue
    return out


def pick(cards, drive=None):
    if drive:
        drive = drive.rstrip('\\/') + ('\\' if sys.platform == 'win32' else '/')
        for c in cards:
            if c['drive'].lower() == drive.lower(): return c
        raise ValueError('%s is not a ZuluIDE card (no %s)' % (drive, MARKER))
    if not cards: raise ValueError('no ZuluIDE card found (a drive with %s in its root)' % MARKER)
    if len(cards) > 1: raise ValueError('several cards: %s, choose one with --drive' % ', '.join(c['drive'] for c in cards))
    return cards[0]


def pick_image(card, name=None):
    if name:
        if name not in card['images']: raise ValueError('%s has no image %s (has: %s)' % (card['drive'], name, ', '.join(card['images'])))
        return name
    if not card['images']: raise ValueError('%s holds no disk image' % card['drive'])
    if len(card['images']) > 1: raise ValueError('several images on %s: %s, choose one with --name' % (card['drive'], ', '.join(card['images'])))
    return card['images'][0]


def _copy_verified(src, dst):
    shutil.copyfile(src, dst)
    if not filecmp.cmp(src, dst, shallow=False):
        raise IOError('copy of %s to %s does not verify' % (src, dst))
    return dst


def backup(card, name, dest_dir, stamp=True):
    """Copy an image off the card into dest_dir (name gets a date stamp). Returns the new path."""
    os.makedirs(dest_dir, exist_ok=True)
    stem, ext = os.path.splitext(name)
    out = os.path.join(dest_dir, '%s_%s%s' % (stem, datetime.datetime.now().strftime('%Y-%m-%d_%H%M'), ext) if stamp else name)
    return _copy_verified(os.path.join(card['drive'], name), out)


def put(card, src, name=None, replace=False, backup_dir=None):
    """Copy a disk image onto the card. An existing image of that name is only overwritten with replace=True,
    and then first backed up into backup_dir (if given). Returns (card path, backup path or None)."""
    name = name or os.path.basename(src)
    dst = os.path.join(card['drive'], name)
    bak = None
    if os.path.exists(dst):
        if not replace: raise ValueError('%s exists on the card (use replace)' % name)
        if backup_dir: bak = backup(card, name, backup_dir)
    elif os.path.getsize(src) > card['free']:
        raise ValueError('not enough room on %s' % card['drive'])
    _copy_verified(src, dst)
    return dst, bak


def eject_hint(card):
    return 'Safely remove %s before pulling the card.' % card['drive'].rstrip('\\/')
