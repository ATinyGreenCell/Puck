# The stick's main/wire.c, main/cable.c and main/net.c on ESP-IDF's own Ethernet driver, interfaces, lwIP and DHCP server,
# for this computer: ../test_stick_wire.py plugs machines into it. Every use of memory is checked as it runs (ASan).
cmake_minimum_required(VERSION 3.22)
set(COMPONENTS main)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
idf_build_set_property(COMPILE_OPTIONS "-fsanitize=address" APPEND)
idf_build_set_property(COMPILE_OPTIONS "-g" APPEND)
idf_build_set_property(COMPILE_OPTIONS "-Wno-error" APPEND)     # (ESP-IDF's lwIP redefines something of Linux's)
idf_build_set_property(LINK_OPTIONS "-fsanitize=address" APPEND)
project(stick_wire_host)
