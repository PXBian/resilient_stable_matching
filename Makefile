LEMON_LIB = build/lemon-1.3.1/build/lemon/libemon.a

.PHONY: all clean lemon

all:
	$(MAKE) -C updated all

lemon: $(LEMON_LIB)

$(LEMON_LIB): lemon-1.3.1.tar.gz pre-install.sh
	sh pre-install.sh

clean:
	$(MAKE) -C updated clean
	$(RM) -r build/lemon-1.3.1
