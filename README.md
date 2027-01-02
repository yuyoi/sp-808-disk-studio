<p align="center"><a href="https://yuyoi.github.io/"><img src="https://yuyoi.github.io/img/rosetta-os-banner.png" width="100%" alt="Rosetta OS, new firmware for old gear: pixel art of the Hex Girl in a dragon hoodie"></a></p>

<p align="center"><a href="https://www.facebook.com/profile.php?id=61598448387037"><img src="https://img.shields.io/badge/Facebook-follow%20Rosetta%20OS-0866FF?logo=facebook&logoColor=white" alt="Follow Rosetta OS on Facebook"></a></p>

# SP-808 Disk Studio

Open the disks of a **Roland SP-808 / SP-808EX**: Zip images (as used with a ZuluIDE or any Zip emulator) and the
partitions of an SD / CF card formatted in the SP-808 (Rosetta OS with the CF / SD adapter fix). Listen to
and export the pads as WAV, import your own WAVs onto pads, tidy the disk, install firmware, and move images on and
off the ZuluIDE SD card. Python, no Roland code, MIT.

The take format (Roland "R-DAC") was reverse engineered for this tool and is documented in [docs/RDAC.md](docs/RDAC.md):
the decoder is bit-exact with the SP-808, the encoder is our own (it tries every mode per frame and scores better
than the machine's own encoder).

## Status (0.5, January 2027)

| feature | state |
|---|---|
| read FAT12/16 Zip images (bare or with MBR) | works |
| browse songs / banks / pads / takes / effect patches | works |
| export pads or whole takes to WAV (mono/stereo, 44.1 kHz) | works, verified by ear on real disks. 0.4: a take with parts that are not sound data no longer stops the export without a message; those parts become silence and it tells you where they are |
| import WAV (any PCM/float WAV, resampled, mono or stereo) as a new take on a pad | **works on a real SP-808** (December 2026: mono and stereo, clean sound); round-trips bit-clean. 0.3 fixes a click after short drum hits, confirmed on a real SP-808 (new imports only: import those WAVs again) |
| SD / CF card in the computer: open a partition by its drive letter, import and edit in place | **works on a real SP-808** (4 GB SD card, several partitions and banks) |
| pad settings (level, play mode), clear pad, clear a whole bank (0.5, a tester's idea), clean orphan takes | works |
| install firmware (`SP808.PRG`) | works (used for the Rosetta looper OS) |
| ZuluIDE SD card: find, back up, put image back | works |
| GUI (tkinter) and CLI | both |
| Windows, nothing to install | [Releases](https://github.com/yuyoi/sp-808-disk-studio/releases): unpack the zip, double-click **Start Disk Studio** |
| your own exe | `build_exe.bat` |

## Usage

Needs Python 3.8+ and numpy (`pip install -r requirements.txt`). `run.bat` or `python -m sp808studio` opens the GUI;
with a command it is the CLI. Banks are 1-64 and pads 1-16, as on the machine. Every writing command keeps a `.bak`
of the image unless `--no-backup`.

```
python -m sp808studio info   disk.img
python -m sp808studio pads   disk.img -b 2
python -m sp808studio export disk.img out_folder -b 2            # pads of bank 2 -> WAV
python -m sp808studio export disk.img out_folder --takes         # every take
python -m sp808studio import disk.img kick.wav -b 3 -p 1 --play TRIG
python -m sp808studio drives                                     # SP-808 card in the card reader?
python -m sp808studio import E: kick.wav snare.wav -b 1 -p 1      # straight onto partition E:, next free pads
python -m sp808studio pad    disk.img -b 3 -p 1 --level 90 --play GATE
python -m sp808studio pad    disk.img -b 3 -p 1 --clear --delete-take
python -m sp808studio clear-bank disk.img -b 3                    # all 16 pads of bank 3, the takes stay until clean
python -m sp808studio clean  disk.img --dry-run                  # takes no pad uses (looks at the pads only, not at the song's tracks)
python -m sp808studio install-prg disk.img SP808.PRG
python -m sp808studio sdcard list
python -m sp808studio sdcard backup backups_folder
python -m sp808studio sdcard put disk.img --replace --backup-dir backups_folder
python -m sp808studio fx / ls / export-raw / add / rm            # low level
```

Workflow with a ZuluIDE: `sdcard backup` the card's image, work on the copy (GUI or CLI), `sdcard put --replace`
it back, eject, boot the SP-808. Keep the first backup forever.

## SD / CF cards

Copying a WAV onto the card does nothing: the SP-808 only plays its own take files. **Open SP-808 card...** lists every
partition of the card (each is a drive of its own in Windows 10 and later). Pick one, choose a bank and pad, **Import
WAVs...**, **Save**, eject the card in Windows, put it back in the SP-808.

- Nothing is written before Save. Save first copies the files it changes or deletes to `SP-808 backups` in your user folder,
  reads everything back, and puts the old files back if a step fails.
- An empty partition has no song files yet: open it on the SP-808 once (Rosetta OS v2.11: LAB > PARTITIONS).
- Windows does the writing, the raw card is never touched. Never let Windows format the card, even if it offers to.
- `disk.img#2` opens the second partition of an image file.

## The disk

FAT12, 32 KB clusters. Root: `SONGLIST.VS2`, `SONGnnnn.VS2/` per song, optional `SP808.PRG` (firmware update,
the SP-808 asks on boot). In a song directory:

| file | content |
|---|---|
| `SAMPLE__.VS2` | 64 banks x 16 pads x 32 B: start / end / loop (in units of 16 frames), wave number, flags (bit 7 mono, bits 2-3 play GATE/TRIG/DRUM), level, recorded start/end |
| `WAVELIST.VS2` | 2 + 2048 x 8 B: per wave `flags` (0x8000 mono), first cluster of the take, last cluster, bytes used in the last 32 KB block |
| `TAKEnnnn.VS2` | the audio: R-DAC, 32 KB blocks of 32760 payload bytes; 12 B per 16 frames mono, 24 B stereo |
| `PADBANK_.VS2` | 64 bank names |
| `EFFECT__.VS2`, `EFFECT1_.VS2` | 100 effect patches x 256 B |
| `VSNG0000.VS2`, `VSNGLIST.VS2` | song / sequencer data |
| `SAMPLE__.BAK` | the machine's own backup of the pad table |

Import writes a new `TAKEnnnn.VS2`, its wave list entry and the pad entry as the SP-808 does after a
recording. On a mounted card the cluster numbers stay FFFF: the SP-808 looks them up itself when it loads the song. Imported pads play on a real SP-808 since December 2026; if the machine ever refuses one, the `.bak`
image is the way back.

## Files

```
sp808studio/image.py     FAT12/16 image: list, read, add (contiguous), delete, in-place rewrite, save
sp808studio/vs2.py       SP-808 structures: pads, wave list, songs, takes, import/clean helpers
sp808studio/rdac.py      R-DAC decoder (table driven, bit-exact) + rdac_modes.json
sp808studio/rdac_enc.py  R-DAC encoder (numpy, ~50 us per 16-sample frame)
sp808studio/audio.py     WAV read/write, sample rate + channel conversion
sp808studio/folder.py    a mounted card partition: staged changes, backup, verified save
sp808studio/sdcard.py    ZuluIDE SD card find / backup / put
sp808studio/cli.py, gui.py
docs/RDAC.md             the format
tests/test_card.py       import onto a made-up card, with write errors
```

## Credits

JunkSmithWizard (JSW) and Claude (Anthropic), 2026. Related: the [Rosetta looper OS for the SP-808](https://github.com/yuyoi/Sp-808-rosetta-looper-OS-)
and the [Akai CD ISO Maker](https://github.com/yuyoi/AKAI-CD-ISO-MAKER) this tool's layout follows.
