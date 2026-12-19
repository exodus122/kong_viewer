# Kong collision sphere viewer

A 3D viewer for the five Kongs' collision spheres, posed by their real animations.
Its data, `kong_data.js`, is decoded from the US ROM and kept in the repo, so the viewer works
straight after a clone:

```
python -m http.server 8764                       # then open http://localhost:8764
```

Opening `index.html` straight from disk also works, since it loads `kong_data.js` with a
plain script tag. You can also drop a `kong_data.js` file onto the page.

To regenerate `kong_data.js` after changing the extractor (or to check it against your own ROM):

```
python scripts/extract.py                        # ROM: the decomp's baserom.us.z64, or --rom <path>
```

## What it shows

- **Bone spheres**: `LedgeInfo8C` nodes. These are the spheres the wall engine tests
  (`func_global_asm_806734E4` in `src/global_asm/code_77B90.s`). Each one is attached to a bone
  matrix and moves with the animation.
- **Body spheres**: the same list, but with matrix −1. They sit on the actor's root matrix
  (`ledgeInfo->unk70`), so animation doesn't move them.
- **Broad-phase sphere**: `LedgeInfo.unkC`, centred on the actor. The narrow phase only runs
  when this sphere touches a wall (`func_global_asm_806730A4`).
- **Trails**: each sphere's path over the whole animation. The "Travel" column gives the path
  length in model units.

Everything is in model units. Multiply by the actor's scale to get world units.

## Active spheres

Each frame the player's sphere list is reset by `func_global_asm_80675EE0`: it finds the first entry in
`D_global_asm_80748FE8` (12 bytes each: animation file, first/last frame, damage, set, flags) that
matches the current animation file and frame. Then `func_global_asm_8067605C` turns every sphere off
and turns on that set from `D_global_asm_80748E50` (29 lists of 1-based sphere numbers). If no entry
matches, the previous set stays active. For almost every animation that set is just sphere #1 (a
body sphere). Swimming, bouncing, ledge pull-ups, attacks and minecarts use other sets. A few use
set 0, which has no spheres. `D_global_asm_80748F58` gives some attack spheres an interaction mask.
The extractor reads these tables from the compressed global_asm .data (ROM 0xC29D4, vram base 0x80744460).
In the viewer, "Spheres: active this frame" shows only the current set, and the HUD names it.

## Formats (reverse engineered from the decomp)

| Data | Where | Notes |
|---|---|---|
| Pointer tables | `getPointerTableFile`, `func_global_asm_8066B4D4` | ROM base `0x101C50`; bit 31 marks a redirect; gzip per `D_global_asm_80748E18` |
| Actor model header | `ActorModelHeader`, `func_global_asm_80612E90` | pointers relocate as `p - header[0] + 0x28` |
| Bones (16 B each) | header `+0x08` | `u8 parent, u8 matrix, u8 anim channel, pad, f32 x,y,z` |
| Collision table | header `+0x0C`, `func_global_asm_8066E2C0` | `f32 broad, f32 ?, n × {f32 x,y,z,r; s32 matrix*64 or −1}`, then point and triangle lists |
| Sphere transform | `func_global_asm_80671880` | `(x,y,z,1) · bone matrix`, radius × scale |
| Mesh | F3DEX2 display lists | segment 3 = model data, segment 4 = bone matrices; `G_DL` branches to segments 7/8 switch hand geometry (`func_global_asm_8061324C`) |
| Textures | pointer table 25, RGBA16 | each triangle's texture comes from the tile `G_TEXTURE` selects, the TMEM address it reads and the image last loaded there (as 3d_model_viewer's DK64 actor renderer); `G_SETTIMG` is a table-25 id (segment 0) or a segment from the model's animated-texture list (header +0x10: eyes, mouths; first frame); textures loaded by a `G_LOADBLOCK` with dxt 0 are stored with odd rows' 32-bit words swapped |
| Animation file (table 11) | `func_global_asm_80619C2C` | header: `f32 speed, s16 flags, s16 data offset (+6), s16 root xyz, u8 root bits xyz, u8 channels+1, u8 frames, u8 bytes per frame`, then one u16 descriptor per component (`base & 0xFFF0`, bit count in the low nibble, `0x10` = a scale value follows); per-frame records are MSB-first bitstreams |
| Bone matrices | `func_global_asm_806195D0` (`code_1E2D0.s`) | euler (u16 = full turn) → quaternion `qz·qy·qx` → row-vector matrix, rows scaled by `scale/0x8000`, translation = bone offset, chained `local · parent`; root offset = raw / 32 |
| Animation scripts (table 13) | handlers at `D_global_asm_80746BEC` | opcodes 0x14/0x15/0x17/0x4F take a file index; 0x18/0x19/0x1A/0x50 take a generic id, remapped per actor through `D_global_asm_807FBB58[id*7 + type−2]` |

Kong models: DK = 4, Diddy = 1, Lanky = 6, Tiny = 9, Chunky = 12 (actor geometry index, 1-based).

## Diddy crouch clips

Diddy's crouch animations (0xCC/0xCD/0xCF) switch his wall sphere set from sphere #1 (r 9.0) to sphere #2
(r 6.5). Both are centred h = 9.375 above his feet. This is what makes the clip work:

1. **Only a hit that counts does anything.** The collision pass (`func_global_asm_8066F274`, run after the
   move in `80678E6C`) tests every wall sphere. Each wall hit that counts narrows an allowed-heading window to
   the half facing away from the wall (`80674330`, normal ± 0x400, stored in actor `unkF4`/`unkF6`, flag
   `unkFC`). The next update's movement (`80665160`) turns the heading to the window's edge and caps the speed
   (`80672134`: 0 when heading straight in). If the nearest counted wall has the feet closer than
   `806717FC` (50/8 = 6.25; 20/8 for small Tiny) to its plane, `806713E4` (from the map pass `80670FA4` via
   `80671260`, and from the prop pass `8066F4AC`) also stores a position back out in front of it
   (`ledge_info +0x1C/+0x20`, flag `+0x24`). The next update starts there (`80672B1C`): in the logs Diddy
   snaps about 5–7 back. But a hit that doesn't count does neither, so if the sphere ends up overlapping a wall
   in an update where the hit doesn't count, nothing stops him, and he keeps going.
2. **A hit only counts with the feet in front of the wall.** `80673D48` checks which side of the plane the
   feet are on (the broad-phase centre, `ledge_info +0..+8`). Map walls (`walls.bin`) count on the front side
   (byte +0x14). Prop and actor walls get a mode from the normal's elevation (`8066D2F4`): under 10° they
   always count, 10–45° (mode 2) only with the feet at least 0x15/8 = 2.625 from the plane (`80673B78`, an
   absolute distance from `8067457C`), and 45° or more never.
3. **On a wall leaning back by e, the sphere first touches with the feet `r − h·sin e` from the plane.**
   So a hit only counts over a feet travel of `(r − h·sin e − gate) / cos e`. Shrinking r by 2.5 takes
   2.5 / cos e off that, at the same height. A crouch slide (3.47 per update, slowing by 0.125) jumps the
   rest in one step. A standing walk (3.47) can't:

   | wall lean e | prop mode 2: crouch / stand | map wall: crouch / stand |
   |---|---|---|
   | 10° | 2.28 / 4.82 | 4.95 / 7.49 |
   | 20° | 0.71 / 3.37 | 3.50 / 6.17 |
   | 25° | 0 / 2.66 | 2.80 / 5.56 |
   | 30° | 0 / 1.95 | 2.09 / 4.98 |
   | 45° | (mode 0, never blocks) | 0 / 3.35 |

   (flat ground; on a slope the model tilts, so the sphere sits `h` along the floor normal and approaching
   uphill shortens the band, see `sphere_at`). From about 24.4° a mode 2 prop wall can't stop crouching
   Diddy at all, and from 43.9° neither can a map wall.

The Fungi jugs stump (mode 2 sides at 9.7–12.2°) needs a 2.0–2.25 step, against the logged slide steps of
2.0–3.2. `scripts/crouch_gaps.py` finds these crossings on every map, both mode 2 prop walls and map walls
leaning back 15° or more. It simulates the slide update by update and writes `results/crouch_gaps/` and
3d_model_viewer's `crouch_gaps.json` (its "Crouch clips (Diddy)" group: purple arrows). A crossing has to
pass the sphere centre through the wall triangle, not just its plane. It can't start from (or slide along,
in front of the wall) a floor with another standable floor less than 30 above it: DK Isles map wall 211
"got in" from prop `0x286`'s floor buried 13–21 under the real ground. Logged slide speeds (lag 2): run
3.33 per update, crouch slide 3.21, 3.09, 2.97… (−0.12 per update). Not modelled: spheres
that go a few updates without being recomputed (`ledge_info +0x7C` behind `+0x80`), which can leave them
behind the feet.

## Animation names

Labels come from the game code, not from file numbers. The player code sets
`Actor.control_state` and then calls `playAnimation(actor, type)`. The anim-type table says which
script each Kong runs for that type, and the script plays the animation file(s).
`action_types.py` scans the decomp's C and assembly for those (state, type) pairs and writes
`action_types.json`. The state names (`control_states.txt`) come from
[ScriptHawk](https://github.com/Isotarge/ScriptHawk) (`games/dk64.lua`). When a type's script
plays several files, each one is labelled "part n/m".

ScriptHawk's own per-animation list (`names_raw.txt`) only matches DK's file indices below 0x3E.
Above that it drifts: its "Rolling" is really DK's gun idle. So that list is only a fallback for
those low indices, carried to the other Kongs through the generic-id table. Anything
neither source covers shows its file index.

## Files

- `index.html`: the viewer (three.js 0.160 from jsDelivr); `kong_data.js`: its data (committed; regenerate with `scripts/extract.py`)
- `scripts/`
  - `extract.py`: the extractor; `ptr.py`: pointer-table access
  - `opcodes.py` → `opcodes.json`: argument length of each animation-script opcode, regenerated from the decomp sources
  - `action_types.py` → `action_types.json`: anim type → control states, scanned from the decomp
  - `control_states.txt`, `names_raw.txt`: names from ScriptHawk
  - `gamepose.py`, `reach.py`, `stretch.py`: game-accurate posing (sampled frames, Lanky's logged arm stretch)
  - `skip_search.py`, `skip_search2.py`, `lobby_geom.py`, `lobby_walls.py`, `eval_setup.py`: B. Locker skip search
    (`python scripts/skip_search2.py <map> [kong|all] [sink] [lag boost]`, `TOP=n` lists the best updates)
  - `check_portal.py`, `compare_log.py`, `compare_log2.py`: checks against BizHawk logs
- `bizhawk/`: Lua scripts for BizHawk
  - `sphere_logger.lua`: logs position, animation and every collision sphere each frame to `results/logs/`
  - `dk64_watch.lua`: pointer watches (position, angle, speeds, animation, broad phase)
  - `last_sphere_test.lua`: the experiment that showed only the last tested sphere can touch the portal
- `results/logs/`: the BizHawk logs (`kong_spheres_<date>.csv`; Lanky's arm stretch is read from these)
- `results/skip/`: search output per lobby (`skip_<map>.png` top-down pictures, older `<map>.txt` results)
