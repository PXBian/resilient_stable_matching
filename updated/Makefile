CC ?= cc
CXX ?= g++
CFLAGS ?= -O3
CXXFLAGS ?= -O3
WARN = -Wall -Wextra -Wpedantic
SOURCES = c/matching.c c/networks.c c/flow.c
OBJECTS = $(SOURCES:c/%.c=build/%.o)
AR ?= ar

LEMON_DIR = ../build/lemon-1.3.1
LEMON_LIB = $(LEMON_DIR)/build/lemon/libemon.a
LEMON_INCLUDES = -I$(LEMON_DIR) -I$(LEMON_DIR)/build

ifeq ($(shell uname -s),Darwin)
 SHARED = build/libresilience.dylib
 SHAREDFLAGS = -dynamiclib
else
 SHARED = build/libresilience.so
 SHAREDFLAGS = -shared
endif

.PHONY: all clean
all: build/experiment build/experiment_cpp $(SHARED)

build:
	mkdir -p $@

build/%.o: c/%.c resilience.h c/internal.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 $(WARN) -fPIC -c $< -o $@

build/libresilience.a: $(OBJECTS)
	$(AR) rcs $@ $^

$(SHARED): $(OBJECTS)
	$(CC) $(CFLAGS) $(LDFLAGS) $(SHAREDFLAGS) -o $@ $^

build/experiment: experiment.c build/libresilience.a
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 $(WARN) $(LDFLAGS) $^ -o $@

$(LEMON_LIB): ../lemon-1.3.1.tar.gz ../pre-install.sh
	$(MAKE) -C .. lemon

build/experiment_cpp: experiment_cpp.cpp build/libresilience.a $(LEMON_LIB)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -std=c++17 -Wall $(LEMON_INCLUDES) $(LDFLAGS) $^ -o $@

clean:
	$(RM) -r build
