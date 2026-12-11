# Host build of the portable firmware code (unit tests + shared library for the Python cross-check).
CC ?= gcc
CFLAGS = -std=c99 -O2 -Wall -Wextra -I. -I../../shared/generated
SRC = rq_aes_cmac.c rq_secoc.c rq_link.c rq_supervisor.c

test: build/test_host
	./build/test_host
build/test_host: $(SRC) test/test_host.c | build
	$(CC) $(CFLAGS) -o $@ $^
build/librq.so: $(SRC) | build
	$(CC) $(CFLAGS) -shared -fPIC -o $@ $^
build:
	mkdir -p build
clean:
	rm -rf build
.PHONY: test clean
