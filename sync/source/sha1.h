// SHA-1, in software (ReWii Sync), to compare a file with a TMD's content hash.
#ifndef REWII_SYNC_SHA1_H
#define REWII_SYNC_SHA1_H

#include <stddef.h>
#include <stdint.h>

void sha1_digest(const void *data, size_t len, uint8_t out[20]);

#endif
