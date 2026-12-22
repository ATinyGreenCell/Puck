// p4nano_case.scad - a case for the Waveshare ESP32-P4-NANO: the board that will be Puck's first hardware "stick"
// (2026-12-21, drawn before a board was in hand).
//
// WHAT AND WHY: a two-piece box, base and lid, that the board screws into and that leaves every port it is used
// through reachable from outside: the RJ45 and the upright USB-A host port on the front edge (the machine's USB goes
// in here, the network out there), the USB-C (power, flashing) and the microSD slot on the back edge, and BOOT,
// RESET and the user LED through the lid. The Wi-Fi module's PCB antenna is at the front edge between the USB-A and
// the corner: nothing but a plastic wall goes near it (no screw, no post). The board screws to four standoffs with
// M2 self-tapping screws through its own four corner holes: that locates it and holds it, whatever those holes'
// size turns out to be, so the lid only has to close the box (how it fastens is decided with the board in hand).
//
// NUMBERS: [DOC] are read off Waveshare's dimension drawing (docs.waveshare.com, ESP32-P4-NANO-details-size): the
// 50 x 50 outline, R2 corners, the holes 2.45 in from each edge, USB-C 20.52 from each side, BOOT and RESET 5.80
// apart, the microSD 6.51 in from its side, the antenna's 13.80 keep-out. [EST] port positions were scaled off the
// same drawing (about 6.8 px a millimetre: +-0.4 mm) and the heights are these parts' usual ones: CALIPER THEM
// with the board in hand, and the first base printed is the fit test for all of it.
//
// FRAME: the board as Waveshare draws it, top up: x along the front edge (RJ45 at the left), y from the front edge
// (y = 0, RJ45/USB-A/antenna) to the back edge (y = 50, USB-C/microSD), z = 0 the case's floor on the bed.
// PRINT: the base on its floor ("print"), the lid on its top ("lid_print": turned over about x, so the button holes
// go through the plate on the bed); every port opening is a notch open at the wall's top edge as it prints, so
// nothing bridges, and the base's floor edge is chamfered against elephant's foot.

part = "base";   // [base, lid, print, lid_print, assembly, board, chk_fit, chk_fit_control, chk_lid, chk_lid_control,
                 //  chk_lid_side_control, chk_lid_ports, chk_lid_ports_control, section]
$fn  = 48;

// ---- what it mates with: the board --------------------------------------------------------------------------------
pcb        = 50.00;   // [DOC] square outline
pcb_r      = 2.00;    // [DOC] corner radius
pcb_t      = 1.60;    // [EST] board thickness: the usual; caliper it
hole_in    = 2.45;    // [DOC] each hole's centre, in from both edges
under      = 3.20;    // [EST] the tallest part under the board (inductor; microSD slot ~1.9): caliper it

// ports, x from the left edge: [x0, x1] along the edge, then height above the board's top (or below its bottom)
rj45_x     = [5.70, 22.20];   // [EST] scaled
rj45_h     = 13.50;           // [EST] the usual RJ45 with magnetics
rj45_out   = 1.50;            // [EST] how far it stands past the front edge
usba_x     = [23.70, 30.30];  // [EST] scaled: standing upright, so narrow along the edge and tall
usba_h     = 14.80;           // [EST]
usba_out   = 2.30;            // [EST]
ant_x      = [31.00, 44.80];  // [DOC] the antenna keep-out, 13.80 wide
usbc_x     = [20.52, 29.48];  // [DOC]
usbc_h     = 3.30;            // [EST] above the board's top, receptacle
usbc_out   = 1.50;            // [EST]
sd_x       = [6.51, 18.20];   // [DOC]/[EST] its outer side from the drawing, its width scaled
sd_h       = 1.90;            // [EST] below the board, the slot
btn_x      = [37.60, 43.40];  // [DOC] 5.80 apart; [EST] where
btn_y      = 48.30;           // [EST]
led_xy     = [33.00, 48.20];  // [EST] the user LED
mic_xy     = [47.80, 10.00];  // [EST] the MEMS mic, top port

// ---- the case -----------------------------------------------------------------------------------------------------
wall       = 2.40;    // [EST] 5 lines of 0.45: the lap joint splits it into two halves of 2+ lines
floor_t    = 1.60;    // [EST] 8 layers of 0.20
lid_t      = 1.60;    // [EST]
gap        = 0.50;    // [EST] board edge to inner wall, each side: printed walls lean in a little
standoff_d = 4.40;    // [EST] fits inside the corner's 2.45 to the board edge plus the gap
pilot_d    = 1.70;    // [EST] for an M2 self-tapping screw in PETG
pilot_deep = 4.50;    // [EST] an M2 x 5-6 screw through the 1.6 board; leaves 0.9 of floor under it
port_gap   = 0.60;    // [EST] around each port body, each side, in the walls
plug_room  = [12.6, 7.0];   // [EST] a USB-C plug's overmould, width x height, centred on the receptacle
split      = 3.00;    // [EST] the base's walls stand this far above the board's top; the lid comes down to it
lip        = 1.60;    // [EST] the lap joint's height: the base keeps its wall's inner part this far up, the lid's
                      //       skirt laps over the outer part. It lines the two up and keeps everything of the lid
                      //       outside the board's footprint (an inner lip would land on the 2x13 headers)
lap_in     = 1.05;    // [EST] the base's part of the wall at the lap, next to the cavity: 2+ lines
lip_gap    = 0.20;    // [EST] the lap's clearance, each side
vent       = [3, 18.0, 2.0];   // [EST] floor slots: how many, length, width
bed_cham   = 0.40;    // [EST]

// ---- derived ------------------------------------------------------------------------------------------------------
inner      = pcb + 2 * gap;                       // [DER] the cavity, square
outer      = inner + 2 * wall;                    // [DER]
ox         = -gap - wall;                         // [DER] the case's outer corner, in board coordinates
pcb_z      = floor_t + under + 0.60;              // [DER] the board's underside: the tallest underside part clears
top_z      = pcb_z + pcb_t;                       // [DER] the board's top
base_h     = top_z + split;                       // [DER] the base's wall top
tall       = max(rj45_h, usba_h);                 // [DER]
lid_top    = top_z + tall + 1.00;                 // [DER] the lid's underside: 1 mm over the tallest part
case_h     = lid_top + lid_t;                     // [DER]
standoff_h = pcb_z - floor_t;                     // [DER]
holes      = [for (x = [hole_in, pcb - hole_in], y = [hole_in, pcb - hole_in]) [x, y]];   // [DER]
mass_g     = (outer * outer * floor_t + 4 * outer * wall * base_h) / 1000 * 1.27;   // [DER] the base, roughly
// The RJ45's and the USB-A's openings, one opening when the wall between them would be thinner than three lines
// (it was 0.3 mm: a sliver that prints as a string or not at all).
front_ports = (usba_x[0] - port_gap) - (rj45_x[1] + port_gap) < 1.35
    ? [[rj45_x[0] - port_gap, usba_x[1] + port_gap]]
    : [[rj45_x[0] - port_gap, rj45_x[1] + port_gap], [usba_x[0] - port_gap, usba_x[1] + port_gap]];   // [DER]

// ---- refuse what cannot work, and say what to change ---------------------------------------------------------------
assert(wall >= 0.9, str("wall ", wall, " is under two 0.45 lines: it prints with gaps or not at all"));
assert(gap >= 0, str("gap ", gap, ": the board would be pressed by its own walls"));
assert(standoff_d / 2 < hole_in + gap, str("standoff_d ", standoff_d, " would stand into the wall: at most ",
       2 * (hole_in + gap), " in a ", gap, " gap"));
assert(pilot_d < standoff_d - 1.6, str("pilot_d ", pilot_d, " leaves the standoff under 0.8 of wall"));
assert(pilot_deep <= standoff_h + floor_t - 0.6, str("pilot_deep ", pilot_deep, " would go through the floor"));
assert(rj45_x[1] < usba_x[0], "the RJ45 and the USB-A overlap: check rj45_x and usba_x");
assert(usba_x[1] + port_gap <= ant_x[0] + 0.01, "the USB-A's opening would cut into the antenna's keep-out: check usba_x");
assert(split > lip + 0.4, str("split ", split, " leaves the lid's lip nothing to stand in"));
assert(lap_in >= 0.9 && wall - lap_in - lip_gap >= 0.9, str("the lap splits the ", wall, " wall into ", lap_in,
       " and ", wall - lap_in - lip_gap, ": both must be 2 lines (0.9) or more"));

echo(str("NAME p4nano_case"));
echo(str("PART base: ", outer, " x ", outer, " x ", base_h, " mm, the board's underside at ", pcb_z, ", its top at ",
         top_z, ", ~", round(mass_g), " g in PETG"));
echo(str("PART lid: ", outer, " x ", outer, " x ", case_h - base_h, " mm; the closed case ", outer, " x ", outer, " x ",
         case_h));

// ---- geometry -----------------------------------------------------------------------------------------------------
module rounded_square(size, r) {
    offset(r) offset(-r) square(size);
}

// The board as the case sees it: the PCB and every part that stands past its edges or above/below it.
module board() {
    translate([0, 0, pcb_z]) linear_extrude(pcb_t) rounded_square([pcb, pcb], pcb_r);
    translate([rj45_x[0], -rj45_out, top_z]) cube([rj45_x[1] - rj45_x[0], 21.5, rj45_h]);
    translate([usba_x[0], -usba_out, top_z]) cube([usba_x[1] - usba_x[0], 19.0, usba_h]);
    translate([usbc_x[0], pcb - 7.3 + usbc_out, top_z]) cube([usbc_x[1] - usbc_x[0], 7.3, usbc_h]);
    translate([sd_x[0], pcb - 10.0, pcb_z - sd_h]) cube([sd_x[1] - sd_x[0], 10.0, sd_h]);
}

// An opening through the wall at x0..x1, from z0 up to (and through) the top of the wall it is in.
module notch(x0, x1, z0, front = true, z1 = 100) {
    y = front ? -gap - wall - 1 : pcb + gap - 1;
    translate([x0, y, z0]) cube([x1 - x0, wall + 2, z1 - z0]);
}

module base() {
    difference() {
        union() {
            // floor and walls, the bed edge chamfered
            difference() {
                translate([ox, ox, 0]) hull() {
                    translate([bed_cham, bed_cham, 0]) linear_extrude(bed_cham)
                        rounded_square([outer - 2 * bed_cham, outer - 2 * bed_cham], pcb_r + gap + wall - bed_cham);
                    translate([0, 0, bed_cham]) linear_extrude(base_h - bed_cham)
                        rounded_square([outer, outer], pcb_r + gap + wall);
                }
                translate([-gap, -gap, floor_t]) linear_extrude(base_h) rounded_square([inner, inner], pcb_r + gap);
            }
            for (p = holes) translate([p[0], p[1], 0]) cylinder(d = standoff_d, h = pcb_z);
        }
        for (p = holes) translate([p[0], p[1], pcb_z - pilot_deep]) cylinder(d = pilot_d, h = pilot_deep + 0.01);
        // the lap: the outer part of the wall's top `lip`, where the lid's skirt goes
        translate([0, 0, base_h - lip]) difference() {
            translate([ox - 1, ox - 1, 0]) cube([outer + 2, outer + 2, lip + 1]);
            translate([-gap - lap_in, -gap - lap_in, -1])
                linear_extrude(lip + 3) rounded_square([inner + 2 * lap_in, inner + 2 * lap_in], pcb_r + gap + lap_in);
        }
        // front: RJ45 and USB-A, from the board's top up; back: USB-C plug room, microSD under the board
        for (f = front_ports) notch(f[0], f[1], top_z - 0.4);
        uc = (usbc_x[0] + usbc_x[1]) / 2;
        notch(uc - plug_room[0] / 2, uc + plug_room[0] / 2, top_z + usbc_h / 2 - plug_room[1] / 2, false);
        notch(sd_x[0] - port_gap, sd_x[1] + port_gap, pcb_z - sd_h - 0.8, false);
        // floor vents, under the middle of the board, clear of the standoffs
        for (i = [0 : vent[0] - 1])
            translate([pcb / 2 - vent[1] / 2, pcb / 2 + (i - (vent[0] - 1) / 2) * vent[2] * 3, -1])
                cube([vent[1], vent[2], floor_t + 2]);
    }
}

module lid() {
    uc = (usbc_x[0] + usbc_x[1]) / 2;
    skirt_in = lap_in + lip_gap;   // the skirt's inner face, out from the cavity's
    difference() {
        translate([ox, ox, base_h - lip]) linear_extrude(case_h - base_h + lip)
            rounded_square([outer, outer], pcb_r + gap + wall);
        // the skirt's hollow, over the base's part of the wall, then the cavity up to the lid's underside
        translate([-gap - skirt_in, -gap - skirt_in, base_h - lip - 0.01]) linear_extrude(lip + 0.02)
            rounded_square([inner + 2 * skirt_in, inner + 2 * skirt_in], pcb_r + gap + skirt_in);
        translate([-gap, -gap, base_h - 0.01]) linear_extrude(lid_top - base_h + 0.01)
            rounded_square([inner, inner], pcb_r + gap);
        for (f = front_ports) notch(f[0], f[1], base_h - lip - 1, true, top_z + tall + 0.5);
        notch(uc - plug_room[0] / 2, uc + plug_room[0] / 2, base_h - lip - 1, false, top_z + usbc_h / 2 + plug_room[1] / 2);
        for (x = btn_x) translate([x, btn_y, lid_top - 1]) cylinder(d = 2.6, h = lid_t + 2);
        translate([led_xy[0], led_xy[1], lid_top - 1]) cylinder(d = 2.0, h = lid_t + 2);
        translate([mic_xy[0], mic_xy[1], lid_top - 1]) cylinder(d = 1.6, h = lid_t + 2);
    }
}

// ---- checks -------------------------------------------------------------------------------------------------------
// The board, with every port, must not touch the base: empty. Its control moves the board 1 mm toward the front
// wall, past the 0.5 gap, so the PCB's edge meets the wall: solid. (A check that can't fail proves nothing.)
module chk_fit()         { intersection() { base(); board(); } }
module chk_fit_control() { intersection() { base(); translate([0, -(gap + 0.5), 0]) board(); } }
// The lid on the base: touching (its skirt on the base's lap step, its wall on the base's inner wall), never into it.
// Controls: 0.4 lower, and 0.4 sideways (past the lap's 0.2 clearance), it must cut into the base.
module chk_lid()              { intersection() { base(); lid(); } }
module chk_lid_control()      { intersection() { base(); translate([0, 0, -0.4]) lid(); } }
module chk_lid_side_control() { intersection() { base(); translate([lip_gap + 0.2, 0, 0]) lid(); } }
// The lid over the board: the tallest port (the USB-A, 1 mm under the lid) must not touch it; raised 1.5 mm, it does.
module chk_lid_ports()         { intersection() { lid(); board(); } }
module chk_lid_ports_control() { intersection() { lid(); translate([0, 0, 1.5]) board(); } }
// The lid as it prints: on its top face, z = 0.
module lid_print() { translate([0, 0, case_h]) rotate([180, 0, 0]) lid(); }

// ---- parts --------------------------------------------------------------------------------------------------------
if (part == "base") base();
else if (part == "lid") lid();
else if (part == "print") base();                                     // the base, on its floor
else if (part == "lid_print") lid_print();                            // the lid, on its top
else if (part == "board") board();
else if (part == "assembly") { color("teal") base(); color("dimgray") board(); color("teal", 0.35) lid(); }
else if (part == "chk_fit") chk_fit();
else if (part == "chk_fit_control") chk_fit_control();
else if (part == "chk_lid") chk_lid();
else if (part == "chk_lid_control") chk_lid_control();
else if (part == "chk_lid_side_control") chk_lid_side_control();
else if (part == "chk_lid_ports") chk_lid_ports();
else if (part == "chk_lid_ports_control") chk_lid_ports_control();
else if (part == "section") intersection() { union() { base(); board(); } translate([-10, -10, -1]) cube([70, 25.5, 60]); }
else assert(false, str("no part called ", part));
