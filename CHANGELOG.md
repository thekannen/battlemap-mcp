# Changelog

What changed in each release, written for the people using it. Versions cover
the companion, the Dungeondraft mod and the map-making skills together; the
wire protocol between them is versioned separately and is currently 25.

## 1.5.1 — 2026-12-07

**Check a big batch before placing it.** Thanks to Dan Bularzik,
`place_objects` takes `defaults`, fields every entry shares (one palette's
colour, a layer) given once instead of on every line, and a batch file can
carry its own. With `dry_run` it places nothing and lists every entry that
would fail, and how many lie off the map, where a real call stops at the
first. A dry run needs this release's Dungeondraft mod; an older one says so
and places nothing.

**Edit text you already placed.** Your assistant can change a label's
wording, size, colour or font, in one step that undo reverses. A font chosen
when the text was added now sticks; before, it fell back to the default.

**Reshape a wall without losing its doors.** Drag a corner or stretch a room
by giving a wall new points: each door and window stays on its own stretch
of wall, at the same place along it, and keeps working in a VTT export.

**Rename, copy and reorder levels.** Levels can be renamed, cloned with
everything on them, and put in a new order, and Dungeondraft's level menu
follows.

**VTT exports use Dungeondraft's own outlines.** A `.dd2vtt` export now
traces objects the way Dungeondraft's own export does, rather than as boxes,
and can ask Dungeondraft to write the whole file itself.

**Tools explain themselves better.** Every tool now tells your AI app
whether it only reads, changes the map, can remove or replace work, or
reaches the internet (only the update tool does), so apps can ask before
the risky ones. Every setting a tool takes now carries its own short
description, with its units, range and default, and the tools that were
least clear (terrain slots, levels, doors, selection, copying) say what
they change, whether undo reverses them, and when to use another tool
instead.

**Asking to update checks now.** When you ask your assistant to update, or
run `battlemap-mcp update`, it now asks GitHub straight away. Before, it
could answer from the day's earlier check and say you had the latest
version for up to a day after a release.

## 1.5.0 — 2026-12-01

**Know where it came from.** `--version`, Check connection (`doctor`), the
bridge's panel in Dungeondraft's Settings and the mod's description now name
the official project on GitHub, github.com/thekannen/battlemap-mcp, so you
can check that your copy points to the real releases.

**The new Knownframe mark.** The Windows program and the bridge's entry in
Dungeondraft's Settings now carry the refreshed Knownframe logo: square
ends, the new charcoal and orange. The Windows program is a new build of
its small launcher to carry it, checked with antivirus scanners before
release like the last one.

**Update in one step.** Ask your assistant to update, or run `battlemap-mcp
update`. It shows you a preview first (the companion refuses to download a
version it has not previewed), and your answer and your AI app's approval of
the step decide; then it downloads the new version, checks it against the
release's signed list of files, and sets it up beside the one you have.
Nothing running is replaced: the new version starts with your next chat, and
its Dungeondraft mod loads the next time you restart Dungeondraft. If the new
version does not finish starting three times, the one you had comes back by
itself. Anything that does not match its signature is refused and nothing
changes. This is for the downloaded companion; Python installs, the `.deb`,
the Claude Code plugin and the Claude Desktop extension update as before, and
you are told how. It works from 1.5.0 on, so get 1.5.0 itself the way you
updated before. The Battlemap MCP Bridge panel in Dungeondraft's Settings now shows when
an update is available; the mod itself never downloads anything.

**Map-making procedures improve between releases.** Once a day the companion
can fetch an improved set of map-making procedures, signed the same way, and
uses it only when it has every tool those procedures rely on. Your assistant
is told which copy it is using. Turning off **Check for updates** in the
panel stops the update check, updates through your assistant and these
downloads together; `battlemap-mcp update`, typed by you in a terminal,
still checks once. `BATTLEMAP_MCP_UPDATE_CHECK=0` stops all of it, the
typed command included. The privacy page says exactly what is fetched.

**Search for a theme.** With Moulk's Theme Search mod (1.0) loaded, your
assistant can ask for "kitchen" or "tavern" and get the objects whose names
belong to that theme, without guessing the words itself.

**Better Terrain Tool layers stay put.** With Moulk's Better Terrain Tool
(1.1) loaded, trimming the map's left or top edge now moves its painted layers
with everything else, and a save made right after a change keeps the
latest layers.

**A warning before a pack's first load.** The first time Dungeondraft loads
an asset pack, it makes small preview pictures for every image, and that step
can crash it (seen on Windows, macOS and Linux). Until those pictures exist,
your assistant tells you which packs are missing them. When it copies a map to
add packs, the map is saved first, so nothing is lost: if Dungeondraft closes,
start it again and reopen the map. Pictures already made are kept, so another
try gets further.

**Numbers Dungeondraft cannot keep are refused.** A size, position, angle or
id too large or too small for Dungeondraft to store used to be saved wrongly,
sometimes as a value that stopped the map from opening again. Your assistant
is now told the largest value allowed instead.

**Install it with uv or pip.** The server is now on PyPI as
battlemap-mcp: `uvx battlemap-mcp` runs it, and `uv tool install
battlemap-mcp`, `pipx` or `pip` install it. They need uv or Python 3.11 or
newer, and upgrade it with their own upgrade commands. This installs the
server; the Dungeondraft mod comes inside the package, and `install` (or your
assistant) still copies it into your mods folder. When a newer release is out,
the notice tells you which command to run. The download for people without
Python works as before.

**A .deb for Debian and Ubuntu.** Each release now has a package for 64-bit
Intel/AMD Linux: `sudo apt install ./battlemap-mcp_1.5.0_amd64.deb`. It
installs the program with its licence notices, and `sudo apt remove` takes
them out again. It changes nothing in your home folder, so you still run
`battlemap-mcp install` for the mod and `battlemap-mcp setup` for your
AI app, and check with `battlemap-mcp doctor --live --brief`. It doesn't
update itself: the update notice links the next `.deb`. It has not been tried
with the editor on a native Linux desktop yet.

**Your work is safer.**
- Your assistant can no longer open another map over unsaved changes it made.
  It is refused until you save, or agree to lose them (`discard_unsaved`), and
  it can check how many edits are unsaved. Changes you make by hand aren't
  counted, so save before you ask. Only `.dungeondraft_map` files are opened.
  If Dungeondraft declines to start a save under a new name, the map keeps its
  old file name.
- Undo and redo are more honest. A door in a wall, undone and redone, is now
  really in the saved map again. A step whose items you already deleted in
  Dungeondraft is reported as skipped. Edits that can't be undone say so.
  Terrain can't be undone after a resize, and deleting a level or generating
  a dungeon clears the history. `rollback_checkpoint` brings back the map as
  the checkpoint saw it. Selecting things or switching tools and layers no
  longer throws away what you can redo.
- When two assistants change the same item at the same moment (undo, redo,
  delete, move, edit, copy, select, merge walls, or set its shadow or door),
  the second is now asked to try again. Before, an item
  could end up missing from the map, or on it with no way to address it.
- The bridge's settings and your chosen save folder now survive a crash or
  force-quit while they are being written.
- If you open another map in Dungeondraft while your assistant is partway
  through a job that takes several steps (building a room, arranging
  furniture, cropping, exporting or importing a VTT file, or preparing a copy
  with asset packs), it now stops instead of editing or copying the wrong map.
  A save it is waiting on no longer hangs for a minute, and opening a map is
  one request quicker.
- On macOS and Linux (checked under WSL2), text with emoji in it, such as a 😀
  label, no longer makes your assistant's request fail as if the connection
  were not trusted. **On Windows it still does:** a request with an emoji is
  refused and nothing runs, even though the message says the command may have
  run. Dungeondraft on Windows doesn't keep emoji in labels either: one in a
  map file loaded as a space. Leave emoji out on Windows.
- A text label holding unusual invisible characters no longer makes the reply
  that reads it fail, or stops your assistant from reading the map file or
  preparing a copy with asset packs.
- A light or object holding an impossible number, such as an endlessly bright
  light or a scale too large to store, no longer makes every read of it fail.
  That value now reads as empty (`null`), and everything else in the reply
  comes back as normal.
- A forced `repair_terrain` on a map with four terrain slots no longer crashes
  Dungeondraft (seen on Windows). It now tells your assistant that it blanked
  the terrain and that it needs repainting. It doesn't bring old paint back.
- Moving a wall now lasts after reopening the map (it moves by its centre,
  doors included). Changes that would not have been saved, such as moving a
  door out of its wall or rotating a wall on its own, are now refused.
  Duplicating works on objects only; duplicating a wall used to drop a stray
  object in the map's corner. A coloured object asked to go underneath now
  does, and moving the view along only one axis now works.
- A mistyped wall, light or cave texture, an unknown prefab set, or a prefab
  needing an asset pack your map lacks is now refused, instead of quietly
  using something else or placing art that would vanish on reopening. A
  prefab's packs are checked before anything is placed, because placing a
  piece from a pack the map hasn't loaded could crash Dungeondraft.
  Coordinates, sizes, layers and text sizes that make no sense are refused
  too, as is a floor pattern that would draw nothing.
- Material brush sizes above 6 are now refused. Dungeondraft can't paint
  them: nothing appeared, though the edit was reported as done. Paint a wider
  patch with more points instead.
- Copying a map to add asset packs now changes only its pack list, so line
  endings and special characters stay as they were. It also works on drives
  without hard links. If you ask for the copy to replace the open map, the
  refusal now says plainly what this tool does: it saves the open map to its
  own file first, then writes the copy under a new name.
- If cropping a map or importing a VTT file stops partway, you are told what
  was done and what is left. An import too big to undo in one go (more than
  1,000 undo steps) is refused, with advice to import it in parts. After a
  timeout, your assistant is told to check before trying again.
- Slow edits get more than the usual 5 seconds. Filling a region gets 30, and
  painting terrain, scattering and rolling back a checkpoint get 10. Resizing
  or cropping a map and generating a dungeon get longer the bigger the map: at
  least 90 and 70 seconds, about 3 and 2 minutes at 128×128 tiles, and about
  7 and 5 minutes at 200×200 (a size the Unofficial Patch allows). Saving gets
  longer on a big map too, about half a minute at 128×128 and 80 seconds at
  200×200, because Better Terrain Tool's layers can make a save slow.

**VTT export and pictures.** `export_dd2vtt` writes only `.dd2vtt` or `.uvtt`
files, into a folder that already exists, whole or not at all, and it refuses
rather than leaving walls or lights out. It also works on drives without hard
links. Screenshots no longer push your exports out of the kept pictures. A
screenshot of a chosen area now shows all of it instead of sometimes cutting
off the edges.

**Faster and sturdier.** Long painted paths are several times faster, and very
long or huge path and cave strokes are refused up front. Filling a many-sided
region is much faster too, with a limit of 2,000 points per shape. Crashes and
errors are fixed around deleting levels, generating dungeons, deeply nested
requests and large or damaged pack, map and picture files. The map checks no
longer mistake ground in the extra terrain slots, or rooms against the map
edge, for problems, and furniture arranged along a doubled wall keeps its
doorway clear. Asset pack search still works while Dungeondraft is running an
older bridge. The companion ships a newer image library with security fixes,
and reads pictures inside VTT files only if they are PNG, WebP or JPEG.

**Installing and connecting.** The installer refuses a linked bridge folder
and folders that aren't mods folders, and a damaged record of past installs no
longer stops it. A bad port setting no longer stops the assistant's server
from starting; you now get a message naming the setting. Check connection now
honours `DD_BRIDGE_PORT` and `DD_BRIDGE_HOST`, as the assistant's server does.
A chat still running an older version of the server is now told not to replace
a newer Dungeondraft mod.

## 1.4.3 — 2026-11-15

Faithful rebuilds from Universal VTT files, the map-making procedures in the
Claude desktop app, animated doors, and asset packs built from your own
images. The asset-pack builder is @arhidavid's work: thank you, David.

**Rebuilding from a Universal VTT file aims for a faithful copy.** Asked
to rebuild a map from its `.dd2vtt`, your assistant now works to a copy that
holds up side by side with the original at full size, not one that only
looks close when shrunk. It:
- measures from full-size views, using the grid;
- picks each object by looking at it, not by its name;
- sizes it from its drawn size;
- compares colours patch by patch;
- checks the imported walls, doors and ground blending before adding any art;
- keeps comparing until every part matches.

Anything it could not match is listed with the reason, never quietly
swapped for something close. The import also takes a wall colour now, so
light walls such as sandstone no longer come out dark grey.

**Colours matched by number, not by eye.** A new `sample_colors` tool reads
the colour at chosen points of the original's image and of an export of
your map, and gives the difference, so tints can be matched exactly. This
works in the Claude desktop app too, where your assistant cannot read
pixels itself.

**A warning when Claude has this installed twice.** If more than one of the
desktop extension, the Claude Code plugin, a Claude Code connection or the
desktop config file is set up, your assistant now tells you which, with
their versions. Two that load in the same app show every tool twice, and
they can quietly be different versions.

**The Claude desktop app gets the map-making procedures too.** The desktop
extension used to carry only the tools, so in the Claude desktop app your
assistant built without the step-by-step procedures (interiors, outdoor
scenes, lighting, reviews, rebuilding from a Universal VTT file) that the
Claude Code plugin and the Connect files install as skills. The assistant
can now read those same procedures through the new `get_skill` tool, and it
is told to read the one that fits before building. The text is identical
on every route.

**Animated doors your assistant can set.** With CePeU's Animated Doors mod
installed, your assistant can mark objects and free-standing doors as
animated doors, choose how they move (hinge, swing, slide and the rest),
and undo the change. Objects it copies keep their door settings. Doors
mounted on walls cannot animate, by the mod's design, since an opening
door would show the wall under it; your assistant places a free-standing
door in a gap instead. Animated Doors' own Export window still writes the
animated Universal VTT file.

**Build your own asset pack from images.** Your assistant can turn PNGs on
your computer into a real Dungeondraft asset pack, each image with its own
name and tags, written into your asset pack folder. Restart Dungeondraft and
include the pack in a map, and the images are searchable and placeable like
any other library asset. It never overwrites a file, writes only into your
asset folder, and refuses a pack id another pack already uses. This is
@arhidavid's work again.

**The zoom menu tells the truth after your assistant zooms.** When your
assistant zoomed or framed part of the map, Dungeondraft's zoom menu could
name the wrong level: it might say 150% on a much closer view, and choosing
125% then jumped far out. Your assistant now zooms to Dungeondraft's own
levels, chosen from that menu as you would, so the menu names the real
zoom and your next pick starts from it. Framing a single small object also
no longer zooms in past Dungeondraft's 800% limit. On a map that has just
opened, Dungeondraft shows 80% while its menu says 100%; your assistant now
reports the real 80% and says what the menu shows.

**Credit for the Custom Snap Mod.** Your assistant's grid snapping is a port
of Lievven's Custom Snap Mod. Its MIT license notice now ships in NOTICE.md
with the source and with every release package, as that license requires.

## 1.4.2 — 2026-11-08

No more console windows flashing on Windows, your own images on the map,
and support for Moulk's Soft Shadows and Sketch Tool. The first two are
@arhidavid's work, from two pull requests: thank you, David.

**No more console windows flashing on Windows.** Every time a map opened,
Windows briefly showed a console window and could pull focus away from
Dungeondraft. That now happens only once, when Dungeondraft starts; later
map opens in the same session show nothing.

**Put your own images on the map.** Your assistant can place a PNG from
your computer, such as a hand-drawn token, a sign or a handout, as an
object you can move, turn and resize like any other. The image is stored
inside the map file, so it is still there if you move or delete the
original.

**Soft shadows your assistant can set.** With Moulk's Soft Shadows mod
installed, your assistant can add, adjust or remove soft shadows on
objects, walls and paths, and undo the change. Objects it copies keep
their shadows, where before the copies came out without them.

**Sketch notes stay out of exports.** With Moulk's Sketch Tool installed,
the notes you sketch over a map used to appear in images your assistant
exported. They are now hidden for the export and back on screen
afterwards, as with Dungeondraft's own Export window.

**Redo survives looking and saving.** Undoing a step, then taking a
screenshot or saving, used to throw away the step you could have redone.
Moving the view and saving now leave redo alone.

**Long sessions use less memory.** Elements kept for undo were left in
memory each time a different map was opened. They are now freed with the
map they belonged to.

## 1.4.1 — 2026-10-30

Rooms built side by side share one wall, so their doors open in your VTT,
and a few smaller fixes. Most of this release is @bularzik's work, from
five pull requests: thank you, Dan.

**Doors between rooms open in your VTT.** Two rooms built next to each
other used to get two walls on the edge they share. A door mounts on one of
them, so in Foundry or Roll20 the other still blocked the doorway. Now the
second room uses the wall that is already there and draws only its free
sides, so the door opens. A room drawn inside walls that already surround
it gets just its floor. Only a wall of the same kind is shared, so a cave
wall is never borrowed for a stone room.

**Tiled floors drawn as colour masks come out brown, not white.** Simple
Tiles such as damaged wood, diamonds and the ornate tile are drawn as red
masks meant to be tinted. Placed without a colour they rendered white; they
now get the same neutral brown as other plain floors. Floors with colours
of their own are left as they are.

**Line up a traced sketch with the grid.** Your assistant can now put a
reference image exactly where it should sit, so a hand-drawn plan's squares
match the map's. Asking twice puts it in the same place, and the position
is saved with the map.

**Hide the grid in the editor.** Your assistant can show or hide the grid,
for example to take a clean screenshot. It works the View menu's own Grid
checkbox, so the menu always matches what you see. It isn't saved: the grid
is back when you reopen the map.

**A colour suggestion for unpainted objects.** When an object is placed
without a colour and shows as a flat red shape, your assistant is now told
Dungeondraft's own default colour as a fallback, while still choosing one
that suits the object.

**Moving an old bridge copy out of Program Files explains itself.** If a
copy sits in a folder only an administrator can change, the installer now
says so before touching anything, instead of failing part-way with an
error that read like a bug.

**The Battlemap MCP Bridge panel's note is accurate.** It said your assistant could
not change any of the panel's settings, but it can switch Verbose log for
troubleshooting. The note now says which settings are yours alone.

## 1.4.0 — 2026-10-20

Furnish a room in one step, keep scattered art off walls, place lights with
their lamps and crop a map from any side. Many of these ideas come from
@immortalBan's fork, rebuilt here with their blessing: thank you, Ivan.

**Furnish a room in one step: shelves along a wall, chairs around a table,
books on a desk.** Ask for a row of shelves
and your assistant backs them flush against the wall, fronts into the room,
leaving doors and corners clear. Ask for seats and they ring the table, each
facing it, a touch irregular so the table doesn't look stamped out. Ask to
dress a desk and the items land on top of it, inside its edges, without
piling on each other. Everything is fitted to what the art actually covers,
so pack furniture no longer stands a hand's width off its wall. Each
arrangement is a single undo, and your assistant can preview it before
placing anything. Where two rooms share a wall, it says which of the two it
used.

**Asset listings say how big each asset is, and how much of it is drawn.** Your assistant now sees each asset's size
and the part its art actually covers before placing it. Art from asset packs
often fills under half of its image, so this is what lets beds, rugs,
shadows and spacing be fitted to the drawing instead of to empty space,
without placing a test copy first.

**Scattered trees and clutter stay off walls and out of paths.** `scatter_objects` takes `wall_margin` and
`avoid_rects`, measured from the part of each asset that is actually drawn,
so a tree's crown no longer lands over a wall or across a doorway. On a
128-tile map with 3,000 wall segments, a 500-object scatter takes under
half a second.

**Lights go in with their lamps, and can be adjusted afterwards.** A lantern, brazier or candle can be placed with
its light in one step, a whole lighting pass is one undo, and a light's
colour, brightness, range and shadows can be changed after it is placed.
Those changes are saved with the map.

**Asset previews can show true relative sizes.** A preview sheet can draw every asset at one scale, so a stool shows
small beside a table, and the assistant gets each asset's size alongside
the picture.

**Asset searches can stay inside one pack.** Name a pack this map includes, by its id or its name, and the search
looks only there. Naming a pack the map does not include is refused with
the packs you can choose from, rather than coming back empty.

**A search that finds nothing tries words that mean the same thing.** Asking for a rug when the library calls it a
carpet now finds the carpet, and says that is what it searched. Only true
equivalents are tried (rug and carpet, armour and armor, bookshelf and
bookcase): a desk never turns into a table, so a missing piece still shows up
as missing.

**Screenshots can aim themselves.** Your
assistant can name an area of the map, or a point and how many tiles across
to show, and take the screenshot in one step instead of moving the camera
first.

**The map-making skills check for every named piece before building.** If your brief names something the library does
not have, you hear about it up front with options, instead of finding a
lookalike in its place.

**Ask which version you are running.** The connection check now names the
version of the companion and of the Dungeondraft mod it is talking to, and
says plainly when the two differ and which one to update.

**Updating the mod tidies away old copies, if you agree.** When the
installer finds another copy of the bridge in your mods folder, such as an
older install under a different folder name or a fork that uses the same
mod id, it shows where each would go and, once you agree, moves each one to
a backup outside the mods folder, so Dungeondraft loads only one. Nothing is
deleted. From the command line, `install --move-other-copies` does the same.

**Crop a map from any side.** Ask your assistant to make a 20x20 map a
15x15 and it proposes which part to keep, shows you what would be removed,
and on your go-ahead keeps a copy of the file, crops it with Dungeondraft's
own resize and moves everything to fit. Anything left wholly outside is
removed in one step you can undo. Walls and paths that cross the new edge
are kept as they are, and your assistant mentions them. Dungeondraft's own
trim from the top or left loses terrain paint near the far edges and leaves
cave borders behind their floor; a crop by your assistant repairs both,
with or without the Unofficial Patch.

**Material patches inside rooms stay visible.** Your assistant now knows
that materials painted on the lowest layers sit underneath floors, so on a
room's floor it paints them on a layer that shows, in Dungeondraft and in
your exports.

**Light colours read back exactly as Dungeondraft saves them.** A light,
water or text colour could read one step off the map file (`e6b3` where the
map says `e6b2`), and a Universal VTT export carried the difference.

## 1.3.1 — 2026-10-20

Objects that block light now reach your VTT, and the user guide has moved to
knownframe.com.

**Light-blocking objects export to your VTT.** 1.3.0 said a Universal VTT
export outlines every object that blocks light. It didn't: every one was
left out, so in Foundry or Roll20 boulders, crates and pillars blocked
nothing. Each one now arrives as a box outline, as 1.3.0 described. Thanks to
immortalBan, who found it, traced the cause and proposed the fix (#9).

**The user guide lives at knownframe.com.** Installation, troubleshooting and
the tool reference are now at https://knownframe.com/battlemap-mcp/docs/.
The install notes in each download, the Claude desktop extension and the
Claude Code plugin link there.

## 1.3.0 — 2026-10-11

Export and rebuild Universal VTT files, check a map before you open it, and
get doors and windows that behave in your VTT.

**Export for your VTT from the chat.** Ask your assistant for a Universal VTT
(`.dd2vtt`) file and it writes one beside your map, ready for Foundry, Roll20
or Arkenforge: the image, walls, doors and windows, lights and ambient light.
Its walls, doors and lights match Dungeondraft's own export of the same map.
Objects that block light are outlined as boxes, a little coarser than
Dungeondraft's own outlines.

**Rebuild a map from a Universal VTT export.** Hand your assistant a
`.dd2vtt` file and it rebuilds the map's walls, doors and windows, lights and
ambient light on the open map, and lays the export's image underneath as a
trace to follow. The walls come back whole, with each door mounted in its
wall, and a region export is cropped to its region. It shows you the plan
first and changes nothing until you agree, and one request undoes the whole
import. It doesn't pick art: it tells your assistant where each
sight-blocking object stood, and its size, so it can place something that
matches.

**Doors and windows work right in your VTT.** A Universal VTT export can't
say "door" or "window"; VTTs go by whether a portal blocks light. Your
assistant was marking windows as light-blocking and doors as not, so in a VTT
every door acted as a window and every window as a door. It now sets this
from the asset: doors block light (an openable door in the VTT), windows don't.
The structure check names any door or window that would swap roles, and
rebuilding from an export puts windows back as windows.

**Check a map before you open it.** Your assistant can read a
`.dungeondraft_map` without opening it: which asset packs it needs and
whether you have them, what it is built from (terrain, materials, paths,
the most used objects and their sizes), and doors or windows that would swap
roles in a VTT. Handy for maps you download or are sent, and for comparing
two versions of a map.

**Material patches land where you paint them.** Ice, mud and other material
patches all ended up in the map's top-left corner, wherever they were
painted, and undo skipped them. They now go where your assistant paints
them, and each stroke can be undone.

**Light range means what Dungeondraft says.** A light's range used to be
half the number Dungeondraft's Light tool, your saved map and a VTT export
show, so "range 6, like in Dungeondraft" made a light half that size. Your
assistant now sets and reads range in Dungeondraft's own units.

**OpenCode connects in one step.** With OpenCode 2, Connect OpenCode now
registers the companion itself, as Connect Claude Code does, instead of
printing an entry to paste. It still leaves an existing entry that runs
another program alone. OpenCode 1 gets the entry to paste, as before.

**The bridge is found under any folder name.** The installation check, and
installing or updating the bridge, used to look only for the mod's usual
folder name. A bridge unpacked under any other name was reported missing, and
a second copy in the same folder went unnoticed. They now recognise the mod
itself, whatever its folder is called, and warn when two copies would load.

**Trace images no longer pile up.** Images your assistant lays under a map
to trace over (including an import's) are now cleaned up like screenshots:
the newest three are kept, and clearing captures removes all but the newest.
A map whose trace image is gone still opens, just without its trace.

## 1.2.0 — 2026-10-06

Install it from Claude, let your assistant search inside every asset pack you
own, and export maps without the grid.

**Install from Claude.** Claude Desktop users can install a single
`.mcpb` file as an extension; until now, Desktop chat had no way in. In Claude
Code, the plugin now brings the map tools as well as the map-making skills.
Update the plugin with `/plugin`, or the extension by opening the new
version's `.mcpb`. The Dungeondraft mod is still installed separately: ask
your assistant to install the bridge, then restart Dungeondraft. If a bridge
is already there, it keeps a backup of the old one. The companion download
and its Connect files still work as before; use one way, not both, or your
assistant sees every tool twice.

**Connects on the first try.** The first launch after installing or updating
could fail to connect in Claude Code, because the companion was still
starting when Claude Code moved on to a fallback the companion then turned
down. It now connects on a slow first launch too.

**Search inside your asset packs.** Your assistant can look inside every
installed asset pack, including the ones the open map doesn't use, and see
which packs actually have a well, a pergola or hay bales before choosing
which to add to the map. It reads only each pack's list of files and tags,
never the art. Packs whose authors ask third-party tools not to read them are
named but left unsearched.

**Preview a pack before adding it.** Asset previews now work for packs the
map doesn't include yet, so your assistant can show you candidates before
adding a pack. Placing from such a pack is still refused until it is added,
because Dungeondraft would drop it on reopening.

**Export without the grid.** Exports can leave the grid out, the usual choice
for sharing a map or using it in a VTT that draws its own. Your grid in
Dungeondraft is put back afterwards.

**Fit things to the art, not the canvas.** Your assistant can now see how
much of an object's image is actually drawn. Much pack art fills only half its
canvas, so soil beds, rugs and shadows fitted to it now sit under the plant
or furniture instead of off to one side.

**More checks on furnished rooms.** The placement check also points out
dressing that hangs off the table or counter it stands on, one part of a
multi-piece fixture placed without the rest (bedding without its bed frame, a
hearth without its chimney), and more wall fixtures standing away from a
wall. The scene check counts how many assets come from each pack, so a map
that mixes art styles is easy to spot.

**Better map-making guidance.** The skills now cover keeping a map to one art
style, placing multi-part fixtures whole, furniture that faces the room and
sits against its wall, dressing that stays on its surface, a building's
street and planting, weathered ground and small water, lighting where people
live and darkness where they don't, and reviewing each room up close before
moving on.

**OpenCode setup.** A new Connect OpenCode file installs the skills and shows
the one entry to paste into OpenCode's settings. OpenCode has no command for
adding a server, and the Connect file never edits your settings itself.

**Update notices name the files.** When a new version is out, your assistant
gives you direct links to the right companion for your computer, the mod and
the checksums, or, for a plugin or extension, tells you how to update through
Claude.

**Windows downloads keep their good standing.** The Windows companion is now
a small launcher, `battlemap-mcp.exe`, kept the same from release to release,
with the rest of the program beside it in `battlemap-mcp.pkg`. This way,
antivirus trust earned by the launcher can carry over to new versions
instead of starting again each time. Keep the `.pkg` next to the `.exe`.

## 1.1.1 — 2026-10-01

Fixes for colours, terrain, the map checks and a few unhelpful error messages.

**All eight terrain slots paint.** Terrain slots 5 to 8 (numbered 4 to 7 by
your assistant) accepted paint but showed nothing, even after the map was
reopened. They now paint, blend with the other slots, save and undo like the
first four. Your assistant gives a slot a texture before painting it.

**Floor tiles keep their own colours.** A tiled floor placed without a colour
was always tinted brown, which turned green marble almost black and sandstone
orange. Tiles with colours of their own now show them; plain grey tiles still
get the neutral brown.

**Fewer false "this will be red" warnings.** Many Forgotten Adventures assets
were called colourable and said to render flat red, while a colour had no
visible effect on them. Your assistant now uses Dungeondraft's own rule for
which parts take a colour, including each asset pack's own settings. It
warns about flat red only when most of an asset is colourable, and mentions
smaller red parts separately.

**Quieter map checks.** Paintings, wall lanterns, curtains and similar
fixtures hung on a wall are listed as wall-mounted instead of as objects
crossing the wall. Lights on candelabras, and on anything from a pack's light
sources folder, count as having a source.

**Clearer messages.** When something unexpected goes wrong in a tool, such as
a screenshot or an export, you're told what failed instead of getting an
empty error. When the companion and the Dungeondraft mod don't share a
connection key, typically because an older or development copy of the mod is
installed, the error and the connection check say so and point to the newer
key, instead of asking you to start Dungeondraft. Window and door frames that
draw almost nothing on their own come with a note to add the matching window
or door. An asset whose image fails to load is no longer called "not an
object".

## 1.1.0 — 2026-09-25

Your assistant now works with two popular Dungeondraft mods, the Custom Snap
Mod and Moulk's Unofficial Patch, and Dungeondraft gains a settings panel where
you can pause it, undo its last step and choose how it places things.

**Custom Snap Mod support.** If you use the Custom Snap Mod, your assistant
can now see your grid, square or hex with its spacing and offset, and place
objects, rooms, walls, doors, paths, lights and prefabs on it, where your own
cursor would snap. Moves and copies travel in whole grid steps.
It reads your snap settings and never changes them. Without the mod,
nothing changes.

**Unofficial Patch support.** If you use Moulk's Unofficial Patch, your
assistant now notices and works with it: it can resize maps up to 200 tiles,
place things on the patch's Above Lights layer, and keep its camera, text and
wall changes from being undone by the patch. On a level where you've turned on
the patch's 24 terrain slots, it won't paint terrain, so it can't spoil what
you painted. Objects you've shaped with the patch's Free Transform keep their
shape when your assistant turns, scales or copies them, and groups you made
stay grouped when it moves a member. Your assistant can also tell when one of
the patch's popups is open, and keeps working while it is. Without the patch,
the one change is that an object layer Dungeondraft doesn't have, such as 150,
is now refused instead of being saved on a layer that doesn't exist.

**A real settings panel in Dungeondraft.** Settings > Battlemap MCP Bridge now shows
whether your assistant is connected and what it last did, and gives you
controls:
- **Pause AI edits** stops your assistant changing the map without closing
  anything; it can still look, and tells you it's paused.
- **Undo the assistant's last step.**
- **Check for updates**, **Snap to my grid** by default, and how many
  screenshots and exports to keep.

Your assistant can read these but can't change them. The panel also has a
proper icon instead of a blue square.

**Undo a whole request.** Your assistant marks where each request starts and
can undo all of it in one step, instead of one edit at a time. It won't undo
anything another assistant or chat did, and it tells you if something can't
be undone.

**A failed save says so.** If Dungeondraft starts saving a map and never
finishes, your assistant now learns at once that the file wasn't written and
can save again, instead of waiting a minute to be told the save might still be
running.

**Tidier in the background.** Each chat's companion now closes when that
chat ends, even in the middle of a task, instead of lingering.

## 1.0.3 — 2026-09-24

Fixes for resizing maps, water, JPG exports and the placement checks.

**Resized maps open again.** Resizing a map left its terrain, cave and floor
layers at the old size. The saved file then froze Dungeondraft when it was
reopened. Resizing now uses Dungeondraft's own Change Map Size, so everything
resizes together and painted ground past the old edge survives a reopen. Maps
can be 8 to 128 tiles a side, the limits of that resize.

**Water keeps its colour.** Styling water made it vanish until the map was
reopened. The chosen colours were also lost on reopen, which brought back
Dungeondraft's default teal. Water now stays visible, keeps its colours when
saved, and new water on a level takes the colours already used there.

**JPG and WebP exports match the editor.** They were saved at a quality of
zero, which made blocky ground and wrong colours. They now render at quality
90, and your assistant can choose another quality.

**Large batches don't go through the conversation.** Your assistant can put
up to 1,000 object placements in a file and place them in one step, which one
undo reverses. Before, it had to type every placement into the chat.

**Fewer false alarms from the placement check.** Posts and beams set over wall
corners, as the building guidance recommends, no longer count as crossing a
wall. Wall torches beside a door are no longer reported as far from the wall.

**Clearer messages.** When Dungeondraft is running but busy, for example still
loading or waiting on a dialog, you're told that instead of being asked whether
it's running. A trace image path that's too long for Windows is copied
somewhere shorter. The help no longer says trace images aren't saved with the
map, because they are. A Windows path given to a companion running under WSL
is refused with the `/mnt/c/...` form of the same file.

**Trace images show up.** A trace image loaded on a new map was saved with it
but never appeared in the editor. It now shows when it loads and hides when it
is cleared. Exports still leave it out.

## 1.0.2 — 2026-09-23

Cleaner Windows downloads, and a way to hear about the next version.

**Fewer antivirus warnings on Windows.** A couple of antivirus engines flagged
the Windows companion as suspicious because of the generic launcher that many
Python apps share, including malicious ones. The Windows companion is now built
with its own launcher and carries its name, version and icon, and every release
is scanned on VirusTotal before it is published.

**You'll hear about new versions.** The companion cannot update itself, so it
now checks GitHub at most once a day for a newer release. When there is one,
Check connection says so and your assistant passes the download link on. The
check sends nothing about you or your maps; the privacy page explains it and
how to turn it off.

## 1.0.1 — 2026-09-23

Fixes for installing on Windows.

**Check connection trusts a correct install.** On Windows, Check connection
reported a correctly installed mod as needing attention, because the companion
and the mod download stored the same bridge files with different line endings.
Both downloads now carry identical files, and the check no longer counts line
endings as a difference.

**Connect explains an existing Claude Code connection.** When Claude Code
already has a `battlemap` connection from an earlier install, Connect now
shows the command that connection runs, says whether that file still exists,
and gives the one command that removes it. Previously it only guessed that an
old entry might be in the way.

**Connect says which skills it kept.** Skills from an earlier install that
differ from this version are left in place, in case they hold your own edits.
Connect used to report them as installed anyway; it now names the skills it
kept and shows the command that updates them, backing up your copies first.

## 1.0.0 — 2026-09-22

The first public release.

**Intel Macs get a companion.** Alongside the Apple Silicon download there is
now a signed `macos-x64` companion for Intel Macs.

**The bridge keeps its settings with the rest of its files.** The save
directory you choose is now stored in the companion's own folder instead of
Dungeondraft's, so settings from an earlier installation are not picked up. If
you had chosen a save directory, choose it again.

**Re-enable the mod once after updating.** The mod's internal id changed, so
Dungeondraft treats this version as a new mod. Remove the old bridge folder,
add the new one, and tick **Battlemap MCP Bridge** in the Mods menu again.

## 0.2.3 — 2026-09-22

**Saving keeps working when its folder disappears.** The save directory is
remembered between sessions, so one set inside a temporary folder used to take
saving down with it weeks later, with nothing to explain why. Saves now fall
back to Dungeondraft's own map directory, and both the save reply and
`get_save_directory` say that is what happened.

**Your assistant checks its own work more closely.** The placement check now
also reports large objects dropped on top of each other and wall fixtures —
torches, tapestries, hearths — standing away from any wall. Both are advice
rather than errors, because a spit over a campfire looks the same to geometry
as a crate inside a crate.

**Screenshots point at something.** The assistant is told to aim the camera
before capturing, instead of photographing wherever the view was left.

**Map-making skills:** roofs either stay as overhangs or the map is delivered
with a roofless export people can actually play on; an asset is used for the
job its category was drawn for; a building gets the ground and surroundings it
stands in; furniture varies in size and angle instead of sitting on a grid; and
planning skills now hand off to the skill that does the placing.

## 0.2.2 — 2026-09-21

**Your assistant knows the map is shared.** You, Dungeondraft itself, or a
second AI app can change the map between turns, so it checks again before
telling you what is on it rather than answering from memory.

**Coordinates are explained**, including that they start at the top-left and
run downward, so "the corner at y=390" is the top of the map.

**Asking to see the map** now gets you the saved image's file path, because the
picture the assistant receives is not shown to you directly.

Tool-specific advice moved onto the tools themselves, so the guidance loaded at
the start of every conversation is shorter and more of it applies everywhere.

## 0.2.1 — 2026-09-21

**See what your assistant sees.** Screenshot and export results now include
the saved image's location, so the assistant can hand it to you.

**Opening a map is more reliable.** For a moment during a load, Dungeondraft
can report the new map's name alongside the previous map's contents; opening
now waits for the new map to be genuinely ready.

**Asset searches** report their limit where the assistant can see it, instead
of silently failing when too many search terms were passed.

## 0.2.0 — 2026-09-20

First packaged release: a signed and notarized macOS companion, the
Dungeondraft mod, and the Python package, with connect helpers for Claude Code
and Codex, and the map-making skills.
