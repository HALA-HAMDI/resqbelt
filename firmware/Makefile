# Host checks for the firmware (no MCU needed):
#   make -C firmware test    -> unit tests of the portable code (AES-CMAC, SecOC, serial framing)
#   make -C firmware check   -> compiles both FRDM firmwares against SDK stand-in headers (catches C errors)
CC ?= gcc
INC = -Icommon -Imcx -Ifrdm2_vehicle_gw/source -I../shared/generated -Itest_stubs -I../keys -Itest_stubs/keys
CFLAGS = -std=gnu11 -Wall -Wextra -Wno-unused-parameter -fsyntax-only
COMMON = common/rq_aes_cmac.c common/rq_secoc.c common/rq_link.c common/rq_supervisor.c mcx/rq_mcx.c mcx/rq_node.c

test:
	$(MAKE) -C common test
check:
	@for f in $(COMMON) frdm2_vehicle_gw/source/main_vgw.c frdm2_vehicle_gw/source/rq_hmi.c frdm2_vehicle_gw/source/rq_hmi_draw.c frdm1_supervisor/source/main_sup.c; do \
	  $(CC) $(CFLAGS) $(INC) $$f || exit 1; done; \
	g++ -std=gnu++17 -Wall -Wextra -Werror -fsyntax-only -Itest_stubs/esp32 -I../shared/generated -I../keys -Itest_stubs/keys belt_node_esp32/src/main.cpp || exit 1; \
	g++ -std=gnu++17 -Wall -Wextra -Werror -fsyntax-only -DRQ_ATTACKER_FAKE_KEY -Itest_stubs/esp32 -I../shared/generated -I../keys -Itest_stubs/keys belt_node_esp32/src/main.cpp || exit 1; \
	echo "firmware syntax check OK (FRDM #1, FRDM #2, belt ESP32)"; \
	$(MAKE) -s check-v2x

# V2X nearby-car core (real mbedTLS on the PC, same code as on the ESP32): tests/test_v2x_core_c.py feeds it signed vectors
build/v2x_core_test: v2x_esp32/common/rq_v2x_core.h v2x_esp32/common/test_v2x_core.cpp
	mkdir -p build
	g++ -std=gnu++17 -O1 -Wall -Wextra -Werror -Iv2x_esp32/common -o $@ v2x_esp32/common/test_v2x_core.cpp -lmbedcrypto
check-v2x:
	g++ -std=gnu++17 -Wall -Wextra -Werror -fsyntax-only -Itest_stubs/esp32 -Iv2x_esp32/common -I../shared/generated -Itest_stubs/keys v2x_esp32/car/src/main.cpp
	g++ -std=gnu++17 -Wall -Wextra -Werror -fsyntax-only -Itest_stubs/esp32 v2x_esp32/gateway/src/main.cpp
	echo "firmware syntax check OK (V2X car + gateway ESP32)"
.PHONY: test check check-v2x
