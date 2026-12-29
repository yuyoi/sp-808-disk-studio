# R-DAC on the Roland SP-808: the take format

Reverse engineered in October 2026 by probing the SP-808's own decoder with crafted frames; the decoder in this
repository (`sp808studio/rdac.py` + `rdac_modes.json`) reproduces it bit for bit on every mode and on real takes.
No Roland code is included; what follows is a description of the data format.

## Container

- A take (`TAKEnnnn.VS2`) is a stream of **units**. A unit is one **frame** per channel: 12 bytes mono, 24 bytes
  stereo (left frame then right frame). A frame holds **16 samples** at the recording rate (44.1 kHz normally).
- Takes are stored in 32 KB blocks: 32760 bytes of units per block (2730 mono or 1365 stereo units), the last
  8 bytes of each block are unused. Unit `u` of a mono take starts at `(u // 2730) * 32768 + (u % 2730) * 12`.
- Pad entries address takes in units (16 frames): start, end, loop point.
- 6 bits per sample on average (12 bytes / 16 samples): 16-bit PCM compressed about 2.7:1.

## Frame

A frame is six big-endian 16-bit words `W0..W5`.

- `W0` bits 15-13 and `W1` bits 15-13 select the **mode** (the bit allocation); `W1` bit 12 selects a variant in
  the two coarsest families. In the families `W0[15:14] = 00, 01, 10` the handlers are shared pairwise, so there
  bits 13 and 12 of `W0` and `W1` are payload (the top bits of the anchor fields).
- **Half 1** = `(W0, W2, W4)` carries samples 0-7, **half 2** = `(W1, W3, W5)` carries samples 8-15. Both halves
  use the mode of the header.

## Reconstruction of a half

Every sample `k` has a field: a set of payload bits, each with a power-of-two weight, the top bit negative
(two's complement), plus a rounding constant. Sample 7 is an absolute value. Depending on the mode, the other
samples are either absolute too or interpolated from their neighbours:

```
s7 = field7 + c7
s3 = (prev >> 1) + (s7 >> 1) + field3 + c3
s1 = (prev >> 1) + (s3 >> 1) + field1 + c1
s5 = (s3 >> 1)   + (s7 >> 1) + field5 + c5
s0 = (prev >> 1) + (s1 >> 1) + field0 + c0
s2 = (s1 >> 1)   + (s3 >> 1) + field2 + c2
s4 = (s3 >> 1)   + (s5 >> 1) + field4 + c4
s6 = (s5 >> 1)   + (s7 >> 1) + field6 + c6
```

All arithmetic is 16-bit two's complement with arithmetic shifts (each neighbour is halved separately, then
added). `prev` is the last sample of the previous half (sample 7 of half 1 for half 2; for half 1 it is the
decoder state = sample 15 of the previous frame, 0 at the start of a take). The interpolation patterns seen:
all interpolated except s7 (most modes); s3 absolute as well (`W0[15:14] = 10` coarse family and others);
only the even samples interpolated; nothing interpolated (flat 5/6-bit PCM, the loudest mode).

One payload bit may belong to two fields (for example the lowest anchor bit doubling as the sign of a fine field).
The exact bit lists, weights, constants and interpolation flags of all 126 valid modes are in `rdac_modes.json`
(`bits1`/`bits2` = per sample `[word, bit, weight]`, word 0/1/2 = the half's three words; `consts1`/`consts2`;
`interp`). Two modes (`W0[15:13] = 110` with `W1[15:13] = 000`) are invalid.

## Encoding

The hardware decoder is deterministic, so any encoder that chooses a mode and quantizes the fields in the order
above (anchors first, then the interpolated samples against their reconstructed neighbours) produces valid
takes. This tool's encoder (`rdac_enc.py`) tries all 34 distinct layouts per frame and keeps the one with the
smallest squared error. Every field is a contiguous two's complement (or unsigned) run of bits, so quantizing is
one rounding and one clip per sample. Because sample 7 of each half is absolute in every mode, the decoder state
of a frame (its sample 15) depends only on the frame's own mode, which makes the whole encoder vectorizable:
pass 1 scores every layout for every frame with the previous input sample 15 standing in for the state, pass 2
encodes each frame exactly under its chosen layout. About 50 us per frame with numpy; a full-scale 440 Hz sine
comes back at 74 dB SNR, the SP-808's own encoder manages about 70 dB on comparable material.

## Wave list and take length

`WAVELIST.VS2` has a 2-byte header (0) and 2048 entries of 4 big-endian words: `flags` (0x8000 mono, 0 stereo),
first cluster of `TAKEnnnn.VS2`, last cluster of its FAT chain, and the number of bytes used in the last 32 KB
block. A free entry is `0000 FFFF FFFF 0000`. The take's length in units is therefore
`(blocks - 1) * units_per_block + last_bytes / bytes_per_unit`, which matches the `end` of the pads recorded on
real disks. New takes written by the tool follow the same rule; the decoder state starts at 0 for every take.

## After the end of a pad

The SP-808 stops a voice from its main program, a few frames (1-3 seen, more when it is busy) after the pad's end
point. Until then the decoder goes on at the beginning of the take. A recording starts nearly silent, so nobody hears
it; a drum hit from a WAV starts at full level and clicks. Takes written by this tool therefore begin with 128 silent
units (46 ms) and the pad starts after them, so playing is not delayed. Seen with sounds inside one 32 KB block; longer
ones are not checked.
