# Copyright (C) 2026 Leonardo Capossio - bard0 design
# SPDX-License-Identifier: Apache-2.0
# Author: Leonardo Capossio - bard0 design - hello@bard0.com
#
# mpfs_disco_rmap_top board exceptions. The clocks (the 50 MHz oscillator
# and the 100 MHz PF_CCC output) come from Libero's derived constraints
# (derive_constraints_sdc in the build script). SWITCH1 is synchronised in
# the fabric.

set_false_path -from [get_ports {SWITCH1}]
