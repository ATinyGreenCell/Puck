// Who is who, over a network: SHA-256 for the line to Puck (link.h), MD5 because the instruments that were there before
// PuckOS ask for it (scpi.h). Both only ever as an HMAC, with a key that both ends hold.
#pragma once

#include "pk.h"

typedef struct { uint8_t b[32]; int n; } pk_hash;          // n: 32, or 16 for MD5

pk_hash pk_sha256(const void *data, size_t n);
pk_hash pk_md5(const void *data, size_t n);
// Over a and then b, as if they were one
pk_hash pk_hmac_sha256(const void *key, size_t key_n, const void *a, size_t a_n, const void *b, size_t b_n);
pk_hash pk_hmac_md5(const void *key, size_t key_n, const void *data, size_t n);
void pk_hex(char *out, size_t size, const void *data, size_t n);               // lower case
bool pk_same_secret(const char *a, const char *b, size_t n);                   // takes as long whether they are or not
