/* SPDX-License-Identifier: GPL-3.0-or-later
 * Volatile stores keep secret-buffer erasure observable to the compiler.
 * PS5 libc does not export FreeBSD's explicit_bzero entry point.
 */
#include <stddef.h>

void explicit_bzero(void *buffer, size_t size) {
    volatile unsigned char *bytes = buffer;
    while (size--) *bytes++ = 0;
}
