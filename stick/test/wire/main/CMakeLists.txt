set(cjson "../../../managed_components/espressif__cjson/cJSON")
if(NOT EXISTS "${CMAKE_CURRENT_LIST_DIR}/${cjson}/cJSON.c")
    message(FATAL_ERROR "cJSON isn't here yet: tools/puck-stick build fetches it.")
endif()
idf_build_get_property(idf IDF_PATH)
idf_component_register(
    SRCS "chip.c" "machines.c" "puck.c" "timer.c" "${cjson}/cJSON.c"
         "../../../main/wire.c" "../../../main/cable.c" "../../../main/net.c"
         "${idf}/components/esp_eth/src/esp_eth.c" "${idf}/components/esp_eth/src/esp_eth_netif_glue.c"
    INCLUDE_DIRS "." "fake" "../../../main" "${cjson}"
         "${idf}/components/esp_eth/include" "${idf}/components/esp_hal_emac/include"
    PRIV_REQUIRES esp_timer esp_event esp_netif lwip mbedtls freertos log esp_system)
# ESP-IDF has no Ethernet for this computer, and so leaves the board's chip out of its headers
target_compile_options(${COMPONENT_LIB} PRIVATE "SHELL:-include ${CMAKE_CURRENT_LIST_DIR}/fake/board_chip.h")
target_compile_definitions(${COMPONENT_LIB} PRIVATE REST_S=8 AGAIN_S=4 AFTER_S=1 AHEAD_S=6
    CONFIG_STICK_PHY_ADDRESS=1 CONFIG_STICK_PHY_RESET=51)
# (so little of mbedTLS is used that the linker is past this by the time it is needed)
target_link_options(${COMPONENT_LIB} INTERFACE "SHELL:-u esp_mbedtls_mem_calloc")
