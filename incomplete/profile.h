#ifndef RESILIENCE_PROFILE_H
#define RESILIENCE_PROFILE_H
#include "resilience.h"
#include <stdio.h>

#ifdef __cplusplus
extern "C" {
#endif

/* With offsets, choices and ranks are parallel arrays indexed by
   offsets[man] + position. Otherwise they are dense men's rankings
   and women's inverse rankings. Rank -1 means unacceptable. */
typedef struct {
    size_t n;
    size_t *offsets;
    int *choices, *ranks;
} PreferenceProfile;

/* read_profile returns 1 on success and 0 on error. Release the resulting
   profile once with free_profile. All other functions borrow the profile. */
int read_profile(FILE *in, PreferenceProfile *out);
void free_profile(PreferenceProfile p);
/* If supplied, matched receives the number of pairs in the initial matching. */
RotationDigraph profile_rotation_digraph(PreferenceProfile p, int dependencies,
                                         int pairs, size_t *matched);
int profile_packing(PreferenceProfile p);

#ifdef __cplusplus
}
#endif
#endif
