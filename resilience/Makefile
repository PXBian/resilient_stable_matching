CC ?= cc
CFLAGS ?= -O3
CPPFLAGS ?=
WARN = -std=c11 -Wall -Wextra -Wpedantic
SOURCES = c/matching.c c/networks.c c/flow.c
OBJECTS = $(SOURCES:c/%.c=build/%.o)
AR ?= ar
ifeq ($(shell uname -s),Darwin)
 SHARED = build/libresilience.dylib
 SHAREDFLAGS = -dynamiclib
else
 SHARED = build/libresilience.so
 SHAREDFLAGS = -shared
endif

.PHONY: all check clean
all: build/libresilience.a $(SHARED) build/experiment

build:
	mkdir -p $@
build/%.o: c/%.c resilience.h c/internal.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -fPIC -c $< -o $@
build/libresilience.a: $(OBJECTS)
	$(AR) rcs $@ $^
$(SHARED): $(OBJECTS)
	$(CC) $(CFLAGS) $(LDFLAGS) $(SHAREDFLAGS) -o $@ $^
build/experiment: experiment.c build/libresilience.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) $(LDFLAGS) $^ -o $@
check: all
	python3 tests/check.py $(SHARED)
	build/experiment gpg 6 examples/profile7.txt
clean:
	$(RM) -r build
