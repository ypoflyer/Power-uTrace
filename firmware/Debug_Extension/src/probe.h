#pragma once

#include <stdbool.h>
#include <stdint.h>

void probe_init(void);
void probe_set_online(bool online);
// Zero selects VTref. Manual levels belong to the open CDC connection.
bool probe_set_level(uint16_t mv);
void probe_release_level(void);
bool probe_ready(void);
bool probe_connected(void);
void probe_port_on(void);
void probe_port_off(void);
void probe_reset_line(bool released);
uint16_t probe_vtref(void);
uint16_t probe_vio(void);
void probe_command_begin(void);
void probe_command_end(void);
