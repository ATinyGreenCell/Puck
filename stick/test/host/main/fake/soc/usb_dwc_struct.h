// The one register of the chip's USB port that usb_dev.c looks at: host_usb.c keeps it
#pragma once
#include <stdint.h>

typedef union {
    struct {
        uint32_t prtconnsts: 1, prtconndet: 1, prtena: 1, prtenchng: 1, prtovrcurract: 1, prtovrcurrchng: 1, prtres: 1;
        uint32_t prtsusp: 1, prtrst: 1, reserved_9: 1, prtlnsts: 2, prtpwr: 1, prttstctl: 4, prtspd: 2, reserved_19: 13;
    };
    uint32_t val;
} usb_dwc_hprt_reg_t;

typedef struct { volatile usb_dwc_hprt_reg_t hprt_reg; } usb_dwc_dev_t;

extern usb_dwc_dev_t USB_DWC_HS;
