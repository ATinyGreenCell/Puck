# Other people's work in Puck

Puck is mostly its own, but not all of it. What came from somewhere else is here, with what it is and what its licence
asks. Anything added to Puck that is somebody else's belongs in this file, whether it was copied or only followed.

## The NanoDrop's scattering baseline

**From:** [Vidala-Labs/nanodrop](https://github.com/Vidala-Labs/nanodrop), an Elixir driver for the NanoDrop-1000 by
Isaac Yonemoto (Vidala Labs). Suggested by its author, 2026-12-23.

**What Puck took:** the strategy, not the code. A cloudy sample scatters light as well as absorbing it, and scattering
falls as about the fourth power of the wavelength, so the right baseline to take off a spectrum is a fitted Rayleigh
curve rather than a single point at 340 nm. Dropping saturated pixels and their neighbours before fitting is his too.
Puck's own fit holds the curve's shape and fits over 320-400 nm alone; `server/src/puck_server/machines/nanodrop.py`
says why, and what each variant measured.

**Licence:** MIT.

```
MIT License

Copyright (c) 2025 Vidala Labs

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## The NanoDrop's protocol

The ND-1000's USB protocol was worked out and published by others: open-teched-nanodrop (WUR Open Science &
Education) and PyLabRobot's `nanodrop_1000` backend. Puck's driver is its own implementation of what they found, and
`machines/nanodrop.py` says so at the top. Everything Puck adds to it was measured on the user's own instrument.

## What is known of Thermo Fisher's thermal cyclers

**From:** [PyLabRobot](https://github.com/PyLabRobot/pylabrobot), its ProFlex and ATC driver
(`thermo_fisher_thermocycler.py`), MIT, Copyright (c) 2018 dgretton.

**What Puck took:** which ports such a cycler answers at, and what it understands, as notes for a driver that isn't
written yet (`PUCKIFY.md`, the SimpliAmp's sheet). No code, and not the maker's secret that the login takes.

## The letters: Fredoka

**From:** [Fredoka](https://github.com/hafontia/Fredoka-One), Copyright 2016 The Fredoka Project Authors.

**What Puck took:** the font itself, for the dashboard's page (`server/src/puck_server/dash/static/fonts/`), and pictures of its
letters in the sizes PuckOS's screens have (`puckos/src/font_data.c`, made by `puckos/tools/make_font.py`).

**Licence:** SIL Open Font License 1.1. Its whole text is beside the fonts, in `OFL.txt`, and holds for those pictures as well.
