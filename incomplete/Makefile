CC ?= cc
CXX ?= g++
CFLAGS ?= -O3
CXXFLAGS ?= -O3
WARN = -Wall -Wextra -Wpedantic
SOURCES = c/profile.c c/matching.c c/networks.c c/flow.c
OBJECTS = $(SOURCES:c/%.c=build/%.o)
AR ?= ar

# LEMON 1.3.1. A build next to this folder is used as it is: ../build/lemon-1.3.1
# (made by ../pre-install.sh) or ../lemon-1.3.1 (the repository's older layout).
# If neither exists, the archive is built into build/ of this folder, so the
# parent folder only has to provide the archive, not a Makefile.
LEMON_TAR ?= ../lemon-1.3.1.tar.gz
LEMON_DIR ?= $(firstword $(foreach d,../build/lemon-1.3.1 ../lemon-1.3.1,\
	$(if $(wildcard $(d)/build/lemon/libemon.a),$(d))) build/lemon-1.3.1)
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

build/%.o: c/%.c resilience.h profile.h c/internal.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 $(WARN) -fPIC -c $< -o $@

build/libresilience.a: $(OBJECTS)
	$(AR) rcs $@ $^

$(SHARED): $(OBJECTS)
	$(CC) $(CFLAGS) $(LDFLAGS) $(SHAREDFLAGS) -o $@ $^

build/experiment: experiment.c build/libresilience.a
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 $(WARN) $(LDFLAGS) $^ -o $@

# Same steps as ../pre-install.sh. No prerequisites: an existing library is kept.
$(LEMON_LIB):
	mkdir -p $(dir $(LEMON_DIR))
	tar -xzf $(LEMON_TAR) -C $(dir $(LEMON_DIR))
	sed -i -e 's/^CMAKE_MINIMUM_REQUIRED(VERSION 2.8)$$/CMAKE_MINIMUM_REQUIRED(VERSION 3.13)/' \
	       -e '/^CMAKE_POLICY(SET CMP0048 OLD)$$/d' $(LEMON_DIR)/CMakeLists.txt
	cmake -S $(LEMON_DIR) -B $(LEMON_DIR)/build -DCMAKE_BUILD_TYPE=Release \
	    -DCMAKE_CXX_STANDARD=17 -DBUILD_SHARED_LIBS=OFF \
	    -DLEMON_ENABLE_GLPK=NO -DLEMON_ENABLE_ILOG=NO \
	    -DLEMON_ENABLE_COIN=NO -DLEMON_ENABLE_SOPLEX=NO
	cmake --build $(LEMON_DIR)/build --target lemon

build/experiment_cpp: experiment_cpp.cpp build/libresilience.a $(LEMON_LIB)
	$(CXX) $(CPPFLAGS) $(CXXFLAGS) -std=c++17 -Wall $(LEMON_INCLUDES) $(LDFLAGS) $^ -o $@

clean:
	$(RM) -r build
