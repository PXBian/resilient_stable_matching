#ifndef RESILIENCE_INTERNAL_H
#define RESILIENCE_INTERNAL_H
#include "../resilience.h"
#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>

static inline void *array_alloc(size_t count, size_t width) {
    if (count > SIZE_MAX / width) { errno = EOVERFLOW; return NULL; }
    return malloc((count ? count : 1) * width);
}
static inline void *array_zero(size_t count, size_t width) {
    if (count > SIZE_MAX / width) { errno = EOVERFLOW; return NULL; }
    return calloc(count ? count : 1, width);
}
static inline int reserve_array(void **data, size_t *capacity, size_t needed, size_t width) {
    if (needed <= *capacity) return 1;
    size_t limit = SIZE_MAX / width;
    if (needed > limit) { errno = EOVERFLOW; return 0; }
    size_t cap = *capacity ? *capacity : 8;
    while (cap < needed) cap = cap > limit / 2 ? limit : cap * 2;
    void *grown = realloc(*data, cap * width);
    if (!grown) return 0;
    *data = grown;
    *capacity = cap;
    return 1;
}
static inline int matrix_shape(size_t n) {
    return n > 0 && n <= INT_MAX && n <= SIZE_MAX / sizeof(int) / n;
}
static inline int valid_profile(RankingListMatrix m, PositionMapMatrix w) {
    if (m.n != w.n || !matrix_shape(m.n) || !m.data || !w.data) {
        errno = EINVAL;
        return 0;
    }
    return 1;
}
static inline const int *row(const int *matrix, size_t n, int id) {
    return matrix + (size_t)id * n;
}
#endif
