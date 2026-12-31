// A picture of the screen, as a PNG file: for the tests, and for whoever looks at the instrument from afar.
#pragma once

#include "pk.h"

size_t pk_png_size(int w, int h);            // of the file, at the most
size_t pk_png(const uint32_t *px, int w, int h, uint8_t *out);                 // how long it is
