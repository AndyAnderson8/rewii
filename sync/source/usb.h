// The USB drive through d2x cIOS's own USB 2.0 module.
#ifndef REWII_SYNC_USB_H
#define REWII_SYNC_USB_H

#include <ogc/disc_io.h>

// For libfat: the drive in the port nearest the edge of the Wii, read through the cIOS.
// libogc's own driver can't see it there, because the cIOS takes over the USB 2.0 port.
extern const DISC_INTERFACE usb_cios;

#endif
