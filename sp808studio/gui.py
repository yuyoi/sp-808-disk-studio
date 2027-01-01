"""tkinter front end: open a Zip image or a partition of an SD / CF card, browse songs / banks / pads, export and import WAVs, edit pads, clean,
install firmware, talk to the ZuluIDE SD card."""
import os
import sys
import tempfile
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import __version__, audio, folder, vs2

try:
    import winsound
except ImportError:          # pragma: no cover
    winsound = None


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('SP-808 Disk Studio %s' % __version__)
        self.geometry('980x640')
        self.im = None
        self.songs = []
        self.damage = []
        self.dirty = False
        self.busy = False
        self._build()
        if len(sys.argv) > 1 and os.path.exists(sys.argv[1]): self.open_image(sys.argv[1])

    # ------------------------------------------------------------ layout
    def _build(self):
        bar = ttk.Frame(self); bar.pack(fill='x', padx=6, pady=4)
        for text, cmd in (('Open SP-808 card…', self.card_dialog), ('Open image…', self.ask_open), ('Save', self.save), ('Save as…', self.save_as),
                          ('Install firmware…', self.install_prg), ('Clean orphan takes', self.clean), ('ZuluIDE card…', self.sd_dialog)):
            ttk.Button(bar, text=text, command=cmd).pack(side='left', padx=2)
        self.status = ttk.Label(bar, text='nothing open'); self.status.pack(side='right')

        body = ttk.Panedwindow(self, orient='horizontal'); body.pack(fill='both', expand=True, padx=6, pady=4)
        left = ttk.Frame(body); body.add(left, weight=3)
        self.tree = ttk.Treeview(left, columns=('len', 'mode', 'play', 'level', 'wave'), selectmode='browse')
        self.tree.heading('#0', text='song / bank / pad'); self.tree.column('#0', width=260)
        for c, t, w in (('len', 'length', 70), ('mode', 'mono/st', 60), ('play', 'play', 70), ('level', 'level', 50), ('wave', 'take', 50)):
            self.tree.heading(c, text=t); self.tree.column(c, width=w, anchor='center')
        sb = ttk.Scrollbar(left, orient='vertical', command=self.tree.yview); self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side='left', fill='both', expand=True); sb.pack(side='right', fill='y')
        self.tree.bind('<<TreeviewSelect>>', self.on_select)

        right = ttk.Frame(body); body.add(right, weight=2)
        self.detail = ttk.Label(right, text='select a pad', justify='left', anchor='nw'); self.detail.pack(fill='x', pady=4)
        f = ttk.Frame(right); f.pack(fill='x')
        ttk.Label(f, text='level').grid(row=0, column=0, sticky='w'); self.level = tk.IntVar(value=100)
        ttk.Spinbox(f, from_=0, to=127, textvariable=self.level, width=6).grid(row=0, column=1, sticky='w')
        ttk.Label(f, text='play').grid(row=1, column=0, sticky='w'); self.play = tk.StringVar(value='GATE')
        ttk.Combobox(f, textvariable=self.play, values=['GATE', 'TRIG', 'DRUM'], state='readonly', width=8).grid(row=1, column=1, sticky='w')
        ttk.Button(f, text='Apply to pad', command=self.apply_pad).grid(row=2, column=0, columnspan=2, sticky='w', pady=4)
        for text, cmd in (('Preview (decode + play)', self.preview), ('Export pad to WAV…', self.export_pad),
                          ('Export whole bank…', self.export_bank), ('Clear pad', self.clear_pad), ('Clear whole bank…', self.clear_bank)):
            ttk.Button(right, text=text, command=cmd).pack(fill='x', pady=2)
        t = ttk.Frame(right); t.pack(fill='x', pady=(8, 0))
        ttk.Button(t, text='Import WAVs…', command=self.import_wav).pack(side='left')
        self.to_bank, self.to_pad = tk.IntVar(value=1), tk.IntVar(value=1)
        for text, var, top in (('  to bank', self.to_bank, 64), ('  pad', self.to_pad, 16)):
            ttk.Label(t, text=text).pack(side='left'); ttk.Spinbox(t, from_=1, to=top, textvariable=var, width=4).pack(side='left')
        ttk.Label(right, text='Several files go on the next free pads.').pack(anchor='w')
        self.mono_var = tk.StringVar(value='keep')
        g = ttk.Frame(right); g.pack(fill='x')
        ttk.Label(g, text='import as:').pack(side='left')
        for v, t in (('keep', 'as file'), ('mono', 'mono'), ('stereo', 'stereo')):
            ttk.Radiobutton(g, text=t, value=v, variable=self.mono_var).pack(side='left')
        self.log = tk.Text(right, height=10, width=44, wrap='word'); self.log.pack(fill='both', expand=True, pady=4)
        self.protocol('WM_DELETE_WINDOW', self.quit_app)

    def say(self, msg):
        self.log.insert('end', msg + '\n'); self.log.see('end')

    # ------------------------------------------------------------ image
    def ask_open(self):
        if not self.may_leave(): return
        path = filedialog.askopenfilename(title='Open SP-808 disk image', filetypes=[('disk images', '*.img *.ima *.bin'), ('all', '*.*')])
        if path: self.open_image(path)

    def open_image(self, path):
        try:
            im = folder.open_disk(path); found = vs2.songs(im)
        except Exception as ex:
            messagebox.showerror('Open', '%s\n%s' % (path, ex)); return
        self.im, self.songs, self.dirty = im, found, False
        self.refresh(); self.say('opened %s' % path)
        n = len(getattr(im, 'volumes', [0]))
        if n > 1: self.say('this image has %d partitions, this is number %d' % (n, im.part))

    def may_leave(self):
        if self.busy: messagebox.showinfo('Busy', 'Wait until the import is done'); return False
        return not self.dirty or messagebox.askyesno('Unsaved', 'There are changes you have not saved. Drop them?')

    def card_dialog(self):
        if not self.may_leave(): return
        win = tk.Toplevel(self); win.title('Open SP-808 card'); win.geometry('520x260'); win.transient(self)
        ttk.Label(win, text='Every partition of the card is a drive of its own:').pack(anchor='w', padx=6, pady=(6, 0))
        lb = tk.Listbox(win); lb.pack(fill='both', expand=True, padx=6, pady=6); rows = []

        def fill():
            lb.delete(0, 'end'); rows[:] = folder.find_disks()
            for d in rows:
                lb.insert('end', '%s  %s   %s free of %s%s' % (d['path'], d['label'], human(d['free']), human(d['total']), '' if d['ready'] else '   (empty: open it on the SP-808 once first)'))
            if not rows: lb.insert('end', 'no SP-808 card found. Is it in the card reader?')

        def go(_ev=None):
            i = lb.curselection()
            if not i or not rows: return
            win.destroy(); self.open_image(rows[i[0]]['path'])

        def pick():
            path = filedialog.askdirectory(title='Folder with SONGLIST.VS2', parent=win)
            if path: win.destroy(); self.open_image(path)
        lb.bind('<Double-Button-1>', go); f = ttk.Frame(win); f.pack(fill='x', padx=6, pady=4)
        for text, cmd in (('Open', go), ('Look again', fill), ('Choose a folder…', pick)): ttk.Button(f, text=text, command=cmd).pack(side='left', padx=2)
        fill()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for si, s in enumerate(self.songs):
            sid = self.tree.insert('', 'end', iid='s%d' % si, text='%s  %s' % (s.name, s.title), open=True)
            for b in range(64):
                pads = [p for p in s.pads[b] if p is not None and not p.empty]
                if not pads: continue
                bid = self.tree.insert(sid, 'end', iid='s%db%d' % (si, b), text='bank %2d  %s' % (b + 1, s.bank_names[b].rstrip()), open=(b == 0))
                for p in pads:
                    self.tree.insert(bid, 'end', iid='s%db%dp%d' % (si, b, p.pad), text='pad %2d' % (p.pad + 1),
                                     values=('%.2f s' % p.seconds, 'mono' if p.mono else 'stereo', p.play_mode, p.level, p.wave))
        if self.im:
            i = self.im.info()
            self.status.config(text='%s  |  %s free%s' % (os.path.basename(self.im.path) or self.im.path, human(i['free_bytes']), '  (unsaved)' if self.dirty else ''))

    def selected(self):
        """(song, bank, pad) of the selection; pad may be None (bank or song row)."""
        sel = self.tree.selection()
        if not sel or not self.songs: return None, None, None
        iid = sel[0]
        si = int(iid[1:].split('b')[0]); s = self.songs[si]
        if 'b' not in iid: return s, None, None
        rest = iid.split('b')[1]
        if 'p' in rest:
            b, p = rest.split('p'); return s, int(b), int(p)
        return s, int(rest), None

    def on_select(self, _ev=None):
        s, b, p = self.selected()
        if b is not None: self.to_bank.set(b + 1); self.to_pad.set((p or 0) + 1)
        if s is None or b is None or p is None:
            self.detail.config(text='select a pad'); return
        pad = s.pads[b][p]
        self.detail.config(text='bank %d pad %d\n%s take %d (TAKE%04d.VS2)\n%.2f s, units %d-%d, loop %s\nplay %s, level %d' % (
            b + 1, p + 1, 'mono' if pad.mono else 'stereo', pad.wave, pad.wave, pad.seconds, pad.start, pad.end, pad.loop_mode, pad.play_mode, pad.level))
        self.level.set(pad.level); self.play.set({'GATE': 'GATE', 'TRIGGER': 'TRIG', 'DRUM': 'DRUM'}.get(pad.play_mode, 'GATE'))

    def mark_dirty(self):
        self.dirty = True; self.refresh()

    def save(self):
        if not self.im or self.busy: return
        card = isinstance(self.im, folder.FolderDisk)
        if card and not self.dirty: self.say('nothing to save'); return
        kept = 'The old files are copied to\n%s first.' % self.im.backup_dir if card else '(a .bak copy of the old file is kept)'
        if not messagebox.askyesno('Save', 'Write changes into\n%s ?\n%s' % (self.im.path, kept)): return
        try: self.im.save(backup=True)
        except Exception as ex: self.fail('Save', ex); return
        self.dirty = False; self.refresh(); self.say('saved %s' % self.im.path)
        if card: self.say('old files kept in %s\nEject the card in Windows before you pull it out.' % self.im.last_backup)

    def save_as(self):
        if not self.im: return
        if isinstance(self.im, folder.FolderDisk): messagebox.showinfo('Save as', 'This is a card, not an image: use Save'); return
        path = filedialog.asksaveasfilename(title='Save image as', defaultextension='.img', filetypes=[('disk image', '*.img')])
        if not path: return
        self.im.save(path, backup=False); self.dirty = False; self.refresh(); self.say('saved %s' % path)

    def quit_app(self):
        if self.dirty and not messagebox.askyesno('Quit', 'Unsaved changes. Quit anyway?'): return
        self.destroy()

    # ------------------------------------------------------------ pads
    def need_pad(self):
        s, b, p = self.selected()
        if s is None or b is None or p is None:
            messagebox.showinfo('Pad', 'Select a pad first'); return None
        return s, b, p

    def apply_pad(self):
        sel = self.need_pad()
        if not sel: return
        s, b, p = sel; pad = s.pads[b][p]
        pad.level = max(0, min(127, self.level.get()))
        pad.flags = (pad.flags & ~0x0C) | vs2.PLAY_BITS[self.play.get()]
        s.write_pads(); self.mark_dirty(); self.say('bank %d pad %d: level %d, %s' % (b + 1, p + 1, pad.level, self.play.get()))

    def clear_pad(self):
        sel = self.need_pad()
        if not sel: return
        s, b, p = sel; pad = s.pads[b][p]
        if not messagebox.askyesno('Clear pad', 'Clear bank %d pad %d? (the take stays until you Clean)' % (b + 1, p + 1)): return
        s.clear_pad(b, p); self.mark_dirty(); self.say('cleared bank %d pad %d (take %d kept)' % (b + 1, p + 1, pad.wave))

    def clear_bank(self):
        s, b, _p = self.selected()
        if s is None or b is None: messagebox.showinfo('Clear bank', 'Select a bank or a pad first'); return
        n = sum(not p.empty for p in s.pads[b])
        if not n: messagebox.showinfo('Clear bank', 'Bank %d is already empty' % (b + 1)); return
        if not messagebox.askyesno('Clear bank', 'Clear all %d sounds of bank %d in %s?\n\nNothing is written before Save. The takes stay on the disk, Clean frees their space.' % (n, b + 1, s.name.strip())): return
        s.clear_bank(b); self.mark_dirty(); self.say('cleared bank %d (%d pads, takes kept)' % (b + 1, n))

    def clean(self):
        if not self.im: return
        n = sum(len(s.orphan_takes()) for s in self.songs)
        if not n: messagebox.showinfo('Clean', 'No orphan takes'); return
        size = sum(s.files['TAKE%04d.VS2' % t].size for s in self.songs for t in s.orphan_takes())
        if not messagebox.askyesno('Clean', 'Delete %d takes no pad uses (%s)?\n\nThis looks at the pads only. If you recorded on the song\'s tracks, keep a copy of the disk.' % (n, human(size))): return
        for s in self.songs: s.clean()
        self.mark_dirty(); self.say('deleted %d orphan takes, %s freed' % (n, human(size)))

    def pad_wav(self, s, pad, path):
        data = s.take_bytes(pad.wave)
        if not data: raise ValueError('Take %d of this pad is not on the disk.' % pad.wave)
        chans, damage = vs2.read_pad_audio(data, pad.start, pad.end, pad.mono)
        audio.write_wav(path, chans, vs2.RATE)
        if damage: self.damage.append('Bank %d pad %d. %s' % (pad.bank + 1, pad.pad + 1, vs2.damage_text(damage)))
        return len(chans[0]) / vs2.RATE

    def show_damage(self):
        text, self.damage = '\n'.join(self.damage[:20]), []
        if text: messagebox.showwarning('Damaged recording', text + '\n\nThe recorder did not write these parts, the disk still has old data there.')

    def report_callback_exception(self, exc, val, tb):
        """An error in a button: say so (the .exe has no console)."""
        traceback.print_exception(exc, val, tb) if sys.stderr else None
        self.damage = []; messagebox.showerror('That did not work', '%s: %s' % (exc.__name__, val))

    def preview(self):
        sel = self.need_pad()
        if not sel: return
        s, b, p = sel
        path = os.path.join(tempfile.gettempdir(), 'sp808_preview.wav')
        secs = self.pad_wav(s, s.pads[b][p], path)
        if winsound: winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC); self.say('playing bank %d pad %d (%.2f s)' % (b + 1, p + 1, secs))
        else: self.say('decoded to %s (no player on this OS)' % path)
        self.show_damage()

    def export_pad(self):
        sel = self.need_pad()
        if not sel: return
        s, b, p = sel
        path = filedialog.asksaveasfilename(title='Export pad', defaultextension='.wav', initialfile='%s_bank%02d_pad%02d.wav' % (s.name[:8], b + 1, p + 1))
        if not path: return
        secs = self.pad_wav(s, s.pads[b][p], path); self.say('wrote %s (%.2f s)' % (path, secs)); self.show_damage()

    def export_bank(self):
        s, b, _p = self.selected()
        if s is None or b is None: messagebox.showinfo('Export', 'Select a bank or a pad first'); return
        out = filedialog.askdirectory(title='Folder for bank %d' % (b + 1))
        if not out: return
        n = 0
        for pad in s.pads[b]:
            if pad is None or pad.empty: continue
            self.pad_wav(s, pad, os.path.join(out, '%s_bank%02d_pad%02d.wav' % (s.name[:8], b + 1, pad.pad + 1))); n += 1
        self.say('wrote %d WAVs to %s' % (n, out)); self.show_damage()

    def import_wav(self):
        if self.busy or not self.im: return
        s = self.selected()[0] or (self.songs[0] if self.songs else None)
        if s is None: messagebox.showinfo('Import', 'No song on this disk'); return
        try: b, p = self.to_bank.get() - 1, self.to_pad.get() - 1
        except tk.TclError: b = p = -1
        if not (0 <= b < 64 and 0 <= p < 16): messagebox.showinfo('Import', 'Bank is 1-64, pad is 1-16'); return
        paths = filedialog.askopenfilenames(title='WAVs to import', filetypes=[('WAV', '*.wav'), ('all', '*.*')])
        if not paths: return
        self.start_import(s, list(paths), b, p)

    def start_import(self, s, paths, b, p):
        old = s.pads[b][p]
        if len(paths) == 1 and not old.empty:
            if not messagebox.askyesno('Import', 'Bank %d pad %d is used. Replace it? (its old take stays until Clean)' % (b + 1, p + 1)): return
        mono = {'keep': None, 'mono': True, 'stereo': False}[self.mono_var.get()]
        play, level = self.play.get(), max(0, min(127, self.level.get()))
        self.busy = True; self.say('importing %d file%s …' % (len(paths), '' if len(paths) == 1 else 's')); lines, done = [], []

        def work():                                          # tkinter is only touched from its own thread: poll() shows the lines
            try:
                if len(paths) == 1 and not old.empty:
                    chans, m = audio.prepare(paths[0], mono, vs2.RATE)
                    e = s.add_sample(b, p, chans, m, play, level); lines.append('%s -> bank %d pad %d, %.2f s' % (os.path.basename(paths[0]), b + 1, p + 1, e.seconds)); done.append(e)
                else: done.append(audio.import_many(s, paths, b, p, mono, play, level, lines.append)[-1][1])
            except Exception as ex: done.append(ex)

        def poll():
            finished = bool(done)
            while lines: self.say(lines.pop(0))
            if not finished: self.after(100, poll); return
            self.busy = False
            if isinstance(done[0], Exception): self.mark_dirty(); self.fail('Import', done[0]); return
            self.mark_dirty(); e = done[0]; self.say('Save to keep it.')
            iid = 's%db%dp%d' % (self.songs.index(s), e.bank, e.pad); self.tree.see(iid); self.tree.selection_set(iid)
        threading.Thread(target=work, daemon=True).start(); self.after(100, poll)

    def fail(self, what, ex):
        self.busy = False; self.say('%s failed: %s' % (what, ex)); messagebox.showerror(what, str(ex))

    # ------------------------------------------------------------ firmware + SD card
    def install_prg(self):
        if not self.im: messagebox.showinfo('Firmware', 'Open an image first'); return
        path = filedialog.askopenfilename(title='SP808.PRG to install', filetypes=[('SP-808 firmware', '*.PRG *.prg'), ('all', '*.*')])
        if not path: return
        data = open(path, 'rb').read()
        if data[:4] != b'\x00\x10\x00\x00' or len(data) != 8 + 0xC0000: messagebox.showerror('Firmware', 'not an SP808.PRG (header/size)'); return
        self.im.add('SP808.PRG', data, None, replace=True); self.mark_dirty()
        self.say('SP808.PRG installed from %s. Save, put the image on the card, boot the SP-808 and answer YES.' % path)

    def sd_dialog(self):
        from . import sdcard
        cards = sdcard.find_cards()
        win = tk.Toplevel(self); win.title('ZuluIDE SD card'); win.geometry('520x300')
        lb = tk.Listbox(win); lb.pack(fill='both', expand=True, padx=6, pady=6)
        rows = []
        for c in cards:
            for name in c['images']:
                rows.append((c, name)); lb.insert('end', '%s%s   (%s free on card)' % (c['drive'], name, human(c['free'])))
        if not rows: lb.insert('end', 'no ZuluIDE card found (a drive with %s in its root)' % sdcard.MARKER)

        def chosen():
            i = lb.curselection()
            if not i or not rows: messagebox.showinfo('SD card', 'Select an image on the card'); return None
            return rows[i[0]]

        def do_backup():
            r = chosen()
            if not r: return
            dest = filedialog.askdirectory(title='Backup folder')
            if not dest: return
            out = sdcard.backup(r[0], r[1], dest); self.say('backed up %s%s -> %s (verified)' % (r[0]['drive'], r[1], out))

        def do_open():
            r = chosen()
            if not r: return
            self.open_image(os.path.join(r[0]['drive'], r[1])); win.destroy()

        def do_put():
            if not self.im: messagebox.showinfo('SD card', 'Open / save an image first'); return
            if self.dirty: messagebox.showinfo('SD card', 'Save the image first'); return
            card = cards[0] if len(cards) == 1 else (chosen() or (None, None))[0]
            if card is None: return
            name = os.path.basename(self.im.path)
            exists = name in card['images']
            msg = 'Copy %s to %s%s?%s' % (self.im.path, card['drive'], name, '\nIt exists there: the old one is backed up next to your image first.' if exists else '')
            if not messagebox.askyesno('Put on card', msg): return
            dst, bak = sdcard.put(card, self.im.path, name, replace=True, backup_dir=os.path.dirname(self.im.path))
            if bak: self.say('old card image backed up to %s' % bak)
            self.say('wrote %s (verified). %s' % (dst, sdcard.eject_hint(card)))
        f = ttk.Frame(win); f.pack(fill='x', padx=6, pady=4)
        ttk.Button(f, text='Open from card', command=do_open).pack(side='left', padx=2)
        ttk.Button(f, text='Backup image…', command=do_backup).pack(side='left', padx=2)
        ttk.Button(f, text='Put current image on card', command=do_put).pack(side='left', padx=2)


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB': return '%.1f %s' % (n, unit) if unit != 'B' else '%d B' % n
        n /= 1024.0


def main():
    App().mainloop()
