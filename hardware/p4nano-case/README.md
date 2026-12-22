# ESP32-P4-NANO case

A two-piece box, base and lid, for the Waveshare ESP32-P4-NANO: the board that will be Puck's first "stick", the small
computer that sits beside a lab machine with no network (the NanoDrop first), takes its USB and puts it on the
network for Puck. The board screws to four standoffs in the base, through its own corner holes (M2 self-tapping);
every port it is used through stays reachable: the RJ45 and the upright USB-A host port on the front edge, the USB-C
and the microSD on the back, BOOT, RESET and the LED through the lid. Nothing but a wall goes near the Wi-Fi
module's antenna (front edge, right of the USB-A).

## Sizes

Every size lives in `p4nano_case.scad`, tagged. Nothing is `[MEAS]` yet: no board has been measured for it.

| size | mm | tag | where it comes from |
|---|---|---|---|
| board outline | 50.00 x 50.00, R2 | DOC | Waveshare's dimension drawing |
| holes, centre from each edge | 2.45 | DOC | the same drawing (45.10 x 45.09 apart) |
| USB-C, along the back edge | 20.52-29.48 | DOC | the same drawing |
| BOOT to RESET | 5.80 apart | DOC | the same drawing |
| antenna keep-out, front edge | 31.0-44.8 | DOC | the same drawing, 13.80 wide |
| RJ45 / USB-A along the front edge | 5.7-22.2 / 23.7-30.3 | EST | scaled off the drawing, +-0.4 |
| RJ45 / USB-A height above the board | 13.5 / 14.8 | EST | usual parts: caliper them |
| board thickness, tallest part under it | 1.6 / 3.2 | EST | caliper them |

## How it fits

The board's underside on the four standoffs is the datum; the four screws locate and hold it. Its edges clear the
walls by 0.5 all round, and every port opening by 0.6. The lid laps over the base's wall (a 1.6 mm lap, 0.2
clearance) and touches nothing on the board. Checks (`python3 tools/scad_check.py --cases cases.tsv`, 20 cases):
the board with every port clears the base (empty), its control pushed 1 mm into the front wall touches it (solid);
the lid touches the base and never cuts into it (its controls, 0.4 lower and 0.4 sideways, do); the lid clears the
tallest port, the USB-A, by 1 mm (its control, the board 1.5 higher, touches it); and every guard refuses its bad
size. The lid's notches and height rest on the RJ45's and USB-A's estimated heights: caliper them before the lid.

## Printing

`./build.sh --slice`: the base on its floor, MK4 Input Shaper 0.4, 0.20 SPEED, Generic PETG at 235 C and 100 %
infill, NO BRIM (its outside edges are fit surfaces). With `PUCK_SLICER_LIB` pointing at a slicer library of your own
(pinned profiles, thumbnails, a print ledger), that is used instead: `build.sh` says what it must define. Every port opening is a notch open at
the wall's top, so nothing bridges; the overhang check passes. 27 min 57 s, 10.7 g. The lid prints on its top
(`./build.sh --slice -p lid_print`): the button holes go through the plate on the bed, its notches are open at the
top as it prints. 35 min 39 s, 14.2 g. Both wait in Puck's print queue as "the P4 case" and "the lid".

## Prints

| date | job / file | what | result | measured |
|---|---|---|---|---|

Write every print here when it starts, and its result when it comes back. A fit that has not printed is a guess.
