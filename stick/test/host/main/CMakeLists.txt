set(usb "../../../managed_components/espressif__usb")
if(NOT EXISTS "${CMAKE_CURRENT_LIST_DIR}/${usb}/include/usb/usb_host.h")
    message(FATAL_ERROR "The USB library's headers aren't here yet: tools/puck-stick build fetches them.")
endif()
idf_component_register(
    SRCS "host_main.c" "host_usb.c" "host_ota.c" "host_nvs.c" "host_wire.c" "${usb}/src/usb_helpers.c"
         "../../../main/link.c" "../../../main/usb_dev.c" "../../../main/nanodrop.c" "../../../main/update.c"
         "../../../main/config.c" "../../../main/net.c" "../../../main/cable.c"
    INCLUDE_DIRS "fake" "../../../main" "${usb}/include"
    PRIV_REQUIRES esp_timer tcp_transport mbedtls freertos log esp_system esp_partition)
# Headers of parts of ESP-IDF that it doesn't build for this computer: host_ota.c and host_nvs.c do what they say
idf_build_get_property(idf IDF_PATH)
target_include_directories(${COMPONENT_LIB} PRIVATE ${idf}/components/app_update/include
    ${idf}/components/bootloader_support/include ${idf}/components/esp_app_format/include
    ${idf}/components/esp_bootloader_format/include ${idf}/components/nvs_flash/include)
target_compile_definitions(${COMPONENT_LIB} PRIVATE TRIAL_S=8 TRIAL_HARD_S=11 "WELL_S=host_well_s()"
    LIT_HOUR_US=2000000 MAGNET_MS=6000 LOOK_MS=3000 USED_MS=5000 CONFIG_STICK_BOARD="p4-nano")
target_compile_options(${COMPONENT_LIB} PRIVATE "SHELL:-include ${CMAKE_CURRENT_LIST_DIR}/host_ota.h")
target_compile_options(${COMPONENT_LIB} PRIVATE -g -fsanitize=undefined -fno-sanitize-recover=undefined)
target_link_options(${COMPONENT_LIB} INTERFACE -fsanitize=undefined)
