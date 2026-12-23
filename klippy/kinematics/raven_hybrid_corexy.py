# Code for handling the kinematics of hybrid-corexy robots, with the "inverted" belt layout
#
# Copyright (C) 2021  Fabrice Gallet <tircown@gmail.com>
# Copyright (C) 2026  ECOM Extensions Pty Ltd (the "inverted" option)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
#
# RavenOS: mainline Klipper's kinematics/hybrid_corexy.py plus one option (Q86 = 1). Printers whose X motor
# turns the other way round the belt path (Rat Rig V-Core 4 Hybrid / IDEX) set:
#
#   [printer]
#   kinematics: raven_hybrid_corexy
#
#   [raven_hybrid_corexy]
#   inverted: true
#
# Without that section (or with inverted: false) this is exactly mainline's hybrid_corexy.
# Linked into ~/klipper/klippy/kinematics/ by RavenOS's scripts/link-klipper-modules.sh.
import stepper
from . import idex_modes

SECTION = 'raven_hybrid_corexy'

# The hybrid-corexy kinematic is also known as Markforged kinematics
class RavenHybridCoreXYKinematics:
    def __init__(self, toolhead, config):
        self.printer = config.get_printer()
        self.inverted = False
        if config.has_section(SECTION):
            self.inverted = config.getsection(SECTION).getboolean(
                'inverted', False)
        # X carriage motor: x - y (mainline) or x + y (inverted)
        sign = 1. if self.inverted else -1.
        self.y_sign = sign
        # itersolve parameters
        # X can have a second motor ([stepper_x1], the B motor of a V-Core 4 Hybrid), like Y ([stepper_y1])
        self.rails = [ stepper.LookupMultiRail(config.getsection('stepper_x')),
                       stepper.LookupMultiRail(config.getsection('stepper_y')),
                       stepper.LookupMultiRail(config.getsection('stepper_z'))]
        # the X motors move with Y as well, so Y homing stops them too
        for s in self.rails[0].get_steppers():
            self.rails[1].get_endstops()[0][0].add_stepper(s)
        # The second X motor (B) sits on the other belt loop: same X, opposite Y coupling (x - sign * y).
        # Giving it the same coupling as A makes it turn the wrong way on every Y move (motors fight).
        x_steppers = self.rails[0].get_steppers()
        if len(x_steppers) > 2:
            raise config.error("raven_hybrid_corexy: at most two X motors ([stepper_x], [stepper_x1])")
        x_steppers[0].setup_itersolve('cartesian_stepper_alloc', 1., sign, 0.)
        if len(x_steppers) == 2:
            x_steppers[1].setup_itersolve('cartesian_stepper_alloc', 1., -sign, 0.)
        self.rails[1].setup_itersolve('cartesian_stepper_alloc', 0., 1., 0.)
        self.rails[2].setup_itersolve('cartesian_stepper_alloc', 0., 0., 1.)
        ranges = [r.get_range() for r in self.rails]
        self.axes_min = toolhead.Coord([r[0] for r in ranges])
        self.axes_max = toolhead.Coord([r[1] for r in ranges])
        self.dc_module = None
        if config.has_section('dual_carriage'):
            dc_config = config.getsection('dual_carriage')
            # dummy for cartesian config users
            dc_config.getchoice('axis', ['x'], default='x')
            # setup second dual carriage rail: the belt path runs the other
            # way round, so its Y coupling has the opposite sign
            self.rails.append(stepper.LookupRail(dc_config))
            self.rails[1].get_endstops()[0][0].add_stepper(
                self.rails[3].get_steppers()[0])
            self.rails[3].setup_itersolve('cartesian_stepper_alloc',
                                          1., -sign, 0.)
            self.dc_module = idex_modes.DualCarriages(
                    self.printer, [self.rails[0]], [self.rails[3]], axes=[0],
                    safe_dist=[dc_config.getfloat(
                        'safe_distance', None, minval=0.)])
        for s in self.get_steppers():
            s.set_trapq(toolhead.get_trapq())
        # Setup boundary checks
        max_velocity, max_accel = toolhead.get_max_velocity()
        self.max_z_velocity = config.getfloat(
            'max_z_velocity', max_velocity, above=0., maxval=max_velocity)
        self.max_z_accel = config.getfloat(
            'max_z_accel', max_accel, above=0., maxval=max_accel)
        self.limits = [(1.0, -1.0)] * 3
    def get_steppers(self):
        return [s for rail in self.rails for s in rail.get_steppers()]
    def calc_position(self, stepper_positions):
        pos = [stepper_positions[rail.get_name()] for rail in self.rails]
        # stepper = x + sign * y  ->  x = stepper - sign * y
        if (self.dc_module is not None and 'PRIMARY' == \
                    self.dc_module.get_status()['carriage_1']):
            return [pos[3] + self.y_sign * pos[1], pos[1], pos[2]]
        else:
            return [pos[0] - self.y_sign * pos[1], pos[1], pos[2]]
    def update_limits(self, i, range):
        l, h = self.limits[i]
        # Only update limits if this axis was already homed,
        # otherwise leave in un-homed state.
        if l <= h:
            self.limits[i] = range
    def set_position(self, newpos, homing_axes):
        for i, rail in enumerate(self.rails):
            rail.set_position(newpos)
        for axis_name in homing_axes:
            axis = "xyz".index(axis_name)
            rail = None
            if self.dc_module and axis == 0:
                rail = self.dc_module.get_primary_rail(axis)
            if rail is None:
                rail = self.rails[axis]
            self.limits[axis] = rail.get_range()
    def clear_homing_state(self, clear_axes):
        for axis, axis_name in enumerate("xyz"):
            if axis_name in clear_axes:
                self.limits[axis] = (1.0, -1.0)
    def home_axis(self, homing_state, axis, rail):
        position_min, position_max = rail.get_range()
        hi = rail.get_homing_info()
        homepos = [None, None, None, None]
        homepos[axis] = hi.position_endstop
        forcepos = list(homepos)
        if hi.positive_dir:
            forcepos[axis] -= 1.5 * (hi.position_endstop - position_min)
        else:
            forcepos[axis] += 1.5 * (position_max - hi.position_endstop)
        # Perform homing
        homing_state.home_rails([rail], forcepos, homepos)
    def home(self, homing_state):
        for axis in homing_state.get_axes():
            if self.dc_module is not None and axis == 0:
                self.dc_module.home(homing_state, axis)
            else:
                self.home_axis(homing_state, axis, self.rails[axis])
    def _check_endstops(self, move):
        end_pos = move.end_pos
        for i in (0, 1, 2):
            if (move.axes_d[i]
                and (end_pos[i] < self.limits[i][0]
                     or end_pos[i] > self.limits[i][1])):
                if self.limits[i][0] > self.limits[i][1]:
                    raise move.move_error("Must home axis first")
                raise move.move_error()
    def check_move(self, move):
        limits = self.limits
        xpos, ypos = move.end_pos[:2]
        if (xpos < limits[0][0] or xpos > limits[0][1]
            or ypos < limits[1][0] or ypos > limits[1][1]):
            self._check_endstops(move)
        if not move.axes_d[2]:
            # Normal XY move - use defaults
            return
        # Move with Z - update velocity and accel for slower Z axis
        self._check_endstops(move)
        z_ratio = move.move_d / abs(move.axes_d[2])
        move.limit_speed(
            self.max_z_velocity * z_ratio, self.max_z_accel * z_ratio)
    def get_status(self, eventtime):
        axes = [a for a, (l, h) in zip("xyz", self.limits) if l <= h]
        return {
            'homed_axes': "".join(axes),
            'axis_minimum': self.axes_min,
            'axis_maximum': self.axes_max,
            'inverted': self.inverted,
        }

def load_kinematics(toolhead, config):
    return RavenHybridCoreXYKinematics(toolhead, config)
