/*
 * Copyright (C) 2026 Leonardo Capossio - bard0 design
 * SPDX-License-Identifier: Apache-2.0
 * Author: Leonardo Capossio - bard0 design - hello@bard0.com
 *
 * The part of <string.h> the drivers use, for RISC-V toolchains without a C
 * library (main.c defines the functions).
 */
#ifndef FW_STRING_H
#define FW_STRING_H

#include <stddef.h>

void *memset(void *d, int c, size_t n);
void *memcpy(void *d, const void *s, size_t n);

#endif /* FW_STRING_H */
