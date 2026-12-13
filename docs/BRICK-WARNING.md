# How this camera was bricked, and what not to touch

**Short version:** on 7 December 2026 an experimental build (TL-F76) froze the author's TL500 at start-up. The SD-card
re-flash could not rescue it. It now needs a repair shop with a NAND / JTAG programmer. The builds in this repository
stop at **TL-F75 / TL-F75f**, the last ones that worked on the camera. TL-F76 is **not** in this repository and must not
be rebuilt from the notes below.

If you are about to change this firmware, read this page first.

## What happened

- TL-F75f had been flashed and worked well. TL-F76f was built on top of it and flashed.
- After the flash, at every power-on the lens starts to move, then stops. The screen stays black. The power light and the green
  lamp stay on, and pressing power again retracts the lens.
- With a full battery and the working TL-F75f files on the card, it stayed black for over 10 minutes. Starting it with the
  Playback button gave the same result.

## Why the SD card could not save it

Many people (including this project's own test plan, until now) assume that "as long as the boot loader is untouched, you
can always re-flash from the SD card". **On the TL500 that is false.**

- The boot loaders (`ONBL1.bin`, `ONBL2.bin`) contain no updater. They only start the flash chip and load the main program.
- The SD-card updater lives **inside the main program** (`EX1-DSP-SR-008264.elf`). It is called from the start-up sequence
  only near the end: after the lens check, after the second processor (ARM966) turns live view on, after the screen comes up
  and after the card is mounted.
- The update also refuses to run unless the battery reads **full**.

So **a main program that hangs anywhere before live view is ready locks out the SD-card recovery completely.** The camera
cannot reach the code that would fix it.

## What TL-F76 changed (byte comparison against the working TL-F75f)

| Change | Runs at start-up? | Verdict |
|---|---|---|
| Version / EXIF text | no | harmless |
| Quieter Shutter 2 sound (same method as the Shutter 3 sound that already worked) | no | harmless |
| About 10 KB of new code (grain, vignette, halation) in a code area that looked unused, called from the Print hook | no: nothing at start-up calls or points into it | very unlikely |
| **Noise-reduction table at 0xC09AFD84** (6 rows × 96 bytes, strength and threshold lowered) | **yes**: these are raw register values the camera loads into the image processor while setting up live view | **prime suspect** |

The new noise-reduction values stayed inside the range Samsung itself uses, so this is not proven. A bad write during the
update is the other possibility. Either way, the lesson is the same.

## Do not touch these without a way back

**High risk: can stop the camera before the SD-card updater runs**
- **Image-processor / ISP tables** that the live-view set-up loads: the noise-reduction (YCNR) table at 0xC09AFD84, and any
  table copied into hardware registers by the live-view stage driver (0xC04449C8 and its stages). Treat every one of them as
  able to brick the camera.
- **Anything in the start-up sequence** (0xC041E328 and what it calls): the lens check, ARM966 live-view start, screen start,
  card mount, the update check (0xC041C2BC).
- **The boot loaders** (`ONBL1.bin`, `ONBL2.bin`). This project never changes them. Don't.
- **Large code placed in "unused" areas.** "Nothing calls it" is easy to get wrong. Check for branches, literal pointers and
  tables that point in, and data the second processor might use.

**Proven safe on the author's camera (TL-F62 to TL-F75)**
- Colour matrices, tone curves and per-hue colour for the looks, exposure tweaks, menu text and artwork, sounds in
  `SPID.Rom`, the FILM SIM button, the Print feature (aged print with borders, baked into the JPEG after capture), and the
  film camera mode. This is everything in the current build.

## Rules if you experiment

1. **One risky change per flash.** TL-F76 bundled five changes, so even now nobody knows for certain which one did it.
2. **Prove the recovery first.** Before flashing anything that touches start-up or the image processor, make sure you have a
   way back that does not depend on the main program: a spare camera body, or a working JTAG / NAND setup.
3. **Full battery, every time.** The updater will not run without it.
4. **Keep your own flash dump** if you ever open the camera. The chip holds the camera's own factory calibration
   (`EX1_AdjustmentData`) and its own bad-block table. A dump from another camera is not a substitute.

## If yours is already stuck

- Charge the battery fully, put a known-good build on the card, power on and wait several minutes. Then try the Playback
  button and the Auto mode position. If the start-up gets far enough, the update will run.
- If it never does, it needs the flash chip read and repaired. The chip is a Samsung OneNAND, managed by Samsung's XSR
  flash layers. Ask the shop to **read the whole chip (including the spare area) first and give you the copy**. Then replace
  only the main-program partition in that copy and write back only the changed blocks. **Never write a full image taken from
  another TL500.**
