# SPDX-License-Identifier: GPL-3.0-or-later · Copyright (C) 2026 ECOM Extensions Pty Ltd
#
# RavenOS bed mesh helper (T8 step C2, design-t8 §3.10): RAVEN_MESH_ZERO X= Y= makes the loaded bed mesh read 0 at
# that spot (nozzle coordinates), using mainline bed_mesh's own zero-reference function. After the nozzle touched the
# bed there (Beacon contact "true zero"), the mesh then doesn't move Z away from that touch.
#
#   [raven_mesh]          (no options)
#   RAVEN_MESH_ZERO X=<mm> Y=<mm>
#   RAVEN_MESH_AT X=<mm> Y=<mm>     how much the loaded mesh moves Z there (0 without a mesh), for the prime spot's height
#                                   (macros/priming.cfg)
#   status: last_zero, height (from RAVEN_MESH_AT)


class RavenMesh:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.last_zero = None
        self.height = 0.
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('RAVEN_MESH_ZERO', self.cmd_ZERO,
                               desc="Make the loaded bed mesh read 0 at X/Y (after a nozzle touch there)")
        gcode.register_command('RAVEN_MESH_AT', self.cmd_AT,
                               desc="How much the loaded bed mesh moves Z at X/Y")

    def cmd_AT(self, gcmd):
        x = gcmd.get_float('X')
        y = gcmd.get_float('Y')
        bed_mesh = self.printer.lookup_object('bed_mesh', None)
        mesh = bed_mesh.get_mesh() if bed_mesh is not None else None
        self.height = mesh.calc_z(x, y) if mesh is not None else 0.

    def cmd_ZERO(self, gcmd):
        x = gcmd.get_float('X')
        y = gcmd.get_float('Y')
        bed_mesh = self.printer.lookup_object('bed_mesh', None)
        if bed_mesh is None:
            raise gcmd.error("RAVEN_MESH_ZERO: this printer has no [bed_mesh]")
        mesh = bed_mesh.get_mesh()
        if mesh is None:
            raise gcmd.error("RAVEN_MESH_ZERO: no bed mesh is loaded")
        before = mesh.calc_z(x, y)
        mesh.set_zero_reference(x, y)
        # set_mesh again: fade target and the mesh shown in Mainsail follow the shifted mesh
        bed_mesh.set_mesh(mesh)
        self.last_zero = (x, y, before)
        gcmd.respond_info("Bed mesh zeroed at X %.2f Y %.2f (was %.4f mm there)" % (x, y, before))

    def get_status(self, eventtime):
        return {'last_zero': list(self.last_zero) if self.last_zero else None,
                'height': self.height}


def load_config(config):
    return RavenMesh(config)
