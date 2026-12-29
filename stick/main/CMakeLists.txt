idf_component_register(
    SRCS "main.c" "config.c" "wifi.c" "usb_dev.c" "link.c" "nanodrop.c" "update.c" "restart.c"
         "net.c" "wire.c" "cable.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES esp_wifi esp_netif esp_event esp_timer nvs_flash tcp_transport mbedtls esp_app_format app_update
                 esp_hal_wdt espcoredump esp_eth lwip)

target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=esp_restart_noos")      # restart.c
target_link_libraries(${COMPONENT_LIB} INTERFACE "-u custom_app_desc")                # update.c: nothing here reads it
