# The stick's main/link.c and main/usb_dev.c, built for this computer: ../test_stick_link.py runs them against Puck's hub.
cmake_minimum_required(VERSION 3.22)
set(COMPONENTS main)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(stick_link_host)
