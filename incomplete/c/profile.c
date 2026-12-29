#define _POSIX_C_SOURCE 200809L
#include "internal.h"
#include "../profile.h"
#include <ctype.h>

void free_profile(PreferenceProfile p) {
    free(p.offsets); free(p.choices); free(p.ranks);
}

static char *skip_space(char *s) {
    while (isspace((unsigned char)*s)) ++s;
    return s;
}

/* A row must never spill into the next agent's list. */
static int read_row(FILE *in, char **line, size_t *capacity, int n, int *ids,
                    int *seen, int id, const char *side) {
    ssize_t bytes = getline(line, capacity, in);
    if (bytes < 0 || memchr(*line, '\0', (size_t)bytes)) goto invalid;
    char *s = skip_space(*line);
    if (*s == '-' && !*skip_space(s + 1)) return 0;
    int length = 0;
    while (*s) {
        char *end;
        if (!isdigit((unsigned char)*s)) goto invalid;
        errno = 0;
        long v = strtol(s, &end, 10);
        if (errno || v < 0 || v >= n || seen[v] == id + 1 ||
            (*end && !isspace((unsigned char)*end))) goto invalid;
        seen[v] = id + 1;
        ids[length++] = (int)v;
        s = skip_space(end);
    }
    return length;
invalid:
    fprintf(stderr, "Invalid or missing list for %s %d (expected distinct IDs in [0,%d)).\n",
            side, id, n);
    return -1;
}

/* Group the men's entries by woman, then replace each man ID with his
   position in her list. Scatter these ranks back in reverse scan order. */
static int read_women(FILE *in, PreferenceProfile p, int *ids, int *seen) {
    const int n = (int)p.n;
    char *line = NULL;
    size_t capacity = 0;
    int ok = 0;
    int *bucket = NULL, *rank = NULL;
    size_t *end = NULL;
    if (p.offsets) {
        size_t count = p.offsets[n];
        bucket = array_alloc(count, sizeof(int));
        end = array_zero(p.n + 1, sizeof(size_t));
        rank = array_alloc(p.n, sizeof(int));
        if (!bucket || !end || !rank) { perror("profile allocation"); goto done; }
        for (size_t i = 0; i < count; ++i) ++end[p.choices[i] + 1];
        for (int w = 0; w < n; ++w) {
            end[w + 1] += end[w];
            rank[w] = -1;
        }
        for (int m = 0; m < n; ++m)
            for (size_t i = p.offsets[m]; i < p.offsets[m+1]; ++i)
                bucket[end[p.choices[i]]++] = m;
    }
    memset(seen, 0, p.n * sizeof(int));
    for (int w = 0; w < n; ++w) {
        int len = read_row(in, &line, &capacity, n, ids, seen, w, "woman");
        if (len < 0) goto done;
        if (!p.offsets) {
            int *pos = p.ranks + (size_t)w * p.n;
            if (len != n) for (int m = 0; m < n; ++m) pos[m] = -1;
            for (int j = 0; j < len; ++j) pos[ids[j]] = j;
        } else {
            for (int j = 0; j < len; ++j) rank[ids[j]] = j;
            for (size_t i = w ? end[w-1] : 0; i < end[w]; ++i)
                bucket[i] = rank[bucket[i]];
            for (int j = 0; j < len; ++j) rank[ids[j]] = -1;
        }
    }
    if (p.offsets) {
        for (size_t i = p.offsets[n]; i-- > 0; )
            p.ranks[i] = bucket[--end[p.choices[i]]];
    }
    ok = 1;
done:
    free(line); free(bucket); free(end); free(rank);
    return ok;
}

int read_profile(FILE *in, PreferenceProfile *out) {
    PreferenceProfile p = {0};
    char *line = NULL, *end;
    int *ids = NULL, *seen = NULL;
    size_t capacity = 0, allocated = 0;
    *out = p;
    ssize_t bytes = getline(&line, &capacity, in);
    if (bytes < 0 || memchr(line, '\0', (size_t)bytes)) goto invalid;
    errno = 0;
    long n = strtol(line, &end, 10);
    if (errno || end == line || *skip_space(end) || n < 1 || n > INT_MAX) goto invalid;
    p.n = (size_t)n;
    p.offsets = array_zero(p.n + 1, sizeof(size_t));
    ids = array_alloc(p.n, sizeof(int));
    seen = array_zero(p.n, sizeof(int));
    if (!p.offsets || !ids || !seen) goto nomem;
    for (int m = 0; m < n; ++m) {
        int len = read_row(in, &line, &capacity, (int)n, ids, seen, m, "man");
        if (len < 0) goto fail;
        size_t used = p.offsets[m];
        void *data = p.choices;
        if (!reserve_array(&data, &allocated, used + (size_t)len, sizeof(int))) goto nomem;
        p.choices = data;
        if (len) memcpy(p.choices + used, ids, (size_t)len * sizeof(int));
        p.offsets[m+1] = used + (size_t)len;
    }
    size_t total = p.offsets[n];
    if (matrix_shape(p.n) && total == p.n * p.n) {
        free(p.offsets); p.offsets = NULL;  /* dense fast path */
    }
    p.ranks = array_alloc(total, sizeof(int));
    if (!p.ranks) goto nomem;
    if (!read_women(in, p, ids, seen)) goto fail;
    int c;
    while ((c = fgetc(in)) != EOF) {
        if (!isspace((unsigned char)c)) {
            fputs("Unexpected data after the last preference list.\n", stderr);
            goto fail;
        }
    }
    if (ferror(in)) { perror("profile"); goto fail; }
    free(line); free(ids); free(seen);
    *out = p;
    return 1;
invalid:
    fputs("Expected a positive number of agents per side on line 1.\n", stderr);
    goto fail;
nomem:
    perror("profile allocation");
fail:
    free_profile(p); free(line); free(ids); free(seen);
    return 0;
}
