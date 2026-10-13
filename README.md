# SP-808 Disk Studio (WIP)

Read, edit and build **Roland SP-808 / SP-808EX Zip disks** on a PC. Browse songs, pad banks, takes and effect
patches of a disk image, back it up, clean it, install firmware, and (the goal) move audio in and out as WAV.

> **Made by JunkSmithWizard (JSW) together with Claude (Anthropic's AI).** Part of the Rosetta family:
> [Akai CD ISO Maker](https://github.com/yuyoi/AKAI-CD-ISO-MAKER), [U110 RomHex Studio](https://github.com/yuyoi/u110-romhex-studio),
> [SP-808 Rosetta Looper OS](https://github.com/yuyoi/Sp-808-rosetta-looper-OS-).

## Status

- [x] FAT12/16 Zip disk images (bare or MBR, ZuluIDE `.img`): list, read, add, replace, delete files.
- [x] SP-808 disk format: song list, pad banks, the 64 x 16 pad table, wave list, takes, effect patches.
- [x] Firmware install (`SP808.PRG`) onto a disk image.
- [ ] Audio: the takes are Roland **R-DAC** compressed (6 bits per sample, 12-byte frames of 16 samples). The codec
      is being reverse engineered; until then takes can only be copied out as-is.
- [ ] WAV export of pads and takes, WAV import to pads.
- [ ] ZuluIDE SD card tool (find the card, swap images, flash firmware, one-click backup).
- [ ] GUI and a Windows exe.

## Use (command line, for now)

```
pip install -r requirements.txt
python -m sp808studio info  disk.img
python -m sp808studio pads  disk.img
python -m sp808studio fx    disk.img
python -m sp808studio ls    disk.img
python -m sp808studio export-raw disk.img out_folder
python -m sp808studio install-prg disk.img SP808.PRG
```

Every write makes a `.bak` of the image first. **Back up your disk image before anything else.**

## The disk format (what is known)

See `sp808studio/vs2.py`. In short: one FAT12 volume with 32 KB clusters; `SONGLIST.VS2` in the root and one
`SONGnnnn.VS2` directory per song holding `PADBANK_.VS2` (bank names), `SAMPLE__.VS2` (64 banks x 16 pads x 32-byte
entries, same layout the OS keeps in RAM), `WAVELIST.VS2` (2048 wave slots, wave n is `TAKEnnnn.VS2`),
`EFFECT__.VS2` (100 effect patches x 256 bytes) and the takes themselves.

## Legal

No Roland code or data is in this repository. The tool works on **your own** disk images.
Roland and SP-808 are trademarks of Roland Corporation; this project is not affiliated with Roland. MIT licensed.
