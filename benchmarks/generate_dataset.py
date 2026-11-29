"""
generate_dataset.py — Synthetic Mechanical Component Benchmark Generator

Generates 32 distinct mechanical components across 8 categories:
- spur_gear (4)
- helical_gear (4)
- flange (4)
- stepped_shaft (4)
- bearing (4)
- bracket (4)
- plate_with_holes (4)
- mechanical_housing (4)

For each component:
1. Builds a verified B-Rep CAD solid in CadQuery / OpenCASCADE.
2. Exports reference STEP and STL to benchmarks/ground_truth/<comp_id>/
3. Saves ground-truth dimensional and feature metadata to metadata.json.
4. Renders multi-view images (top, isometric, side, oblique) and binary masks
   using VTK offscreen rendering to benchmarks/rendered_images/<comp_id>/
"""

import os
import sys
import json
import math
import time
import numpy as np
import cadquery as cq
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.GProp import GProp_GProps
from OCP.BRepGProp import BRepGProp
import vtk

GROUND_TRUTH_DIR = os.path.abspath("benchmarks/ground_truth")
RENDERED_DIR = os.path.abspath("benchmarks/rendered_images")
os.makedirs(GROUND_TRUTH_DIR, exist_ok=True)
os.makedirs(RENDERED_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# Solid Builders
# ---------------------------------------------------------------------------

def make_spur_gear(z, m, b, bore, keyway=None, hub=None):
    """Parametric spur gear with exact involute or approximated profile."""
    pitch_d = z * m
    outer_d = pitch_d + 2.0 * m
    root_d = max(pitch_d - 2.5 * m, bore + 4.0)
    
    # Base cylinder
    gear = cq.Workplane("XY").circle(outer_d / 2.0).extrude(b)
    
    # Cut teeth spaces
    for i in range(z):
        angle = 360.0 * i / z
        wp = (
            gear.faces(">Z").workplane()
            .transformed(rotate=(0, 0, angle))
            .moveTo(pitch_d / 2.0, 0)
        )
        cut_w = math.pi * m * 0.52
        cut_depth = (outer_d - root_d) / 2.0 + 0.2
        # Cut a trapezoidal tooth space
        gear = wp.rect(cut_depth, cut_w).cutThruAll()
        
    # Central bore
    gear = gear.faces(">Z").workplane().circle(bore / 2.0).cutThruAll()
    
    # Keyway
    if keyway:
        kw_w, kw_d = keyway
        gear = (
            gear.faces(">Z").workplane()
            .moveTo(0, bore / 2.0 + kw_d / 2.0)
            .rect(kw_w, kw_d)
            .cutThruAll()
        )
        
    # Optional Hub
    if hub:
        hub_d, hub_h = hub
        hub_solid = (
            cq.Workplane("XY")
            .workplane(offset=b)
            .circle(hub_d / 2.0)
            .circle(bore / 2.0)
            .extrude(hub_h)
        )
        gear = gear.union(hub_solid)
        
    return gear

def make_helical_gear(z, m, b, beta_deg, bore, hub=None):
    """Parametric helical gear using twisted extrude."""
    pitch_d = z * m
    outer_d = pitch_d + 2.0 * m
    root_d = max(pitch_d - 2.5 * m, bore + 4.0)
    
    # Build 2D tooth profile on XY plane
    # Circle base
    profile = cq.Workplane("XY").circle(outer_d / 2.0)
    # Approximate twist angle in degrees over face width b
    lead = (math.pi * pitch_d) / math.tan(math.radians(abs(beta_deg)))
    twist_angle = (360.0 * b) / lead
    if beta_deg < 0:
        twist_angle = -twist_angle
        
    gear = profile.twistExtrude(b, twist_angle)
    # Cut teeth spaces with matching twist
    for i in range(z):
        angle = 360.0 * i / z
        cut_w = math.pi * m * 0.52
        cut_depth = (outer_d - root_d) / 2.0 + 0.2
        cutter = (
            cq.Workplane("XY")
            .transformed(rotate=(0, 0, angle))
            .moveTo(pitch_d / 2.0, 0)
            .rect(cut_depth, cut_w)
            .twistExtrude(b * 1.05, twist_angle)
            .translate((0, 0, -b * 0.025))
        )
        gear = gear.cut(cutter)
        
    # Central bore
    bore_cutter = cq.Workplane("XY").circle(bore / 2.0).extrude(b * 1.5).translate((0, 0, -b * 0.25))
    gear = gear.cut(bore_cutter)
    
    if hub:
        hub_d, hub_h = hub
        hub_solid = (
            cq.Workplane("XY")
            .workplane(offset=b)
            .circle(hub_d / 2.0)
            .circle(bore / 2.0)
            .extrude(hub_h)
        )
        gear = gear.union(hub_solid)
        
    return gear

def make_flange(od, id_bore, thickness, bolt_count, bolt_d, bcd, boss_d=None, boss_h=0):
    flange = cq.Workplane("XY").circle(od / 2.0).extrude(thickness)
    if boss_d and boss_h > 0:
        boss = (
            cq.Workplane("XY")
            .workplane(offset=thickness)
            .circle(boss_d / 2.0)
            .extrude(boss_h)
        )
        flange = flange.union(boss)
        
    # Central bore
    flange = flange.faces(">Z").workplane().circle(id_bore / 2.0).cutThruAll()
    
    # Bolt holes
    for i in range(bolt_count):
        ang = 2.0 * math.pi * i / bolt_count
        bx = (bcd / 2.0) * math.cos(ang)
        by = (bcd / 2.0) * math.sin(ang)
        flange = flange.faces("<Z").workplane().moveTo(bx, by).circle(bolt_d / 2.0).cutThruAll()
        
    return flange

def make_stepped_shaft(stages, keyways=None, grooves=None):
    """
    stages: list of (diameter, length)
    """
    shaft = None
    curr_z = 0
    for d, l in stages:
        stage = cq.Workplane("XY").workplane(offset=curr_z).circle(d / 2.0).extrude(l)
        shaft = stage if shaft is None else shaft.union(stage)
        curr_z += l
        
    # Keyways: list of (stage_idx, w, depth, length)
    if keyways:
        for kw in keyways:
            idx, kw_w, kw_d, kw_l = kw
            z_start = sum(s[1] for s in stages[:idx]) + 5.0
            d = stages[idx][0]
            cutter = (
                cq.Workplane("XZ")
                .workplane(offset=d / 2.0)
                .moveTo(z_start + kw_l / 2.0, 0)
                .rect(kw_l, kw_w)
                .extrude(-kw_d)
            )
            shaft = shaft.cut(cutter)
            
    # Grooves: list of (z_pos, width, inner_d)
    if grooves:
        for gz, gw, gid in grooves:
            outer_cut_d = 100.0
            ring = (
                cq.Workplane("XY")
                .workplane(offset=gz)
                .circle(outer_cut_d / 2.0)
                .circle(gid / 2.0)
                .extrude(gw)
            )
            shaft = shaft.cut(ring)
            
    return shaft

def make_bearing(od, id_bore, b, num_balls):
    # Outer ring
    outer_wall = (od - id_bore) * 0.22
    ring_outer = (
        cq.Workplane("XY")
        .circle(od / 2.0)
        .circle(od / 2.0 - outer_wall)
        .extrude(b)
    )
    # Inner ring
    inner_wall = (od - id_bore) * 0.22
    ring_inner = (
        cq.Workplane("XY")
        .circle(id_bore / 2.0 + inner_wall)
        .circle(id_bore / 2.0)
        .extrude(b)
    )
    bearing = ring_outer.union(ring_inner)
    
    # Balls
    pitch_r = (od + id_bore) / 4.0
    ball_r = (od / 2.0 - outer_wall - (id_bore / 2.0 + inner_wall)) * 0.45
    for i in range(num_balls):
        ang = 2.0 * math.pi * i / num_balls
        bx = pitch_r * math.cos(ang)
        by = pitch_r * math.sin(ang)
        ball = cq.Workplane("XY").transformed(offset=(bx, by, b / 2.0)).sphere(ball_r)
        bearing = bearing.union(ball)
        
    return bearing

def make_bracket_l(base_w, base_l, upright_h, t, hole_d=8, rib_t=0):
    bracket = (
        cq.Workplane("XY")
        .box(base_w, base_l, t, centered=(True, False, False))
    )
    upright = (
        cq.Workplane("XZ")
        .box(base_w, upright_h, t, centered=(True, False, False))
    )
    bracket = bracket.union(upright)
    
    # Holes in base
    bracket = (
        bracket.faces("<Z").workplane()
        .moveTo(-base_w / 4.0, base_l * 0.65).circle(hole_d / 2.0)
        .moveTo(base_w / 4.0, base_l * 0.65).circle(hole_d / 2.0)
        .cutThruAll()
    )
    # Holes in upright
    bracket = (
        bracket.faces("<Y").workplane()
        .moveTo(-base_w / 4.0, upright_h * 0.65).circle(hole_d / 2.0)
        .moveTo(base_w / 4.0, upright_h * 0.65).circle(hole_d / 2.0)
        .cutThruAll()
    )
    
    if rib_t > 0:
        pts = [(0, t), (0, upright_h * 0.8), (base_l * 0.8, t)]
        rib = (
            cq.Workplane("YZ")
            .polyline(pts).close()
            .extrude(rib_t / 2.0, both=True)
        )
        bracket = bracket.union(rib)
        
    return bracket

def make_bracket_u(base_w, base_l, upright_h, t, pin_bore=16):
    bracket = cq.Workplane("XY").box(base_w, base_l, t, centered=(True, True, False))
    up1 = (
        cq.Workplane("XZ")
        .workplane(offset=-base_l / 2.0 + t / 2.0)
        .workplane(offset=0)
        .box(base_w, upright_h, t, centered=(True, False, True))
        .translate((0, -base_l / 2.0 + t / 2.0, t))
    )
    up2 = (
        cq.Workplane("XZ")
        .box(base_w, upright_h, t, centered=(True, False, True))
        .translate((0, base_l / 2.0 - t / 2.0, t))
    )
    bracket = bracket.union(up1).union(up2)
    
    # Pin bore through both uprights
    cutter = (
        cq.Workplane("YZ")
        .transformed(offset=(0, t + upright_h * 0.6, 0))
        .circle(pin_bore / 2.0)
        .extrude(base_w * 1.5, both=True)
    )
    bracket = bracket.cut(cutter)
    return bracket

def make_plate_with_holes(shape_type, dims, holes):
    """
    shape_type: 'rect', 'triangle', 'circle'
    """
    if shape_type == 'rect':
        w, l, t = dims
        plate = cq.Workplane("XY").box(w, l, t, centered=(True, True, False))
    elif shape_type == 'circle':
        d, t = dims
        plate = cq.Workplane("XY").circle(d / 2.0).extrude(t)
    elif shape_type == 'triangle':
        side, t = dims
        h = side * math.sqrt(3) / 2.0
        pts = [(0, 2.0 * h / 3.0), (-side / 2.0, -h / 3.0), (side / 2.0, -h / 3.0)]
        plate = cq.Workplane("XY").polyline(pts).close().extrude(t)
        
    for hx, hy, hd in holes:
        plate = plate.faces(">Z").workplane().moveTo(hx, hy).circle(hd / 2.0).cutThruAll()
        
    return plate

def make_housing(housing_type, params):
    if housing_type == 'pillow_block':
        base_w, base_l, base_h = params['base']
        body_d, body_h = params['body']
        bore_d = params['bore']
        
        base = cq.Workplane("XY").box(base_w, base_l, base_h, centered=(True, True, False))
        body = (
            cq.Workplane("XY")
            .workplane(offset=base_h)
            .circle(body_d / 2.0)
            .extrude(body_h)
        )
        housing = base.union(body)
        # Bore
        housing = housing.faces(">Z").workplane().circle(bore_d / 2.0).cutThruAll()
        # 2 mounting slots
        slot_w, slot_l = 10, 20
        housing = (
            housing.faces("<Z").workplane()
            .moveTo(-base_w / 2.0 + 20, 0).slot2D(slot_l, slot_w).cutThruAll()
        )
        housing = (
            housing.faces("<Z").workplane()
            .moveTo(base_w / 2.0 - 20, 0).slot2D(slot_l, slot_w).cutThruAll()
        )
        return housing
        
    elif housing_type == 'flanged_cylindrical':
        flange_d, flange_t = params['flange']
        body_d, body_h = params['body']
        bore_d1, bore_d2 = params['bores']
        
        flange = cq.Workplane("XY").circle(flange_d / 2.0).extrude(flange_t)
        body = (
            cq.Workplane("XY")
            .workplane(offset=flange_t)
            .circle(body_d / 2.0)
            .extrude(body_h)
        )
        housing = flange.union(body)
        
        # Flange bolt holes
        for i in range(params.get('bolts', 4)):
            ang = 2.0 * math.pi * i / params.get('bolts', 4)
            bx = (params['bcd'] / 2.0) * math.cos(ang)
            by = (params['bcd'] / 2.0) * math.sin(ang)
            housing = housing.faces("<Z").workplane().moveTo(bx, by).circle(params['bolt_d'] / 2.0).cutThruAll()
            
        # Stepped bore
        housing = housing.faces(">Z").workplane().circle(bore_d1 / 2.0).cutBlind(-body_h * 0.6)
        housing = housing.faces("<Z").workplane().circle(bore_d2 / 2.0).cutThruAll()
        return housing
        
    elif housing_type == 'enclosure':
        w, l, h, t = params['w'], params['l'], params['h'], params['t']
        outer = cq.Workplane("XY").box(w, l, h, centered=(True, True, False))
        inner = (
            cq.Workplane("XY")
            .workplane(offset=t)
            .box(w - 2 * t, l - 2 * t, h, centered=(True, True, False))
        )
        housing = outer.cut(inner)
        # Mounting flange holes around rim
        for i, (hx, hy) in enumerate([
            (-w/2 + 5, -l/2 + 5), (w/2 - 5, -l/2 + 5),
            (-w/2 + 5, l/2 - 5), (w/2 - 5, l/2 - 5),
            (0, -l/2 + 5), (0, l/2 - 5)
        ]):
            housing = housing.faces(">Z").workplane().moveTo(hx, hy).circle(2.5).cutThruAll()
        return housing
        
    elif housing_type == 'dual_support':
        base_w, base_l, base_h = params['base']
        post_w, post_l, post_h = params['post']
        bore_d = params['bore']
        
        base = cq.Workplane("XY").box(base_w, base_l, base_h, centered=(True, True, False))
        p1 = (
            cq.Workplane("XY")
            .workplane(offset=base_h)
            .box(post_w, post_l, post_h, centered=(True, True, False))
            .translate((-base_w / 3.0, 0, 0))
        )
        p2 = (
            cq.Workplane("XY")
            .workplane(offset=base_h)
            .box(post_w, post_l, post_h, centered=(True, True, False))
            .translate((base_w / 3.0, 0, 0))
        )
        housing = base.union(p1).union(p2)
        # In-line coaxial bores
        cutter = (
            cq.Workplane("YZ")
            .transformed(offset=(0, base_h + post_h * 0.65, 0))
            .circle(bore_d / 2.0)
            .extrude(base_w * 1.5, both=True)
        )
        housing = housing.cut(cutter)
        return housing

# ---------------------------------------------------------------------------
# Component Catalog Definitions (32 components)
# ---------------------------------------------------------------------------

COMPONENTS = [
    # 1. Spur Gears (4)
    {
        "id": "spur_gear_01",
        "category": "spur_gear",
        "name": "Standard Spur Gear 16T m2.0",
        "builder": lambda: make_spur_gear(z=16, m=2.0, b=12.0, bore=10.0, keyway=(3.0, 1.5)),
        "dims": {"outer_diameter": 36.0, "pitch_diameter": 32.0, "root_diameter": 31.0, "face_width": 12.0, "bore": 10.0},
        "features": {"tooth_count": 16, "module": 2.0, "keyway": True, "holes": 1}
    },
    {
        "id": "spur_gear_02",
        "category": "spur_gear",
        "name": "Spur Gear 24T m1.5",
        "builder": lambda: make_spur_gear(z=24, m=1.5, b=10.0, bore=12.0, keyway=(4.0, 2.0)),
        "dims": {"outer_diameter": 39.0, "pitch_diameter": 36.0, "root_diameter": 35.25, "face_width": 10.0, "bore": 12.0},
        "features": {"tooth_count": 24, "module": 1.5, "keyway": True, "holes": 1}
    },
    {
        "id": "spur_gear_03",
        "category": "spur_gear",
        "name": "Hubbed Spur Gear 36T m1.0",
        "builder": lambda: make_spur_gear(z=36, m=1.0, b=8.0, bore=10.0, hub=(20.0, 6.0)),
        "dims": {"outer_diameter": 38.0, "pitch_diameter": 36.0, "root_diameter": 35.5, "face_width": 14.0, "bore": 10.0, "hub_diameter": 20.0},
        "features": {"tooth_count": 36, "module": 1.0, "hub": True, "holes": 1}
    },
    {
        "id": "spur_gear_04",
        "category": "spur_gear",
        "name": "Transmission Spur Gear 44T m1.5",
        "builder": lambda: make_spur_gear(z=44, m=1.5, b=14.0, bore=20.0, keyway=(6.0, 3.0), hub=(35.0, 6.0)),
        "dims": {"outer_diameter": 69.0, "pitch_diameter": 66.0, "root_diameter": 65.25, "face_width": 20.0, "bore": 20.0, "hub_diameter": 35.0},
        "features": {"tooth_count": 44, "module": 1.5, "keyway": True, "hub": True, "holes": 1}
    },

    # 2. Helical Gears (4)
    {
        "id": "helical_gear_01",
        "category": "helical_gear",
        "name": "Helical Pinion 18T 15deg",
        "builder": lambda: make_helical_gear(z=18, m=1.5, b=15.0, beta_deg=15.0, bore=12.0),
        "dims": {"outer_diameter": 30.0, "pitch_diameter": 27.0, "face_width": 15.0, "bore": 12.0, "helix_angle_deg": 15.0},
        "features": {"tooth_count": 18, "helix_angle": 15.0, "holes": 1}
    },
    {
        "id": "helical_gear_02",
        "category": "helical_gear",
        "name": "Left-Hand Helical Gear 28T 20deg",
        "builder": lambda: make_helical_gear(z=28, m=1.25, b=12.0, beta_deg=-20.0, bore=15.0),
        "dims": {"outer_diameter": 37.5, "pitch_diameter": 35.0, "face_width": 12.0, "bore": 15.0, "helix_angle_deg": -20.0},
        "features": {"tooth_count": 28, "helix_angle": -20.0, "holes": 1}
    },
    {
        "id": "helical_gear_03",
        "category": "helical_gear",
        "name": "High-Angle Helical Gear 32T 25deg",
        "builder": lambda: make_helical_gear(z=32, m=1.5, b=18.0, beta_deg=25.0, bore=16.0, hub=(28.0, 6.0)),
        "dims": {"outer_diameter": 51.0, "pitch_diameter": 48.0, "face_width": 24.0, "bore": 16.0, "helix_angle_deg": 25.0},
        "features": {"tooth_count": 32, "helix_angle": 25.0, "hub": True, "holes": 1}
    },
    {
        "id": "helical_gear_04",
        "category": "helical_gear",
        "name": "Fine-Pitch Helical Gear 40T 15deg",
        "builder": lambda: make_helical_gear(z=40, m=1.0, b=10.0, beta_deg=-15.0, bore=14.0),
        "dims": {"outer_diameter": 42.0, "pitch_diameter": 40.0, "face_width": 10.0, "bore": 14.0, "helix_angle_deg": -15.0},
        "features": {"tooth_count": 40, "helix_angle": -15.0, "holes": 1}
    },

    # 3. Flanges (4)
    {
        "id": "flange_01",
        "category": "flange",
        "name": "4-Bolt Pipe Flange 90mm",
        "builder": lambda: make_flange(od=90.0, id_bore=30.0, thickness=12.0, bolt_count=4, bolt_d=10.0, bcd=65.0, boss_d=50.0, boss_h=10.0),
        "dims": {"outer_diameter": 90.0, "bore": 30.0, "thickness": 22.0, "flange_thickness": 12.0, "boss_diameter": 50.0, "bcd": 65.0},
        "features": {"bolt_count": 4, "bolt_diameter": 10.0, "holes": 5}
    },
    {
        "id": "flange_02",
        "category": "flange",
        "name": "6-Bolt Industrial Flange 110mm",
        "builder": lambda: make_flange(od=110.0, id_bore=40.0, thickness=14.0, bolt_count=6, bolt_d=12.0, bcd=85.0, boss_d=65.0, boss_h=12.0),
        "dims": {"outer_diameter": 110.0, "bore": 40.0, "thickness": 26.0, "flange_thickness": 14.0, "boss_diameter": 65.0, "bcd": 85.0},
        "features": {"bolt_count": 6, "bolt_diameter": 12.0, "holes": 7}
    },
    {
        "id": "flange_03",
        "category": "flange",
        "name": "8-Bolt Heavy Flange 130mm",
        "builder": lambda: make_flange(od=130.0, id_bore=50.0, thickness=16.0, bolt_count=8, bolt_d=14.0, bcd=100.0, boss_d=75.0, boss_h=15.0),
        "dims": {"outer_diameter": 130.0, "bore": 50.0, "thickness": 31.0, "flange_thickness": 16.0, "boss_diameter": 75.0, "bcd": 100.0},
        "features": {"bolt_count": 8, "bolt_diameter": 14.0, "holes": 9}
    },
    {
        "id": "flange_04",
        "category": "flange",
        "name": "12-Bolt High-Pressure Flange 160mm",
        "builder": lambda: make_flange(od=160.0, id_bore=65.0, thickness=18.0, bolt_count=12, bolt_d=14.0, bcd=125.0, boss_d=95.0, boss_h=20.0),
        "dims": {"outer_diameter": 160.0, "bore": 65.0, "thickness": 38.0, "flange_thickness": 18.0, "boss_diameter": 95.0, "bcd": 125.0},
        "features": {"bolt_count": 12, "bolt_diameter": 14.0, "holes": 13}
    },

    # 4. Stepped Shafts (4)
    {
        "id": "stepped_shaft_01",
        "category": "stepped_shaft",
        "name": "Two-Stage Drive Shaft",
        "builder": lambda: make_stepped_shaft(stages=[(20.0, 40.0), (25.0, 60.0)]),
        "dims": {"length": 100.0, "max_diameter": 25.0, "min_diameter": 20.0, "stage_count": 2},
        "features": {"stage_count": 2, "holes": 0}
    },
    {
        "id": "stepped_shaft_02",
        "category": "stepped_shaft",
        "name": "Three-Stage Shaft with Snap-Ring Groove",
        "builder": lambda: make_stepped_shaft(
            stages=[(15.0, 30.0), (25.0, 50.0), (20.0, 40.0)],
            grooves=[(40.0, 2.0, 22.0)]
        ),
        "dims": {"length": 120.0, "max_diameter": 25.0, "min_diameter": 15.0, "stage_count": 3},
        "features": {"stage_count": 3, "grooves": 1, "holes": 0}
    },
    {
        "id": "stepped_shaft_03",
        "category": "stepped_shaft",
        "name": "Four-Stage Transmission Spindle",
        "builder": lambda: make_stepped_shaft(
            stages=[(18.0, 25.0), (24.0, 40.0), (30.0, 35.0), (22.0, 30.0)],
            keyways=[(1, 5.0, 2.5, 20.0)]
        ),
        "dims": {"length": 130.0, "max_diameter": 30.0, "min_diameter": 18.0, "stage_count": 4},
        "features": {"stage_count": 4, "keyways": 1, "holes": 0}
    },
    {
        "id": "stepped_shaft_04",
        "category": "stepped_shaft",
        "name": "Heavy Four-Stage Machine Shaft",
        "builder": lambda: make_stepped_shaft(
            stages=[(25.0, 35.0), (35.0, 60.0), (45.0, 20.0), (30.0, 45.0)],
            grooves=[(50.0, 3.0, 31.0)]
        ),
        "dims": {"length": 160.0, "max_diameter": 45.0, "min_diameter": 25.0, "stage_count": 4},
        "features": {"stage_count": 4, "grooves": 1, "holes": 0}
    },

    # 5. Bearings (4)
    {
        "id": "bearing_01",
        "category": "bearing",
        "name": "Deep Groove Ball Bearing 6000",
        "builder": lambda: make_bearing(od=26.0, id_bore=10.0, b=8.0, num_balls=6),
        "dims": {"outer_diameter": 26.0, "bore": 10.0, "width": 8.0},
        "features": {"ball_count": 6, "holes": 1}
    },
    {
        "id": "bearing_02",
        "category": "bearing",
        "name": "Deep Groove Ball Bearing 6202",
        "builder": lambda: make_bearing(od=35.0, id_bore=15.0, b=11.0, num_balls=7),
        "dims": {"outer_diameter": 35.0, "bore": 15.0, "width": 11.0},
        "features": {"ball_count": 7, "holes": 1}
    },
    {
        "id": "bearing_03",
        "category": "bearing",
        "name": "Deep Groove Ball Bearing 6204",
        "builder": lambda: make_bearing(od=47.0, id_bore=20.0, b=14.0, num_balls=8),
        "dims": {"outer_diameter": 47.0, "bore": 20.0, "width": 14.0},
        "features": {"ball_count": 8, "holes": 1}
    },
    {
        "id": "bearing_04",
        "category": "bearing",
        "name": "Heavy Ball Bearing 6306",
        "builder": lambda: make_bearing(od=72.0, id_bore=30.0, b=19.0, num_balls=8),
        "dims": {"outer_diameter": 72.0, "bore": 30.0, "width": 19.0},
        "features": {"ball_count": 8, "holes": 1}
    },

    # 6. Mechanical Brackets (4)
    {
        "id": "bracket_01",
        "category": "bracket",
        "name": "Standard L-Bracket 60x40",
        "builder": lambda: make_bracket_l(base_w=40.0, base_l=60.0, upright_h=60.0, t=8.0, hole_d=8.0),
        "dims": {"width": 40.0, "length": 60.0, "height": 60.0, "thickness": 8.0},
        "features": {"holes": 4, "type": "L-bracket"}
    },
    {
        "id": "bracket_02",
        "category": "bracket",
        "name": "Rib-Stiffened Heavy L-Bracket",
        "builder": lambda: make_bracket_l(base_w=50.0, base_l=80.0, upright_h=80.0, t=10.0, hole_d=10.0, rib_t=6.0),
        "dims": {"width": 50.0, "length": 80.0, "height": 80.0, "thickness": 10.0},
        "features": {"holes": 4, "rib": True, "type": "stiffened_L"}
    },
    {
        "id": "bracket_03",
        "category": "bracket",
        "name": "Clevis U-Bracket 70x50",
        "builder": lambda: make_bracket_u(base_w=50.0, base_l=70.0, upright_h=50.0, t=8.0, pin_bore=16.0),
        "dims": {"width": 50.0, "length": 70.0, "height": 58.0, "thickness": 8.0, "bore": 16.0},
        "features": {"holes": 1, "type": "U-bracket"}
    },
    {
        "id": "bracket_04",
        "category": "bracket",
        "name": "Slotted Heavy L-Bracket",
        "builder": lambda: make_bracket_l(base_w=60.0, base_l=100.0, upright_h=70.0, t=10.0, hole_d=12.0),
        "dims": {"width": 60.0, "length": 100.0, "height": 70.0, "thickness": 10.0},
        "features": {"holes": 4, "type": "slotted_L"}
    },

    # 7. Plates with Holes (4)
    {
        "id": "plate_01",
        "category": "plate_with_holes",
        "name": "Rectangular 5-Hole Mounting Plate",
        "builder": lambda: make_plate_with_holes(
            shape_type='rect',
            dims=(100.0, 70.0, 10.0),
            holes=[(-35.0, -22.0, 9.0), (35.0, -22.0, 9.0), (-35.0, 22.0, 9.0), (35.0, 22.0, 9.0), (0.0, 0.0, 32.0)]
        ),
        "dims": {"width": 100.0, "length": 70.0, "thickness": 10.0, "central_bore": 32.0},
        "features": {"holes": 5, "type": "rectangular"}
    },
    {
        "id": "plate_02",
        "category": "plate_with_holes",
        "name": "Triangular 4-Hole Flange Plate",
        "builder": lambda: make_plate_with_holes(
            shape_type='triangle',
            dims=(110.0, 12.0),
            holes=[(0.0, 40.0, 11.0), (-35.0, -20.0, 11.0), (35.0, -20.0, 11.0), (0.0, 0.0, 25.0)]
        ),
        "dims": {"side": 110.0, "thickness": 12.0, "central_bore": 25.0},
        "features": {"holes": 4, "type": "triangular"}
    },
    {
        "id": "plate_03",
        "category": "plate_with_holes",
        "name": "Circular 7-Hole Indexing Disc",
        "builder": lambda: make_plate_with_holes(
            shape_type='circle',
            dims=(115.0, 12.0),
            holes=[
                (40.0 * math.cos(2*math.pi*i/6), 40.0 * math.sin(2*math.pi*i/6), 10.0)
                for i in range(6)
            ] + [(0.0, 0.0, 35.0)]
        ),
        "dims": {"outer_diameter": 115.0, "thickness": 12.0, "central_bore": 35.0},
        "features": {"holes": 7, "type": "circular"}
    },
    {
        "id": "plate_04",
        "category": "plate_with_holes",
        "name": "Multi-Hole Fixture Base Plate 120x90",
        "builder": lambda: make_plate_with_holes(
            shape_type='rect',
            dims=(120.0, 90.0, 15.0),
            holes=[
                (x, y, 9.0)
                for x in [-40.0, -13.3, 13.3, 40.0]
                for y in [-25.0, 25.0]
            ] + [(0.0, 0.0, 6.0)]
        ),
        "dims": {"width": 120.0, "length": 90.0, "thickness": 15.0},
        "features": {"holes": 9, "type": "grid_pattern"}
    },

    # 8. Mechanical Housings (4)
    {
        "id": "housing_01",
        "category": "mechanical_housing",
        "name": "Pillow Block Bearing Housing",
        "builder": lambda: make_housing('pillow_block', {
            'base': (120.0, 40.0, 18.0),
            'body': (70.0, 45.0),
            'bore': 47.0
        }),
        "dims": {"width": 120.0, "length": 40.0, "height": 63.0, "bore": 47.0},
        "features": {"bore": 47.0, "holes": 3, "type": "pillow_block"}
    },
    {
        "id": "housing_02",
        "category": "mechanical_housing",
        "name": "Flanged Cylindrical Bearing Housing",
        "builder": lambda: make_housing('flanged_cylindrical', {
            'flange': (100.0, 12.0),
            'body': (60.0, 50.0),
            'bores': (42.0, 35.0),
            'bolts': 4,
            'bolt_d': 10.0,
            'bcd': 80.0
        }),
        "dims": {"outer_diameter": 100.0, "height": 62.0, "body_diameter": 60.0, "bore": 42.0},
        "features": {"holes": 5, "type": "flanged_cylindrical"}
    },
    {
        "id": "housing_03",
        "category": "mechanical_housing",
        "name": "Cast Gearbox Enclosure Cover",
        "builder": lambda: make_housing('enclosure', {
            'w': 110.0, 'l': 80.0, 'h': 45.0, 't': 6.0
        }),
        "dims": {"width": 110.0, "length": 80.0, "height": 45.0, "wall_thickness": 6.0},
        "features": {"holes": 6, "type": "enclosure"}
    },
    {
        "id": "housing_04",
        "category": "mechanical_housing",
        "name": "Dual-Bearing Support Strut",
        "builder": lambda: make_housing('dual_support', {
            'base': (140.0, 50.0, 15.0),
            'post': (25.0, 45.0, 60.0),
            'bore': 30.0
        }),
        "dims": {"width": 140.0, "length": 50.0, "height": 75.0, "bore": 30.0},
        "features": {"bore": 30.0, "holes": 1, "type": "dual_support"}
    }
]

# ---------------------------------------------------------------------------
# VTK Offscreen Multi-View Renderer
# ---------------------------------------------------------------------------

def render_mesh_views(stl_path, out_dir):
    """
    Renders top, isometric, side, oblique views and corresponding binary masks.
    """
    os.makedirs(out_dir, exist_ok=True)
    mask_dir = os.path.join(out_dir, "masks")
    os.makedirs(mask_dir, exist_ok=True)
    
    reader = vtk.vtkSTLReader()
    reader.SetFileName(stl_path)
    reader.Update()
    
    poly_data = reader.GetOutput()
    
    # Compute center and bounds
    bounds = poly_data.GetBounds()
    cx = (bounds[0] + bounds[1]) / 2.0
    cy = (bounds[2] + bounds[3]) / 2.0
    cz = (bounds[4] + bounds[5]) / 2.0
    max_dim = max(bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4])
    cam_dist = max_dim * 2.8
    
    views = [
        ("top", (cx, cy, cz + cam_dist), (cx, cy, cz), (0, 1, 0)),
        ("isometric", (cx + cam_dist * 0.7, cy - cam_dist * 0.7, cz + cam_dist * 0.7), (cx, cy, cz), (0, 0, 1)),
        ("side", (cx + cam_dist, cy, cz), (cx, cy, cz), (0, 0, 1)),
        ("oblique", (cx - cam_dist * 0.6, cy - cam_dist * 0.6, cz + cam_dist * 0.5), (cx, cy, cz), (0, 0, 1)),
    ]
    
    # 1. Shaded Image Rendering
    ren = vtk.vtkRenderer()
    rw = vtk.vtkRenderWindow()
    rw.SetOffScreenRendering(1)
    rw.SetSize(640, 480)
    rw.AddRenderer(ren)
    
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(reader.GetOutputPort())
    
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.85, 0.75, 0.55)  # Machined bronze/steel
    actor.GetProperty().SetSpecular(0.4)
    actor.GetProperty().SetSpecularPower(20.0)
    actor.GetProperty().SetAmbient(0.2)
    actor.GetProperty().SetDiffuse(0.8)
    ren.AddActor(actor)
    ren.SetBackground(0.95, 0.95, 0.95)  # Light workshop background
    
    for view_name, cam_pos, focal_pos, view_up in views:
        cam = ren.GetActiveCamera()
        cam.SetPosition(cam_pos)
        cam.SetFocalPoint(focal_pos)
        cam.SetViewUp(view_up)
        ren.ResetCameraClippingRange()
        rw.Render()
        
        w2i = vtk.vtkWindowToImageFilter()
        w2i.SetInput(rw)
        w2i.Update()
        
        writer = vtk.vtkPNGWriter()
        img_path = os.path.join(out_dir, f"{view_name}.png")
        writer.SetFileName(img_path)
        writer.SetInputConnection(w2i.GetOutputPort())
        writer.Write()
        
    # 2. Binary Mask Rendering (White on Black)
    ren.RemoveActor(actor)
    mask_actor = vtk.vtkActor()
    mask_actor.SetMapper(mapper)
    mask_actor.GetProperty().SetColor(1.0, 1.0, 1.0)
    mask_actor.GetProperty().SetAmbient(1.0)
    mask_actor.GetProperty().SetDiffuse(0.0)
    mask_actor.GetProperty().SetSpecular(0.0)
    ren.AddActor(mask_actor)
    ren.SetBackground(0.0, 0.0, 0.0)  # Pure black background
    
    for view_name, cam_pos, focal_pos, view_up in views:
        cam = ren.GetActiveCamera()
        cam.SetPosition(cam_pos)
        cam.SetFocalPoint(focal_pos)
        cam.SetViewUp(view_up)
        ren.ResetCameraClippingRange()
        rw.Render()
        
        w2i = vtk.vtkWindowToImageFilter()
        w2i.SetInput(rw)
        w2i.Update()
        
        writer = vtk.vtkPNGWriter()
        mask_path = os.path.join(mask_dir, f"{view_name}_mask.png")
        writer.SetFileName(mask_path)
        writer.SetInputConnection(w2i.GetOutputPort())
        writer.Write()

# ---------------------------------------------------------------------------
# Main Generation Routine
# ---------------------------------------------------------------------------

def generate_all():
    print(f"=== Generating Ground Truth Mechanical Benchmark ({len(COMPONENTS)} components) ===")
    dataset_index = []
    
    for idx, comp in enumerate(COMPONENTS):
        comp_id = comp["id"]
        cat = comp["category"]
        print(f"[{idx+1}/{len(COMPONENTS)}] Building {comp_id} ({cat})...")
        
        # 1. Build solid
        solid = comp["builder"]()
        shape = solid.val()
        
        # 2. Validate with OpenCASCADE BRepCheck_Analyzer
        analyzer = BRepCheck_Analyzer(shape.wrapped)
        is_valid = analyzer.IsValid()
        
        # Calculate volume
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape.wrapped, props)
        volume_mm3 = props.Mass()
        
        # Bounding box
        bbox = shape.BoundingBox()
        bb_dict = {
            "xmin": bbox.xmin, "xmax": bbox.xmax,
            "ymin": bbox.ymin, "ymax": bbox.ymax,
            "zmin": bbox.zmin, "zmax": bbox.zmax,
            "dx": bbox.xlen, "dy": bbox.ylen, "dz": bbox.zlen
        }
        
        # Export directories
        comp_gt_dir = os.path.join(GROUND_TRUTH_DIR, comp_id)
        comp_render_dir = os.path.join(RENDERED_DIR, comp_id)
        os.makedirs(comp_gt_dir, exist_ok=True)
        os.makedirs(comp_render_dir, exist_ok=True)
        
        step_path = os.path.join(comp_gt_dir, f"{comp_id}.step")
        stl_path = os.path.join(comp_gt_dir, f"{comp_id}.stl")
        
        # Export STEP & STL
        cq.exporters.export(shape, step_path)
        cq.exporters.export(shape, stl_path)
        
        # Render multi-view images & masks
        render_mesh_views(stl_path, comp_render_dir)
        
        meta = {
            "component_id": comp_id,
            "category": cat,
            "name": comp["name"],
            "brep_valid": bool(is_valid),
            "volume_mm3": float(volume_mm3),
            "bounding_box": bb_dict,
            "ground_truth_dimensions": comp["dims"],
            "ground_truth_features": comp["features"],
            "step_file": step_path,
            "stl_file": stl_path,
            "rendered_views": ["top", "isometric", "side", "oblique"],
            "timestamp": time.time()
        }
        
        meta_path = os.path.join(comp_gt_dir, "metadata.json")
        with open(meta_path, "w") as f:
            json.dump(meta, f, indent=2)
            
        dataset_index.append(meta)
        print(f"    ✓ Valid BRep: {is_valid} | Vol: {volume_mm3:.1f} mm³ | Views rendered")
        
    # Write dataset catalog
    catalog_path = os.path.join("benchmarks", "dataset_catalog.json")
    with open(catalog_path, "w") as f:
        json.dump(dataset_index, f, indent=2)
        
    print(f"\n[DONE] Generated {len(dataset_index)} components. Catalog saved to {catalog_path}")

if __name__ == "__main__":
    generate_all()
