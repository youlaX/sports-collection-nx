#pragma once
#include <stdbool.h>

void update_start(void);           // looks for a newer version, on a thread of its own
const char* update_notice(void);   // what to show above the button hints, or NULL
bool update_can_install(void);     // a patch is ready to be used: offer X
bool update_busy(void);            // it is being downloaded or put in place: start no game now
void update_install_start(void);
void update_cancel(void);          // nothing changes, unless the files are being swapped already
void update_stop(void);
