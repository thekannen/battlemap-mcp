var script_class = "tool"

const HOST := "127.0.0.1"
const PORT := 8787
# A process launched with its own port gets a dedicated, exact listener. This
# must not fall back to PORT_SCAN: a fallback can point that process's client
# at the user's shared bridge when the requested endpoint was unavailable.
const LISTEN_PORT_ENV := "BATTLEMAP_MCP_LISTEN_PORT"
# How many ports past PORT to try. Each map opened orphans the previous
# instance's listener (see start()), so a long session walks up this range.
const PORT_SCAN := 10
# The port actually bound, published for the client to read. The token file
# next to it is what authenticates; this only says where to knock.
const PORT_FILE := "mcp_bridge_port"
const PROTOCOL_VERSION := 25

const TOKEN_FILE := "mcp_bridge_token"

const CONFIG_FILE := "mcp_bridge_config.json"

const SETTINGS_FILE := "mcp_bridge_settings.json"

const UPDATE_NOTICE_FILE := "update-notice.json"
const PANEL_ICON := "icons/mcp_bridge.png"

# Maps saved through the bridge land in a named subdirectory of Dungeondraft's
# own map folder rather than loose in it, so they are easy to find and easy to
# tell apart from maps the user made by hand.
const SAVE_SUBDIR := "battlemap-mcp"

# A peer that never sends a newline would otherwise grow its buffer without
# bound. 1 MiB is far above any legitimate request (the largest realistic one is
# a long points array, a few tens of KiB).
const MAX_LINE_BYTES := 1048576
const READ_BYTES_PER_UPDATE := 131072
const READ_BYTES_PER_CONN := 65536

const MAX_JSON_DEPTH := 64

const MAX_CONNS := 8
const MAX_TOTAL_BUFFER_BYTES := 4194304
const MAX_REQUESTS_PER_UPDATE := 8

const MAX_REQUESTS_PER_CONN_PER_UPDATE := 2
# A peer that keeps presenting a wrong proof is not a confused client.
const MAX_AUTH_FAILURES := 3
const OUT_CHUNK_BYTES := 65536
# A peer that connects and never authenticates is closed. Legitimate clients
# handshake immediately; this is what stops idle sockets accumulating.
const UNAUTHENTICATED_MS := 5000
const IDLE_MS := 30000

# Commands that get wrapped in a Dungeondraft undo record (see _record_and_dispatch).
const CREATE_CMDS := [
	"import_image", "place_object", "draw_wall", "draw_path", "add_light",
	"add_portal", "add_roof", "add_text", "duplicate_object",
]
const TRANSFORM_CMDS := ["move_element", "modify_object", "reshape_wall"]

const DELETE_CMDS := ["delete_element"]

const MAX_BATCH_ITEMS := 100
# Stroke commands rasterise on the editor thread, which also serves the socket,
# so their work is bounded before anything changes. The budget
# is cells or pixels tested; about 1 s of GDScript on the measuring Mac.
const MAX_STROKE_POINTS := 500
const STROKE_WORK_BUDGET := 400000

const MAX_FILL_POINTS := 2000

const MAX_MATERIAL_SIZE := 6
const MAX_TEXT_SIZE := 512
# Points in one wall that merge_walls and reshape_wall accept.
const MAX_WALL_POINTS := 512

const MAX_FILE_BATCH_ITEMS := 1000
# scatter_objects' avoid_rects, each checked on every attempt.
const SCATTER_MAX_AVOID_RECTS := 32
# The narrowest cell scatter_objects buckets walls into, in woxels.
const SCATTER_MIN_CELL := 256.0
const TERRAIN_CMDS := ["fill_terrain", "fill_region", "paint_terrain", "paint_path"]
const CAVE_CMDS := ["dig_cave", "clear_caves", "set_cave_entrance"]

const MATERIAL_DEFAULT_LAYER := -400

const COMPOSITE_CMDS := ["place_pattern", "scatter_objects", "build_room", "place_prefab",
	"place_objects"]

const DEFAULT_PATTERN_TINT := Color(0.62, 0.5, 0.34)
# A mask pixel darker than this cannot show a tint (the shader paints r * tint).
const MASK_VISIBLE_RED := 0.25

const MASK_DOMINANT := 0.25

const COLORABLE_DEFAULT_HINT := "If nothing fits better, Dungeondraft's own default is #6b3834."
var _pack_mask_rules := {}
const PATTERN_GREYSCALE_SAMPLE_PX := 64

const RED_MASK_MIN_SHARE := 0.9
const RED_MASK_MIN_SPREAD := 0.4
var _pattern_greyscale_cache := {}

const WOXELS_PER_TILE := 256

const DEFAULT_OBJECT_LAYER := 100

const SMART_TILE_CATEGORIES := ["Smart Tiles", "Smart Tiles Double"]
# Contact-sheet limits. Capped because each asset is decoded and rescaled, and
# because a sheet of hundreds is unreadable anyway — the point is to choose
# between a handful of candidates, not to browse a library.
const PREVIEW_MAX_ASSETS := 32
const PREVIEW_BG := Color(0.34, 0.34, 0.36, 1.0)
# A colourable asset's raw texture IS its unpainted red mask, so on the neutral
# ground it reads as red ART rather than "whatever colour you pass". Giving it a
# distinct ground is what stops that misreading.
const PREVIEW_BG_COLORABLE := Color(0.16, 0.26, 0.32, 1.0)

const TILE_PREVIEW_CATEGORIES := ["Simple Tiles", "Smart Tiles", "Smart Tiles Double",
	"Patterns Colorable"]

const KIND_NAMES := {
	1: "wall", 2: "wall_portal", 3: "portal", 4: "object",
	5: "path", 6: "light", 7: "pattern", 8: "roof",
}
# kind string -> the Level child collection that holds those nodes.
const COLLECTIONS := {
	"objects": "Objects", "walls": "Walls", "lights": "Lights",
	"paths": "Pathways", "portals": "Portals", "roofs": "Roofs",
	"texts": "Texts",
}

const META_SERVER := "mcp_bridge_server"
const META_PORT := "mcp_bridge_port"
const META_OWNER := "mcp_bridge_owner"

const META_TOKEN := "mcp_bridge_token"
# Every staged image name this process has embedded; see _import_image.
const META_EMBEDDED := "mcp_bridge_embedded"

const ZOOM_UNIT_FALLBACK := 4.0

var _instance_id := 0
var _port := PORT
# Raw camera zoom of the 100% level, as _apply_zoom last measured it; 0 until
# a bridge zoom has run in this instance. See _camera_state.
var _zoom_unit := 0.0
# Per-command log bracketing, off by default so normal use stays quiet.
# Toggled at runtime by set_verbose — no restart needed.
var _verbose := false

var _paused := false
var _panel = null
var _panel_labels := {}
var _panel_controls := {}
var _last_request := ""
# paint_material's mesh before its stroke, for the history op _build_op makes.
var _material_before = null

var _select_tool_enabled := false

var _signals := {}

var _save_in_flight := false
var _save_path := ""
var _save_is_backup := false
var _save_started_ms := 0
# Saves Dungeondraft has actually begun. OnSaveBegin fires inside SaveMap when
# a save starts, so an unchanged count across a SaveMap call means it declined.
var _save_begins := 0
var _last_save_path := ""
var _saves_seen := 0
# Map edits this bridge made since the last finished save, and the sessions
# that made them, so open_map can refuse to throw them away. Edits made
# by hand in Dungeondraft are not seen here.
var _unsaved_edits := 0
var _unsaved_sessions := {}

var _save_stale_path := ""

var _save_failed_path := ""
# A save that never reports its end would wedge every mutating command forever,
# so the in-flight flag expires. Generous: a large map on a slow disk is slow,
# and expiring early is worse than expiring late.
const SAVE_STALE_MS := 60000

var _assigned := []
var _assign_seq := 0
const ASSIGN_LOG_MAX := 4000

# Dungeondraft's layer values, as read off the layer menu (see _layer_index).
const LAYER_MIN := -500
const LAYER_MAX := 900
const LAYER_STEP := 100

const SAFE_DURING_SAVE := [
	"ping", "get_status", "set_verbose", "log_marker",
	"list_asset_categories", "list_assets", "list_asset_packs", "list_elements", "get_composition_snapshot", "get_element",
	"preview_assets", "theme_terms", "check_objects",
	"list_levels", "get_terrain", "get_save_directory",
	"get_map_style", "get_cave",
	"list_tool_controls", "list_prefabs", "get_camera", "get_recent_nodes",
	"get_tool_layer", "get_snap_settings", "checkpoint", "list_checkpoints",

	"screenshot", "export_map",
	"get_operation",
]

const MAP_UNCHANGED_CMDS := ["set_camera", "fit_elements", "focus_element", "save_map",
	"select_elements", "clear_selection", "select_tool", "set_tool_layer",
	"set_save_directory", "set_grid", "set_level", "vtt_object_outlines"]

# Commands whose handler pushes its own history op, so _build_op returning null
# for them does not mean "outside history".
const SELF_RECORDING_CMDS := ["merge_walls"]

const UNSAFE_DURING_EXPORT := ["screenshot", "export_map", "preview_assets"]

func _enable_tool(tool_name : String, editor_tool, do_enable := true) -> bool:
	var was_active := str(Global.Editor.ActiveToolName) == tool_name
	if do_enable and editor_tool != null and editor_tool.has_method("Enable"):
		editor_tool.Enable()
	return was_active

# Same rule as _release_tool, for sites that only hold the tool's name.
func _release_tool_named(tool_name : String) -> void:
	if not Global.Editor.Tools.has(tool_name):
		return
	_release_tool(
		Global.Editor.Tools[tool_name],
		str(Global.Editor.ActiveToolName) == tool_name)

func _rearm_active_tool() -> void:
	if Global.Editor == null:
		return
	var active_name = str(Global.Editor.ActiveToolName)
	# No tool selected yet (a freshly created map) reads back as "Null".
	if active_name == "" or active_name == "Null":
		return
	if not Global.Editor.Tools.has(active_name):
		return
	var active = Global.Editor.Tools[active_name]
	if active.has_method("Enable"):
		active.Enable()

func _release_tool(editor_tool, was_active : bool) -> void:
	# The UI still points at this tool, so leave it enabled — that is the state
	# the editor expects it to be in, and disabling it here is what crashes.
	if was_active:
		return
	if editor_tool != null and editor_tool.has_method("Disable"):
		editor_tool.Disable()
		# A disabled SelectTool has no transform box, and DeselectAll on one
		# throws inside EnableTransformBox.
		if Global.Editor.Tools.get("SelectTool") == editor_tool:
			_select_tool_enabled = false

var _server : TCP_Server = null
# Each entry: { "peer": StreamPeerTCP, "buf": String, "out": PoolByteArray,
#               "born": int, "last": int, "cnonce": String, "snonce": String,
#               "closing": bool }
var _conns := []
var _crypto = null
var _undo_stack := []
var _redo_stack := []

var _tree_pending := {}

var _op_serial := 0
var _lost_serial := 0
var _current_session := ""
var _checkpoints := {}
const MAX_CHECKPOINTS := 20
const CHECKPOINT_WARN_STEPS := 5
# Commands that never enter history themselves and are not map edits a
# checkpoint could miss.
const CHECKPOINT_CMDS := ["checkpoint", "rollback_checkpoint", "list_checkpoints"]
var _token := ""

const MAX_UNDO_OPS := 1000

const SNAPSHOT_BUDGET_BYTES := 64 * 1024 * 1024

# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

func _state_directory() -> String:

	var home = OS.get_environment("USERPROFILE") if OS.get_name() == "Windows" else OS.get_environment("HOME")
	var base = ""
	if OS.get_name() == "Windows":
		base = OS.get_environment("LOCALAPPDATA")
		if not base.is_abs_path(): base = home.plus_file("AppData/Local")
	elif OS.get_name() == "OSX":
		base = home.plus_file("Library/Application Support")
	else:
		base = OS.get_environment("XDG_STATE_HOME")
		if not base.is_abs_path(): base = home.plus_file(".local/state")
	if not base.is_abs_path(): return ""
	return base.plus_file("battlemap-mcp")

func _token_path() -> String:
	var base = _state_directory()
	return base.plus_file(TOKEN_FILE) if base != "" else ""

func _config_path() -> String:
	var base = _state_directory()
	return base.plus_file(CONFIG_FILE) if base != "" else ""

func _reuse_process_token() -> String:
	if OS.get_name() != "Windows" or not Engine.has_meta(META_TOKEN):
		return ""
	var kept = Engine.get_meta(META_TOKEN)
	if typeof(kept) != TYPE_DICTIONARY or kept.get("path") != _token_path():
		return ""
	var token = kept.get("token")
	if typeof(token) != TYPE_STRING or token.length() != 64:
		return ""
	var f = File.new()
	if f.open(_token_path(), File.READ) != OK:
		return ""
	var persisted = f.get_as_text()
	f.close()
	return token if persisted == token else ""

func _ensure_token() -> String:
	var reused = _reuse_process_token()
	if reused != "":
		print("[mcp-bridge] reusing this session's verified token")
		return reused
	if Engine.has_meta(META_TOKEN):
		Engine.remove_meta(META_TOKEN)
	var f = File.new()
	# Replace the old inode before writing: chmod does not revoke an already
	# open handle held by another account. Never write a secret into that inode.
	if not _harden_token_file(true):
		return ""

	var token := ""

	var crypto = null
	if ClassDB.can_instance("Crypto"):
		crypto = ClassDB.instance("Crypto")

	if crypto == null:
		print("[mcp-bridge] FATAL: this build cannot instance Crypto, so no secure token can be generated.")
		return ""
	var raw = crypto.generate_random_bytes(32)
	if typeof(raw) != TYPE_RAW_ARRAY or raw.size() != 32:
		print("[mcp-bridge] FATAL: Crypto.generate_random_bytes returned %s bytes, expected 32." % (
			raw.size() if typeof(raw) == TYPE_RAW_ARRAY else "non-byte"))
		return ""
	token = raw.hex_encode()

	if f.open(_token_path(), File.WRITE) != OK:
		print("[mcp-bridge] FATAL: could not write bridge token; the bridge is OFF for this session.")
		return ""
	f.store_string(token)
	f.flush()
	var write_error = f.get_error()
	f.close()
	if write_error != OK:
		print("[mcp-bridge] FATAL: could not persist bridge token; the bridge is OFF for this session.")
		return ""
	# Recheck after close and read the actual persisted bytes. A successful
	# open/store alone does not establish that the client can read this token.
	if not _harden_token_file():
		return ""
	if f.open(_token_path(), File.READ) != OK:
		return ""
	var persisted = f.get_as_text()
	f.close()
	if persisted != token:
		print("[mcp-bridge] FATAL: token persistence verification failed; the bridge is OFF.")
		return ""
	if OS.get_name() == "Windows":
		Engine.set_meta(META_TOKEN, {"path": _token_path(), "token": token})
	return token

# Godot 3 has no file-permission API, so use the native platform tools and
# verify the resulting access boundary. A warning is not enough: accepting a
# public token makes the HMAC authentication secret public too.
func _unix_execute(executable: String, arguments: Array) -> int:

	var escaped = []
	for argument in arguments:
		escaped.append(str(argument).replace("\\", "\\\\").replace("\"", "\\\"").replace("$", "\\$").replace("`", "\\`"))
	var output = []
	var result = OS.execute(executable, escaped, true, output, true)
	if result != 0:
		for message in output:
			print(str(message).strip_edges())
	return result

func _powershell_token_check(script: String, path: String, reset: bool) -> int:
	# -Command reparses arguments as source. Encode an ASCII script with a
	# base64 path instead, including paths containing quotes or metacharacters.
	var source = "$p=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + Marshalls.raw_to_base64(path.to_utf8()) + "'));$reset=" + ("$true;" if reset else "$false;") + script
	var ascii_bytes = source.to_utf8()
	var utf16 = PoolByteArray()
	utf16.resize(ascii_bytes.size() * 2)
	for i in range(ascii_bytes.size()):
		utf16[i * 2] = ascii_bytes[i]
		utf16[i * 2 + 1] = 0
	var powershell = OS.get_environment("SystemRoot").plus_file("System32/WindowsPowerShell/v1.0/powershell.exe")
	var output = []
	var result = OS.execute(powershell, ["-NoProfile", "-NonInteractive", "-EncodedCommand", Marshalls.raw_to_base64(utf16)], true, output)
	if result != 0:
		for message in output:
			print("[mcp-bridge] " + str(message).strip_edges())
	return result

func _harden_token_file(reset: bool = false) -> bool:
	var path = _token_path()
	var os_name = OS.get_name()
	if os_name == "X11":
		# Preserve the inherited Linux path. POSIX ACL masks follow chmod;
		# unlike macOS, Linux has no chmod -N to remove extended ACL entries.
		var linux_script = "set -eu\np=$1\nparent=${p%/*}\ncase \"$p\" in /*) ;; *) exit 1;; esac\n# Refuse any redirected ancestor before creating our own directory.\nd=$parent\nwhile test \"$d\" != /; do\n test ! -L \"$d\"\n d=${d%/*}\n test -n \"$d\" || d=/\ndone\nif test ! -e \"$parent\"; then\n test \"${2:-0}\" = 1\n (umask 077; /bin/mkdir -p \"$parent\")\nfi\n# A redirected parent is refused, not chmodded through its target.\ntest \"$(cd \"$parent\" && /bin/pwd -P)\" = \"$parent\"\ntest \"$(/usr/bin/stat -c %u -- \"$parent\")\" = \"$(/usr/bin/id -u)\"\ntest ! -L \"$p\"\nif test -e \"$p\"; then\n test -f \"$p\"\n test \"$(/usr/bin/stat -c %u -- \"$p\")\" = \"$(/usr/bin/id -u)\"\n test \"$(/usr/bin/stat -c %h -- \"$p\")\" = 1\nfi\n# Private parent prevents other accounts replacing the entry between checks.\n/bin/chmod 700 \"$parent\"\ntest \"$(/usr/bin/stat -c %a -- \"$parent\")\" = 700\nif test \"${2:-0}\" = 1; then\n if test -e \"$p\"; then /bin/rm \"$p\"; fi\n (umask 077; set -C; : > \"$p\")\nfi\ntest -f \"$p\" && test ! -L \"$p\"\n/bin/chmod 600 \"$p\"\ntest \"$(/usr/bin/stat -c %a -- \"$p\")\" = 600\ntest \"$(/usr/bin/stat -c %u -- \"$p\")\" = \"$(/usr/bin/id -u)\"\ntest \"$(/usr/bin/stat -c %h -- \"$p\")\" = 1\n"
		if _unix_execute("/bin/sh", ["-c", linux_script, "--", path, "1" if reset else "0"]) == 0:
			return true
	if os_name == "OSX":
		var mac_script = "set -eu\nreason='native permission command failed; check storage access and macOS permission tools'\ntrap 'status=$?; if test \"$status\" != 0; then printf \"%s\\n\" \"[mcp-bridge] token storage: $reason\" >&2; fi' 0\np=$1\nparent=${p%/*}\nreason='token path must be absolute'\ncase \"$p\" in /*) ;; *) exit 1;; esac\n# Refuse any redirected ancestor before creating our own directory.\nreason='redirected ancestor refused; use a real private storage directory'\nd=$parent\nwhile test \"$d\" != /; do\n test ! -L \"$d\"\n d=${d%/*}\n test -n \"$d\" || d=/\ndone\nif test ! -e \"$parent\"; then\n reason='missing state directory during verification; restart to create private storage'\n test \"${2:-0}\" = 1\n reason='cannot create private state directory; check parent write access'\n (umask 077; /bin/mkdir -p \"$parent\")\nfi\n# A redirected parent is refused, not chmodded through its target.\nreason='redirected parent refused; use a real private storage directory'\ntest \"$(cd \"$parent\" && /bin/pwd -P)\" = \"$parent\"\nreason='state directory owner mismatch; use storage owned by the current account'\ntest \"$(/usr/bin/stat -f %u \"$parent\")\" = \"$(/usr/bin/id -u)\"\nreason='token symlink refused; use a regular private token file'\ntest ! -L \"$p\"\nif test -e \"$p\"; then\n reason='token must be a regular file'\n test -f \"$p\"\n reason='token owner mismatch; use a token owned by the current account'\n test \"$(/usr/bin/stat -f %u \"$p\")\" = \"$(/usr/bin/id -u)\"\n reason='token hard link refused; use a file with a single link'\n test \"$(/usr/bin/stat -f %l \"$p\")\" = 1\nfi\n# Private parent prevents other accounts replacing the entry between checks.\nreason='cannot restrict private state directory ACL or mode; check ownership and access'\n/bin/chmod -N \"$parent\"\n/bin/chmod 700 \"$parent\"\ntest \"$(/usr/bin/stat -f %Lp \"$parent\")\" = 700\nif test \"$2\" = 1; then\n reason='cannot rotate token; check private directory write access'\n if test -e \"$p\"; then /bin/rm \"$p\"; fi\n (umask 077; set -C; : > \"$p\")\nfi\nreason='missing token or nonregular token during verification; restart to create private storage'\ntest -f \"$p\"\ntest ! -L \"$p\"\nreason='cannot restrict token ACL or mode; check ownership and access'\n/bin/chmod -N \"$p\"\n/bin/chmod 600 \"$p\"\ntest \"$(/usr/bin/stat -f %Lp \"$p\")\" = 600\ntest \"$(/usr/bin/stat -f %u \"$p\")\" = \"$(/usr/bin/id -u)\"\ntest \"$(/usr/bin/stat -f %l \"$p\")\" = 1\n"
		if _unix_execute("/bin/sh", ["-c", mac_script, "--", path, "1" if reset else "0"]) == 0:
			return true
	elif os_name == "Windows":

		var acl_script = "$ErrorActionPreference='Stop'; try {\n$me=[Security.Principal.WindowsIdentity]::GetCurrent().User\n$SID=[Security.Principal.SecurityIdentifier]\n$AR=[Security.AccessControl.FileSystemAccessRule]\nfunction Owner($e){$e.GetAccessControl('Owner').GetOwner($SID)}\nfunction PrivateAcl($path) {\n $entry=Get-Item -Force -LiteralPath $path\n $owner=(Owner $entry)\n if($owner -ne $me){throw ('owner mismatch: expected '+$me.Value+', actual '+$owner.Value)}\n $acl=$entry.GetAccessControl('Access')\n $inherit=0\n if($entry.PSIsContainer){$inherit=3}\n $acl.SetAccessRuleProtection($true,$false)\n foreach($r in @($acl.Access)){$acl.PurgeAccessRules($r.IdentityReference)}\n $acl.SetAccessRule($AR::new($me,'FullControl',$inherit,'None','Allow'))\n $entry.SetAccessControl($acl)\n $actual=$entry.GetAccessControl('Access')\n $rules=@($actual.GetAccessRules($true,$true,$SID))\n if(!$actual.AreAccessRulesProtected -or $rules.Count -ne 1){throw 'acl'}\n $r=$rules[0]\n if($r.IdentityReference -ne $me -or $r.AccessControlType -ne 'Allow' -or $r.FileSystemRights -ne 2032127 -or $r.InheritanceFlags -ne $inherit -or $r.PropagationFlags -ne 0){throw 'acl'}\n}\n$parent=[IO.Path]::GetDirectoryName($p)\n$d=$parent\nwhile($d){$e=Get-Item -Force -LiteralPath $d -ErrorAction SilentlyContinue;if($e -and ($e.Attributes -band 1024)){throw 'redirected parent'};$d=[IO.Path]::GetDirectoryName($d)}\nif(!(Test-Path -LiteralPath $parent)){\n if(!$reset){throw 'missing state directory'}\n $da=[Security.AccessControl.DirectorySecurity]::new()\n $da.SetAccessRuleProtection($true,$false)\n $da.AddAccessRule($AR::new($me,'FullControl',3,0,'Allow'))\n [IO.Directory]::CreateDirectory($parent,$da)|Out-Null\n}\n$item=Get-Item -Force -LiteralPath $p -ErrorAction SilentlyContinue\nif($null -ne $item){\n if($item.PSIsContainer -or ($item.Attributes -band 1024)){throw 'type'}\n if((Owner $item) -ne $me){throw ('owner mismatch: expected '+$me.Value+', actual '+(Owner $item).Value)}\n $links=@(& \"$env:SystemRoot\\System32\\fsutil.exe\" hardlink list $p)\n if($LASTEXITCODE -ne 0 -or $links.Count -ne 1){throw 'links'}\n}\nPrivateAcl $parent\nif($reset){\n if($null -ne $item){[IO.File]::Delete($p)}\n $acl=[Security.AccessControl.FileSecurity]::new()\n $acl.SetOwner($me);$acl.SetAccessRuleProtection($true,$false)\n $acl.AddAccessRule($AR::new($me,'FullControl','Allow'))\n $stream=[IO.FileStream]::new($p,[IO.FileMode]::CreateNew,2032127,[IO.FileShare]::None,4096,[IO.FileOptions]::None,$acl)\n $stream.Dispose()\n}\nPrivateAcl $p\nexit 0\n} catch {Write-Output ('token storage: '+$_.Exception.Message);exit 1}\n"
		if _powershell_token_check(acl_script, path, reset) == 0:
			return true
	print("[mcp-bridge] FATAL: private token storage could not be verified; the bridge is OFF.")
	return false

const HASH_SHA256 := 2
const HMAC_BLOCK_BYTES := 64

func _sha256_bytes(data : PoolByteArray) -> PoolByteArray:
	var ctx = ClassDB.instance("HashingContext")
	ctx.start(HASH_SHA256)
	ctx.update(data)
	return ctx.finish()

func _hmac_sha256(key : PoolByteArray, message : PoolByteArray) -> PoolByteArray:
	var block = key
	if block.size() > HMAC_BLOCK_BYTES:
		block = _sha256_bytes(block)
	while block.size() < HMAC_BLOCK_BYTES:
		block.append(0)
	var inner := PoolByteArray()
	var outer := PoolByteArray()
	for i in range(HMAC_BLOCK_BYTES):
		inner.append(block[i] ^ 0x36)
		outer.append(block[i] ^ 0x5c)
	inner.append_array(message)
	var digest = _sha256_bytes(inner)
	outer.append_array(digest)
	return _sha256_bytes(outer)

func _proof(role : String, cnonce : String, snonce : String) -> String:
	var message = "dd-mcp/%d|%s|%s|%s" % [PROTOCOL_VERSION, role, cnonce, snonce]
	return _hmac_sha256(_token.to_utf8(), message.to_utf8()).hex_encode()

func _message_proof(role : String, c : Dictionary, payload : String) -> String:
	var message = "dd-mcp/%d|%s|%s|%s|1|%s" % [PROTOCOL_VERSION, role, c["cnonce"], c["snonce"], payload]
	return _hmac_sha256(_token.to_utf8(), message.to_utf8()).hex_encode()

# Compare a MAC without stopping at the first differing character.
func _same_proof(given : String, expected : String) -> bool:
	if given.length() != expected.length():
		return false
	var diff := 0
	for i in range(expected.length()):
		diff = diff | (given.ord_at(i) ^ expected.ord_at(i))
	return diff == 0

func _valid_nonce(nonce) -> bool:
	if typeof(nonce) != TYPE_STRING or nonce.length() != 32:
		return false
	for i in range(nonce.length()):
		if "0123456789abcdef".find(nonce.substr(i, 1)) == -1:
			return false
	return true

func _random_hex(bytes : int) -> String:
	return _crypto.generate_random_bytes(bytes).hex_encode()

func _dedicated_port():
	var configured = OS.get_environment(LISTEN_PORT_ENV)
	if configured == "":
		return null
	if not configured.is_valid_integer():
		print("[mcp-bridge] invalid %s; refusing to listen" % LISTEN_PORT_ENV)
		return -1
	var port = int(configured)
	if port < 1024 or port > 65535:
		print("[mcp-bridge] %s must be between 1024 and 65535; refusing to listen" % LISTEN_PORT_ENV)
		return -1
	return port

func start():
	_bridge_version = _read_bridge_version()
	_token = _ensure_token()
	if _token == "":
		print("[mcp-bridge] FATAL: refusing to listen without a secure token. " +
			"The bridge is OFF for this session.")
		return

	if not ClassDB.can_instance("HashingContext"):
		print("[mcp-bridge] FATAL: this build cannot instance HashingContext, " +
			"so peers cannot be authenticated. The bridge is OFF for this session.")
		return
	_crypto = ClassDB.instance("Crypto")
	if _crypto == null:
		print("[mcp-bridge] FATAL: Crypto unavailable at start. The bridge is OFF for this session.")
		return
	_connect_signals()

	_instance_id = OS.get_ticks_usec()

	for cand in [Engine, ProjectSettings, Global.Editor, Global.World]:
		if cand != null and not cand.has_meta("mcp_first_writer"):
			cand.set_meta("mcp_first_writer", _instance_id)

	var host = Engine
	var parked = null
	if host != null and host.has_meta(META_SERVER):
		parked = host.get_meta(META_SERVER)
	if parked != null and is_instance_valid(parked) and parked.is_listening():
		_server = parked
		_port = PORT
		if host.has_meta(META_PORT):
			_port = int(host.get_meta(META_PORT))
		host.set_meta(META_OWNER, _instance_id)
		_register_tool()
		print("[mcp-bridge] adopted the existing listener on %s:%d (protocol v%d)" % [HOST, _port, PROTOCOL_VERSION])
		return

	# Nothing to adopt: bind fresh. The normal bridge scans if something outside
	# Dungeondraft holds 8787. A dedicated launch chooses its own port and must bind
	# exactly that port; scanning would break its ownership boundary.
	var requested_port = _dedicated_port()
	if requested_port == -1:
		_register_tool()
		return
	var bound = -1
	var attempts = 1 if requested_port != null else PORT_SCAN
	for i in range(attempts):
		var candidate = requested_port if requested_port != null else PORT + i
		var srv = TCP_Server.new()
		if srv.listen(candidate, HOST) == OK:
			_server = srv
			bound = candidate
			break

	if bound == -1:
		_server = null
		if requested_port != null:
			print("[mcp-bridge] FAILED to listen on dedicated port %d" % requested_port)
			_register_tool()
			return
		var last = PORT + PORT_SCAN - 1
		print("[mcp-bridge] FAILED to listen on any port in %d-%d" % [PORT, last])
		OS.alert("MCP bridge could not open a port in %d-%d.\nQuit and reopen Dungeondraft; if that fails, another program is holding these ports." % [PORT, last], "Battlemap MCP Bridge")
		_register_tool()
		return

	_port = bound
	if host != null:
		host.set_meta(META_SERVER, _server)
		host.set_meta(META_PORT, bound)
		host.set_meta(META_OWNER, _instance_id)
	_write_port_file(bound)
	_register_tool()
	print("[mcp-bridge] listening on %s:%d (protocol v%d)" % [HOST, bound, PROTOCOL_VERSION])

	var running_sha = _bridge_sha256()
	print("[mcp-bridge] running bridge %s" % (running_sha.substr(0, 12) if running_sha != ""
		else "(unidentified: Dungeondraft's script header was not recognised)"))
	print("[mcp-bridge] token file: %s" % _token_path())
	print("[mcp-bridge] auth: per-connection HMAC-SHA256 challenge; the token is never sent")

func _write_port_file(port : int) -> void:

	if OS.get_environment(LISTEN_PORT_ENV) != "":
		return
	var f = File.new()
	if f.open(_state_directory().plus_file(PORT_FILE), File.WRITE) == OK:
		f.store_string(str(port))
		f.close()
	else:
		print("[mcp-bridge] warning: could not write %s; clients will assume port %d" % [PORT_FILE, PORT])

func update(delta : float):
	if _server == null:
		return
	# Exactly one instance drains the shared listener: the one that started most
	# recently. Without this the adopted socket would be polled by every
	# instance ever created for this session.
	var host = Engine
	if host.has_meta(META_OWNER) and host.get_meta(META_OWNER) != _instance_id:
		return

	_tick_export_job()

	var now = OS.get_ticks_msec()
	var accepts := MAX_CONNS
	while accepts > 0 and _server.is_connection_available():
		accepts -= 1
		var peer = _server.take_connection()
		peer.set_no_delay(true)
		if _conns.size() >= MAX_CONNS:
			# Dropped without an error response on purpose: writing one needs
			# the very output path a flood is trying to fill.
			peer.disconnect_from_host()
			continue
		_conns.append({ "peer": peer, "buf": PoolByteArray(), "scan": 0, "authenticated": false, "out": PoolByteArray(), "sent": 0, "born": now,
			"last": now, "cnonce": "", "snonce": "", "closing": false, "bad": 0 })

	# Work per frame is bounded: this runs on the thread that draws the editor.
	var budget := MAX_REQUESTS_PER_UPDATE
	var read_budget := READ_BYTES_PER_UPDATE
	var scan_budget := READ_BYTES_PER_UPDATE
	var buffered := 0
	var still_open := []
	for c in _conns:
		var peer : StreamPeerTCP = c["peer"]
		if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			continue

		if not c["authenticated"] and now - c["born"] > UNAUTHENTICATED_MS:
			peer.disconnect_from_host()
			continue
		var avail = min(peer.get_available_bytes(), min(READ_BYTES_PER_CONN, read_budget))
		if avail > 0 and not c["closing"]:
			c["last"] = now
			read_budget -= avail
			var res = peer.get_data(avail)
			if res[0] == OK:
				var incoming : PoolByteArray = c["buf"]
				incoming.append_array(res[1])
				c["buf"] = incoming
				if c["buf"].size() > MAX_LINE_BYTES:
					c["buf"] = PoolByteArray()
					c["closing"] = true
		# Keep raw bytes until a complete frame; UTF-8 can span socket reads.
		var mine := MAX_REQUESTS_PER_CONN_PER_UPDATE
		while c["scan"] < c["buf"].size() and budget > 0 and mine > 0 and scan_budget > 0 and not c["closing"]:
			var at = c["scan"]
			c["scan"] += 1
			scan_budget -= 1
			if c["buf"][at] != 10:
				continue
			var line = ""
			if at > 0:
				line = c["buf"].subarray(0, at - 1).get_string_from_utf8().strip_edges()
			if at + 1 >= c["buf"].size():
				c["buf"] = PoolByteArray()
			else:
				c["buf"] = c["buf"].subarray(at + 1, c["buf"].size() - 1)
			c["scan"] = 0
			# Empty and whitespace frames consume the same allowance as commands.
			budget -= 1
			mine -= 1
			if line != "":
				_handle_line(c, line)
				if c["bad"] >= MAX_AUTH_FAILURES:
					c["closing"] = true

		_flush(c)

		# A queued response the peer never reads used to be a blocking write.
		# Now it simply waits here, and these deadlines decide when to give up.
		var unauthenticated = not c["authenticated"] and now - c["born"] > UNAUTHENTICATED_MS
		var idle = now - c["last"] > IDLE_MS

		buffered += c["buf"].size() + (c["out"].size() - c["sent"])
		if (c["closing"] and c["out"].size() == 0) or unauthenticated or idle:
			peer.disconnect_from_host()
			continue
		if buffered > MAX_TOTAL_BUFFER_BYTES:
			# One peer per frame, the one that crossed the line: enough to stop
			# unbounded growth without punishing connections that behaved.
			print("[mcp-bridge] dropping a connection: buffered bytes across peers exceeded %d" % MAX_TOTAL_BUFFER_BYTES)
			peer.disconnect_from_host()
			continue
		still_open.append(c)
	# Round-robin: whoever was served first this frame goes last next frame, so
	# a busy peer cannot hold the front of the queue.
	if still_open.size() > 1:
		still_open.append(still_open.pop_front())
	_conns = still_open

# Write what the kernel will take right now and keep the rest for the next
# frame. put_data() blocks until the peer drains, which on this thread means
# the editor stops (security review 2026-09-13); put_partial_data() never does.
func _flush(c : Dictionary) -> void:
	var peer : StreamPeerTCP = c["peer"]
	var pending = c["out"].size() - c["sent"]
	if pending > 0:
		if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			c["out"] = PoolByteArray()
			c["sent"] = 0
			return

		var last = c["sent"] + min(OUT_CHUNK_BYTES, pending) - 1
		var res = peer.put_partial_data(c["out"].subarray(c["sent"], last))
		if res[0] != OK:
			c["out"] = PoolByteArray()
			c["sent"] = 0
			c["closing"] = true
			return
		var sent = res[1]
		if sent <= 0:
			return
		c["sent"] += sent
		if c["sent"] >= c["out"].size():
			c["out"] = PoolByteArray()
			c["sent"] = 0

# ---------------------------------------------------------------------------
# Request handling
# ---------------------------------------------------------------------------

func _json_too_deep(text : String) -> bool:
	# Too few brackets to nest that deep, counted natively: most requests. A
	# sibling close-open pair never deepens, so points arrays collapse first.
	var flat = text.replace("], [", "").replace("],[", "").replace("}, {", "").replace("},{", "")
	if flat.length() * 2 - flat.replace("[", "").length() - flat.replace("{", "").length() \
			<= MAX_JSON_DEPTH:
		return false
	var n := text.length()
	var depth := 0
	var i := 0
	while i < n:
		var ch : int = text.ord_at(i)
		if ch == 34:
			var j : int = text.find("\"", i + 1)
			while j != -1:
				var k : int = j - 1
				while text.ord_at(k) == 92:
					k -= 1
				if (j - 1 - k) % 2 == 0:
					break
				j = text.find("\"", j + 1)
			if j == -1:
				return false
			i = j
		elif ch == 91 or ch == 123:
			depth += 1
			if depth > MAX_JSON_DEPTH:
				return true
		elif ch == 93 or ch == 125:
			depth -= 1
		i += 1
	return false

func _parse_peer_json(text : String):
	if _json_too_deep(text):
		return null
	var parsed = JSON.parse(text)
	return parsed.result if parsed.error == OK else null

func _handle_line(c : Dictionary, line : String):
	if _json_too_deep(line):
		_send(c, _err("invalid JSON request: nested deeper than %d" % MAX_JSON_DEPTH))
		c["closing"] = true
		return
	var envelope = JSON.parse(line).result
	if typeof(envelope) != TYPE_DICTIONARY:
		_send(c, _err("invalid JSON request"))
		return
	if str(envelope.get("cmd", "")) == "hello":
		var nonce = envelope.get("nonce", "")
		if c["snonce"] != "" or envelope.get("protocol", 0) != PROTOCOL_VERSION or not _valid_nonce(nonce):
			_send(c, _err("hello requires protocol %d and a fresh 32-character hex nonce" % PROTOCOL_VERSION))
			c["closing"] = true
			return
		c["cnonce"] = nonce
		c["snonce"] = _random_hex(16)
		_send(c, _ok({ "protocol": PROTOCOL_VERSION, "nonce": c["snonce"],
			"proof": _proof("server", nonce, c["snonce"]) }))
		return
	# Diagnostic ping is only available BEFORE hello. Python always uses the
	# authenticated envelope, including for ping, and never trusts raw replies.
	if str(envelope.get("cmd", "")) == "ping" and c["snonce"] == "":
		var diagnostic_ping = _record_and_dispatch({ "cmd": "ping" })
		# Installation paths and process identity require an authenticated caller.
		diagnostic_ping.get("result", {}).erase("bridge_root")
		diagnostic_ping.get("result", {}).erase("process_id")
		# Which other mods are loaded is not needed to diagnose a connection.
		for key in ["unofficial_patch", "soft_shadows", "animated_doors", "theme_search", "better_terrain"]:
			diagnostic_ping.get("result", {}).erase(key)
		_send(c, diagnostic_ping)
		return
	var body = envelope.get("payload", null)
	if c["snonce"] == "" or typeof(body) != TYPE_STRING or envelope.get("seq", 0) != 1 or c["authenticated"]:
		c["bad"] += 1
		_send(c, _err("expected an authenticated protocol %d request" % PROTOCOL_VERSION))
		return
	if not _same_proof(str(envelope.get("auth", "")), _message_proof("request", c, body)):
		c["bad"] += 1
		_send(c, _err("bad or missing token"))
		return
	c["authenticated"] = true
	# Consume the session before dispatch: even a pipelined duplicate cannot run.
	c["closing"] = true
	var req = _parse_peer_json(body)
	var resp : Dictionary
	if typeof(req) != TYPE_DICTIONARY:
		resp = _err("invalid authenticated JSON request")
	elif req.has("token"):
		resp = _err("token fields are not accepted")
	elif req.has("expect_instance") and str(req["expect_instance"]) != str(_instance_id):
		# A tool that edits by earlier readings pins its requests to the
		# instance it read; a map opened since then started this one. Refuse
		# before anything runs, so those edits cannot reach this map.
		resp = _err(("map_replaced: a different map is open now (this request " +
			"was meant for bridge instance %s), so nothing was done") % str(req["expect_instance"]))
	else:
		if _verbose:
			print("[mcp-bridge] >>> %s %s" % [str(req.get("cmd", "?")), _log_args(req)])
		resp = _record_and_dispatch(req)
		if _verbose:
			print("[mcp-bridge] <<< %s %s" % [str(req.get("cmd", "?")), str(resp.get("ok", false))])

	resp["bridge_instance"] = _instance_id
	var response_body = _wire_json(resp)
	_send(c, { "seq": 1, "payload": response_body, "auth": _message_proof("response", c, response_body) })

# The request minus the noise: token never, and long arrays summarised so a
# 200-point polyline does not bury the log it is supposed to make readable.
func _log_args(req : Dictionary) -> String:
	var parts := []
	for k in req.keys():
		if k == "cmd" or k == "token" or k == "auth" or k == "nonce":
			continue
		var v = req[k]
		if typeof(v) == TYPE_ARRAY and v.size() > 4:
			parts.append("%s=[%d items]" % [k, v.size()])
		else:
			parts.append("%s=%s" % [k, str(v)])
	parts.sort()
	return "{" + PoolStringArray(parts).join(" ") + "}"

var _wire_unsafe : RegEx = null

func _wire_json(value) -> String:
	var body = JSON.print(value)
	if _has_non_finite(body):
		body = JSON.print(_finite(value))
	var bytes = body.to_utf8()
	if _wire_unsafe == null:
		_wire_unsafe = RegEx.new()
		# A \\v escape is an odd run of backslashes then v; an escaped
		# backslash before a v (a Windows path) is not one.
		_wire_unsafe.compile("[\\x01-\\x1f]|(?<!\\\\)(?:\\\\\\\\)*\\\\v")
	if not (0 in bytes) and _wire_unsafe.search(body) == null:
		return body
	var escaped := PoolByteArray()
	var i := 0
	while i < bytes.size():
		var byte = bytes[i]
		if byte < 0x20:
			escaped.append_array(("\\u%04x" % byte).to_utf8())
		elif byte == 0x5C and i + 1 < bytes.size():
			# An escape is two bytes; only the vertical tab's needs rewriting.
			if bytes[i + 1] == 0x76:
				escaped.append_array("\\u000b".to_utf8())
			else:
				escaped.append(byte)
				escaped.append(bytes[i + 1])
			i += 1
		else:
			escaped.append(byte)
		i += 1
	return escaped.get_string_from_utf8()

func _has_non_finite(body : String) -> bool:
	for token in ["inf", "nan"]:
		var at = body.find(token)
		while at != -1:
			if at + 3 < body.length():
				var next = body[at + 3]
				if next == "," or next == "]" or next == "}":
					return true
			at = body.find(token, at + 3)
	return false

# `value` with every non-finite float replaced by null.
func _finite(value):
	match typeof(value):
		TYPE_REAL:
			return null if is_inf(value) or is_nan(value) else value
		TYPE_DICTIONARY:
			var out := {}
			for key in value:
				out[key] = _finite(value[key])
			return out
		TYPE_ARRAY, TYPE_REAL_ARRAY:
			var items := []
			for item in value:
				items.append(_finite(item))
			return items
	return value

func _send(c : Dictionary, resp : Dictionary):
	var body = _wire_json(resp)
	# Pool arrays are copy-on-write values in GDScript: c["out"].append_array()
	# would append to a temporary and drop the response on the floor. Read,
	# modify, write back.
	var out = c["out"]
	out.append_array((body + "\n").to_utf8())
	c["out"] = out
	_flush(c)

const MAP_WEAR_NAMES = ["none", "dust", "grime", "noise", "scratched"]
const MAP_WEAR_TEXTURES = ["", "res://textures/wear/dust.png", "res://textures/wear/grime.png",
	"res://textures/wear/noise.png", "res://textures/wear/scratched.png"]
const MAP_GRID_NAMES = ["dashes", "dotted", "narrow_line", "thick_line"]
const MAP_GRID_TEXTURES = ["res://textures/grid/dashes.png", "res://textures/grid/dotted_line.png",
	"res://textures/grid/narrow_line.png", "res://textures/grid/thick_line.png"]

func _record_and_dispatch(req : Dictionary) -> Dictionary:
	var cmd = req.get("cmd", "")
	_current_session = str(req.get("session", ""))

	# A refused command changes nothing, so take no snapshots for it: the cave
	# snapshot borrows CaveBrush, which a refusal then left alone.
	if _edit_refusal(cmd) != null:
		return _safe_dispatch(req)
	# The snapshots below read `id` before any handler can check it.
	if req.has("id") and not (typeof(req["id"]) in [TYPE_INT, TYPE_REAL]):
		return _err("'id' must be an element id number; got " + str(req["id"]))

	var pre = null
	if cmd == "set_map_style":
		pre = _map_style_snapshot()
	# A node another request is moving into or out of the map this frame has
	# no parent, and reading it logged `Parameter "ptr" is null` twice; its
	# handler refuses it, so there is nothing to snapshot.
	if cmd in TRANSFORM_CMDS and req.has("id"):
		var node = Global.World.GetNodeByID(int(req["id"]))
		if node != null and _tree_pending_error([node]) == "":
			pre = _snapshot(node)

	var pre_many = null
	if cmd == "move_elements" and typeof(req.get("ids")) == TYPE_ARRAY:
		pre_many = {}
		for raw_id in req["ids"]:
			if typeof(raw_id) != TYPE_INT and typeof(raw_id) != TYPE_REAL:
				continue
			var many_node = Global.World.GetNodeByID(int(raw_id))
			if many_node != null and _tree_pending_error([many_node]) == "":
				pre_many[int(raw_id)] = _snapshot(many_node)

	# build_room paints terrain when its floor is terrain, so it changes the
	# splat as well as creating nodes; capture both or its undo is half an undo.
	var terrain_before = null
	var terrain_before2 = null
	var slots_before = null
	if cmd in TERRAIN_CMDS or (cmd == "build_room" and str(req.get("floor", "")) == "terrain"):
		var lvl = Global.World.GetCurrentLevel()
		if lvl != null:
			terrain_before = lvl.Terrain.CloneSplatImage()

			terrain_before2 = _clone_splat2(lvl)

			slots_before = _terrain_slots(lvl)

	var assign_mark = -1
	if _composite_cmd(cmd, req):
		assign_mark = _assign_seq

	var cave_before = null
	if cmd in CAVE_CMDS:
		cave_before = _cave_snapshot()
		if cave_before == null: return _err("cave bitmaps unavailable or sizes do not match")

	# Resolve the node and its parent before dispatch: afterwards it is out of
	# the tree and GetNodeByID can no longer find it.
	var deleted_node = null
	var deleted_parent = null
	if cmd in DELETE_CMDS and req.has("id"):
		deleted_node = Global.World.GetNodeByID(int(req["id"]))
		if deleted_node != null:
			deleted_parent = deleted_node.get_parent()

	var deleted_many = null
	if cmd == "delete_elements" and typeof(req.get("ids")) == TYPE_ARRAY:
		deleted_many = []
		var recorded := {}
		for raw_delete_id in req["ids"]:
			if not (typeof(raw_delete_id) in [TYPE_INT, TYPE_REAL]):
				continue
			var delete_id = int(raw_delete_id)
			if recorded.has(delete_id):
				continue
			var doomed = Global.World.GetNodeByID(delete_id)
			if doomed != null:
				recorded[delete_id] = true
				deleted_many.append({ "id": delete_id, "node": doomed,
					"parent": doomed.get_parent() })

	# The Unofficial Patch claims walls and texts it has not seen on its next
	# tick; see _patch_adopt_wall. Walls the bridge adds, directly or through a
	# deferred re-attach on undo, are the ones missing from this list afterwards.
	var patch_walls_before = null
	var patch_groups_touched = 0
	if not (cmd in SAFE_DURING_SAVE) and _patch_verified():
		patch_walls_before = _patch_wall_ids()
		# 1: a group member is the target; 2: undo, redo or a save may have
		# changed or renamed members, so only if the map has groups at all.
		if _patch_touches_group(req):
			patch_groups_touched = 1
		elif cmd in ["undo", "redo", "save_map"]:
			patch_groups_touched = 2

	var result = _safe_dispatch(req)

	if patch_walls_before != null:
		# Now for what was added directly, and next frame for deferred attaches:
		# the patch polls on a timer that may fire before the deferred call.
		_patch_after_edit(patch_walls_before)
		# Not after open_map: next frame the world is being replaced.
		if cmd != "open_map":
			call_deferred("_patch_after_edit", patch_walls_before, patch_groups_touched)

	if typeof(result) == TYPE_DICTIONARY and result.get("ok", false) \
			and cmd in CREATE_CMDS and typeof(result.get("result")) == TYPE_DICTIONARY \
			and result["result"].has("id"):
		if Global.World.GetNodeByID(int(result["result"]["id"])) == null:
			return _err(("%s reported id %d, but no node has that id — the " +
				"handler returned something other than what it created. This " +
				"is a bug in the bridge, not in your request.")
				% [str(cmd), int(result["result"]["id"])])

	if typeof(result) == TYPE_DICTIONARY and result.get("ok", false):
		var op = _build_op(cmd, req, result, pre, terrain_before, cave_before,
			deleted_node, deleted_parent, pre_many, assign_mark, slots_before,
			terrain_before2, deleted_many)
		var changes_map = not (cmd in SAFE_DURING_SAVE) and not (cmd in CHECKPOINT_CMDS) \
				and not (cmd in MAP_UNCHANGED_CMDS) \
				and not (cmd == "generator_options" and not req.has("value"))
		# An undo or redo with nothing to do, or one whose step was dropped,
		# changed nothing, and must not make open_map ask about unsaved work.
		var moved = cmd != "undo" and cmd != "redo" \
				or (typeof(result.get("result")) == TYPE_DICTIONARY \
				and (result["result"].get("undone", false) or result["result"].get("redone", false)))
		if (changes_map and moved) or cmd == "rollback_checkpoint":
			_unsaved_edits += 1
			_unsaved_sessions[_current_session] = true
		if op != null:
			_push_undo(op)
		elif changes_map and not (cmd in ["undo", "redo"]) and not (cmd in SELF_RECORDING_CMDS):
			_note_unrecorded(str(cmd))
			# Say so in the reply: the next undo reverses an OLDER step, which
			# a caller who believed this edit was recorded would not expect.
			if typeof(result.get("result")) == TYPE_DICTIONARY:
				result["result"]["undoable"] = false
		_checkpoint_warning(result)

		if changes_map and not (cmd in ["undo", "redo"]):
			_discard_redo()

	if typeof(result) == TYPE_DICTIONARY and result.get("ok", false) \
			and not (cmd in SAFE_DURING_SAVE) and _save_stale_path != "" \
			and typeof(result.get("result")) == TYPE_DICTIONARY:
		result["result"]["save_warning"] = ("The last save (%s) started and " +
			"never finished, so Dungeondraft may be refusing to save at all and " +
			"this edit may exist only in memory. Call save_map: if it reports " +
			"that no save started, stop and tell the user — only a restart " +
			"recovers, and it discards unsaved work.") % _save_stale_path
	return result

# A command that makes several nodes, recorded as one grouped op of everything
# assigned an id while it ran. A placement with a light and a batch of lights
# are single-node creates otherwise, whose op would undo only the first node.
func _composite_cmd(cmd, req : Dictionary) -> bool:
	if cmd in COMPOSITE_CMDS:
		return true
	if cmd == "place_object" and req.get("light", null) != null:
		return true
	return cmd == "add_light" and req.has("lights")

# Returns an undo op for a recordable command, or null. Ops are reversed by
# _apply_op (undo=true) and re-applied (undo=false).
func _build_op(cmd, req, result, pre, terrain_before, cave_before = null,
		deleted_node = null, deleted_parent = null, pre_many = null,
		assign_mark : int = -1, slots_before = null, terrain_before2 = null,
		deleted_many = null):
	if cmd in CREATE_CMDS and assign_mark < 0:
		var id = result["result"].get("id", -1)
		if id != null and int(id) >= 0:
			var node = Global.World.GetNodeByID(int(id))
			if node != null:
				return { "kind": "create", "node": node, "parent": node.get_parent(), "id": int(id) }
	elif cmd == "delete_elements":
		if deleted_many != null and not deleted_many.empty():
			return { "kind": "delete_many", "entries": deleted_many }
	elif cmd in DELETE_CMDS:
		if deleted_node != null:
			return { "kind": "delete", "node": deleted_node, "parent": deleted_parent,
				"id": int(req["id"]) }
	elif cmd == "set_map_style" and pre != null:
		var after = _map_style_snapshot()
		if after != null and pre != after:
			return { "kind": "map_style", "before": pre, "after": after }
	elif cmd in TRANSFORM_CMDS and pre != null:
		var node = Global.World.GetNodeByID(int(req["id"]))
		if node != null:
			return { "kind": "transform", "id": int(req["id"]), "old": pre, "new": _snapshot(node) }
	elif cmd in TERRAIN_CMDS and terrain_before != null:
		var lvl = Global.World.GetCurrentLevel()
		if lvl != null:

			return { "kind": "terrain", "level": int(lvl.ID), "before": terrain_before,
				"after": lvl.Terrain.CloneSplatImage(),
				"before2": terrain_before2, "after2": _clone_splat2(lvl),
				"slots_before": slots_before, "slots_after": _terrain_slots(lvl) }
	elif cmd == "set_soft_shadow" and _soft_shadow_op != null:
		var shadow_op = _soft_shadow_op
		_soft_shadow_op = null
		return shadow_op
	elif cmd == "set_animated_door" and _animated_door_op != null:
		var door_op = _animated_door_op
		_animated_door_op = null
		return door_op
	elif cmd == "paint_material" and _material_before != null:
		var before = _material_before
		_material_before = null
		var mesh = _material_mesh(before)
		if mesh != null:
			var after = _material_snapshot(Global.World.GetCurrentLevel(), mesh,
				int(before["layer"]), before["texture"], bool(before["smooth"]))
			if after != null:
				return { "kind": "material", "before": before, "after": after }
	elif cmd in CAVE_CMDS and cave_before != null:
		if cmd == "set_cave_entrance" and result["result"].get("changed_cells", 0) == 0: return null
		var after = _cave_snapshot()
		if after != null:
			var cave_lvl = Global.World.GetCurrentLevel()
			return { "kind": "cave", "level": (int(cave_lvl.ID) if cave_lvl != null else -1),
				"before": cave_before, "after": after }
	elif assign_mark >= 0:

		var entries := []

		for made_id in _assigned_since(assign_mark, ASSIGN_LOG_MAX):
			var made = Global.World.GetNodeByID(int(made_id))
			if made != null:
				entries.append({ "id": int(made_id), "node": made, "parent": made.get_parent() })
		var group := { "kind": "group", "cmd": cmd, "entries": entries }
		if terrain_before != null:
			var glvl = Global.World.GetCurrentLevel()
			if glvl != null:
				group["level"] = int(glvl.ID)
				group["terrain_before"] = terrain_before
				group["terrain_after"] = glvl.Terrain.CloneSplatImage()
				group["terrain_before2"] = terrain_before2
				group["terrain_after2"] = _clone_splat2(glvl)
				group["slots_before"] = slots_before
				group["slots_after"] = _terrain_slots(glvl)
		if entries.empty() and not group.has("terrain_before"):
			return null
		return group
	elif cmd == "move_elements" and pre_many != null:
		var entries := []
		for mid in result["result"].get("moved", []):
			var moved_node = Global.World.GetNodeByID(int(mid))
			if moved_node != null and pre_many.has(int(mid)):
				entries.append({ "id": int(mid), "old": pre_many[int(mid)],
					"new": _snapshot(moved_node) })
		if not entries.empty():
			return { "kind": "transform_many", "entries": entries }
	return null

# Why undo/redo must leave this op in history untouched, or "".
func _history_refusal(op, undoing : bool) -> String:
	# First: the other checks read the node's tree state, which is stale here.
	var blocked = _tree_pending_error(_op_nodes(op))
	if blocked == "": blocked = _wall_merge_history_error(op, undoing)
	if blocked == "": blocked = _cave_history_error(op)
	if blocked == "": blocked = _material_history_error(op)
	if blocked == "": blocked = _terrain_history_error(op)
	if blocked == "": blocked = _splat2_history_error(op, undoing)
	if blocked == "": blocked = _prop_detach_history_error(op, undoing)
	return blocked

func _do_undo() -> Dictionary:
	if _undo_stack.empty():
		return _ok({ "undone": false, "reason": "nothing to undo" })
	var blocked = _history_refusal(_undo_stack.back(), true)
	if blocked != "": return _err(blocked)
	var gone = _op_gone_reason(_undo_stack.back(), true)
	var op = _undo_stack.pop_back()
	if gone != "":
		_release_op(op, true)
		return _ok({ "undone": false, "skipped": op["kind"], "reason": gone + _SKIPPED,
			"undo_depth": _undo_stack.size() })
	_apply_op(op, true)
	_redo_stack.append(op)
	return _ok({ "undone": true, "kind": op["kind"], "undo_depth": _undo_stack.size() })

func _do_redo() -> Dictionary:
	if _redo_stack.empty():
		return _ok({ "redone": false, "reason": "nothing to redo" })
	var blocked = _history_refusal(_redo_stack.back(), false)
	if blocked != "": return _err(blocked)
	var gone = _op_gone_reason(_redo_stack.back(), false)
	var op = _redo_stack.pop_back()
	if gone != "":
		_release_op(op, false)
		return _ok({ "redone": false, "skipped": op["kind"], "reason": gone + _SKIPPED,
			"redo_depth": _redo_stack.size() })
	_apply_op(op, false)
	_push_undo(op)
	return _ok({ "redone": true, "kind": op["kind"], "redo_depth": _redo_stack.size() })

const _SKIPPED := "; the step was dropped from history and nothing changed"

# Why an op can no longer change the map, or "" when it can. Its element may
# have been freed outside history (Dungeondraft's own Delete, a replaced
# level), and applying it then answered success for an edit that did nothing.
func _op_gone_reason(op, undoing : bool) -> String:
	var kind = str(op.get("kind", ""))
	if kind in ["create", "delete", "group", "delete_many"]:
		if kind == "group" and op.has("terrain_before"):
			return ""
		var attaching = (kind in ["delete", "delete_many"]) == undoing
		for entry in (op.get("entries", []) if kind in ["group", "delete_many"] else [op]):
			var node = entry.get("node")
			if not is_instance_valid(node):
				continue
			# Taking out needs the node still on the map under its id; Dungeondraft's
			# own Delete unregisters it and may keep it alive for its own undo.
			if (attaching and is_instance_valid(entry.get("parent"))) \
					or (not attaching and Global.World.GetNodeByID(int(entry["id"])) == node):
				return ""
		return "the element this step changed no longer exists"
	if kind in ["transform", "transform_many", "soft_shadow"]:
		for entry in op.get("entries", [op]):
			if Global.World.GetNodeByID(int(entry["id"])) != null:
				return ""
		return "the element this step changed no longer exists"
	if kind == "animated_door":
		var c = _animated_doors_controller()
		if c == null or c.generation != op["generation"]:
			return "Animated Doors has reloaded its doors since this step"
	return ""

# Refuse before popping history, as for caves: a terrain snapshot from
# before a resize, or from a deleted level, restores nothing.
func _terrain_history_error(op) -> String:
	var img = op.get("before") if op.get("kind") == "terrain" else op.get("terrain_before")
	if not (img is Image):
		return ""
	var level = _level_for_history(int(op.get("level", -1)))
	if level == null or level.Terrain == null:
		return "the level this terrain edit was made on no longer exists"
	var current = level.Terrain.CloneSplatImage()
	if current != null and current.get_size() != img.get_size():
		return "the map was resized after this terrain edit; refusing undo/redo"
	return ""

# A step that would put back slots 4-7 on a level whose extra slots were
# turned off since: restoring only slots 0-3 would be half the step.
func _splat2_history_error(op, undoing : bool) -> String:
	var prefix = "" if op.get("kind") == "terrain" else "terrain_"
	var key = prefix + ("before2" if undoing else "after2")
	if op.get(key) == null:
		return ""
	var level = _level_for_history(int(op.get("level", -1)))
	if level == null or level.Terrain == null or _splat2_ok(level.Terrain):
		return ""
	return "this terrain edit used slots 4-7, which this level no longer has; refusing undo/redo"

func _release_op(op, applied : bool = true):
	if typeof(op) != TYPE_DICTIONARY:
		return
	# A node still waiting for its deferred removal has a parent for now; decide
	# once the tree change has run, or the node is never freed.
	if _tree_pending_error(_op_nodes(op)) != "":
		call_deferred("_release_op", op, applied)
		return
	if op.get("kind") == "wall_merge":
		var absorbed = op.get("absorbed")
		if is_instance_valid(absorbed) and absorbed.get_parent() == null and not _held_by_wall_merge(absorbed, op):
			absorbed.queue_free()
		return
	if not (op.get("kind") in (["delete", "delete_many"] if applied else ["create", "group"])):
		return
	if op.get("kind") in ["group", "delete_many"]:
		for entry in op.get("entries", []):
			var held = entry.get("node")
			if is_instance_valid(held) and held.get_parent() == null and not _held_by_wall_merge(held, op):
				held.queue_free()
		return
	var node = op.get("node")
	if is_instance_valid(node) and node.get_parent() == null and not _held_by_wall_merge(node, op):
		node.queue_free()

func _push_undo(op):
	# A redo returns an op to the top of the stack, so it keeps its serial:
	# renumbering made rollback undo work from before its checkpoint.
	if not op.has("serial"):
		_op_serial += 1
		op["serial"] = _op_serial
	# A redo re-pushes the original op, which keeps the session that made it.
	if not op.has("session"):
		op["session"] = _current_session
	_undo_stack.append(op)
	while _undo_stack.size() > MAX_UNDO_OPS:
		var evicted = _undo_stack.pop_front()
		_lost_serial = int(max(_lost_serial, int(evicted.get("serial", 0))))
		_release_op(evicted)
	_trim_snapshot_ops()

# Drop the oldest image-holding ops once their snapshots pass the budget. Undo
# still steps back through the rest in order; it just cannot reach terrain or
# cave edits older than that.
func _holds_snapshot(op) -> bool:
	return typeof(op) == TYPE_DICTIONARY and (op.get("kind") in ["terrain", "cave", "material"] \
		or (op.get("kind") == "group" and op.has("terrain_before")))

func _image_bytes(value) -> int:
	if value is Image:
		return value.get_width() * value.get_height() * 4
	if value is BitMap:
		var size = value.get_size()
		return int(size.x * size.y / 8) + 1
	return 0

func _snapshot_bytes(op) -> int:
	var total := 0
	for key in ["before", "after", "before2", "after2", "terrain_before", "terrain_before2",
			"terrain_after", "terrain_after2"]:
		total += _image_bytes(op.get(key))
	for key in ["before", "after"]:
		var held = op.get(key)
		if typeof(held) == TYPE_DICTIONARY:
			total += _image_bytes(held.get("floor")) + _image_bytes(held.get("entrances"))
			total += _image_bytes(held.get("bitmap"))
	return total

func _snapshot_op_count() -> int:
	var n := 0
	for op in _undo_stack:
		if _holds_snapshot(op): n += 1
	return n

func _snapshot_total_bytes() -> int:
	var total := 0
	for op in _undo_stack:
		if _holds_snapshot(op): total += _snapshot_bytes(op)
	return total

func _trim_snapshot_ops() -> void:
	var held := 0
	var i := _undo_stack.size() - 1
	while i >= 0:
		var op = _undo_stack[i]
		if _holds_snapshot(op):
			held += _snapshot_bytes(op)
			if held > SNAPSHOT_BUDGET_BYTES:
				_lost_serial = int(max(_lost_serial, int(op.get("serial", 0))))
				_release_op(op)
				_undo_stack.remove(i)
		i -= 1

func _discard_redo():
	# The oldest is on top. Undone after a checkpoint that it preceded, it
	# takes that checkpoint's map with it.
	if not _redo_stack.empty():
		for cp in _checkpoints.values():
			if int(_redo_stack.back().get("serial", 0)) <= int(cp["after"]):
				cp["lost"] = true
	for op in _redo_stack:
		_release_op(op, false)
	_redo_stack = []

func _apply_op(op, undo : bool):
	match op["kind"]:
		"create":
			if undo:
				_detach_node(op["node"], int(op["id"]))
			else:
				_attach_node(op["node"], op["parent"], int(op["id"]))
		"delete":
			if undo:
				_attach_node(op["node"], op["parent"], int(op["id"]))
			else:
				_detach_node(op["node"], int(op["id"]))
		"transform":
			_apply_props(Global.World.GetNodeByID(int(op["id"])), op["old"] if undo else op["new"])
		"soft_shadow":
			for entry in op["entries"]:
				var shadowed = Global.World.GetNodeByID(int(entry["id"]))
				var shadow_module = _soft_shadows_module(str(entry["ref"]))
				if shadowed != null and shadow_module != null:
					_soft_shadow_apply(shadowed, shadow_module, entry["before"] if undo else entry["after"])
		"animated_door":
			_animated_door_replay(op, undo)
		"wall_merge":
			_apply_wall_merge(op, undo)
		"transform_many":
			for entry in op["entries"]:
				_apply_props(Global.World.GetNodeByID(int(entry["id"])),
					entry["old"] if undo else entry["new"])
		"map_style":
			_restore_map_style(op["before"] if undo else op["after"])
		"terrain":
			_restore_terrain_slots(op.get("slots_before") if undo else op.get("slots_after"),
				int(op.get("level", -1)))
			_restore_splat(op["before"] if undo else op["after"],
				op.get("before2") if undo else op.get("after2"), int(op.get("level", -1)))
		"delete_many":
			# Mirror of "group": the delete already happened, so undo puts them
			# back and redo takes them out again, children-first on the way out.
			if undo:
				for restored in op["entries"]:
					_attach_node(restored["node"], restored["parent"], int(restored["id"]))
			else:
				var gone := op["entries"].size() - 1
				while gone >= 0:
					var redone_delete = op["entries"][gone]
					_detach_node(redone_delete["node"], int(redone_delete["id"]))
					gone -= 1
		"group":
			if undo:
				# Reverse order: a composite's later nodes may sit inside earlier ones.
				var back := op["entries"].size() - 1
				while back >= 0:
					var undone = op["entries"][back]
					_detach_node(undone["node"], int(undone["id"]))
					back -= 1
				if op.has("terrain_before"):
					_restore_terrain_slots(op.get("slots_before"), int(op.get("level", -1)))
					_restore_splat(op["terrain_before"], op.get("terrain_before2"),
						int(op.get("level", -1)))
			else:
				for redone in op["entries"]:
					_attach_node(redone["node"], redone["parent"], int(redone["id"]))
				if op.has("terrain_after"):
					_restore_terrain_slots(op.get("slots_after"), int(op.get("level", -1)))
					_restore_splat(op["terrain_after"], op.get("terrain_after2"),
						int(op.get("level", -1)))
		"cave":
			_restore_cave(op["before"] if undo else op["after"], int(op.get("level", -1)))
		"material":
			_restore_material(op["before"] if undo else op["after"])

func _detach_node(node, id : int):

	if _select_tool_enabled and Global.Editor.Tools.has("SelectTool"):
		var stool = Global.Editor.Tools["SelectTool"]
		if stool.has_method("DeselectAll"):
			stool.DeselectAll()

	if is_instance_valid(node) and node.get_parent() != null:
		# Props release their texture on leaving the tree. Keep the resource and
		# appearance with the detached node so undo/redo can restore them.
		if node is Node2D and Global.Editor.Tools["SelectTool"].GetSelectableType(node) == 4:
			if node.has_method("Save") and node.has_method("Load"):
				node.set_meta("mcp_detached_prop", node.Save(false))
				node.set_meta("mcp_detached_appearance", _snapshot(node))
				node.set_meta("mcp_detached_renderers", _prop_renderers(node))
		node.get_parent().call_deferred("remove_child", node)
		if node.has_meta("mcp_detached_renderers"):
			call_deferred("_release_detached_prop_renderers", node)
		_note_tree_pending(node)
	if Global.World.HasNodeID(id):
		Global.World.RemoveNodeID(id)

func _attach_node(node, parent, id : int, refresh : bool = true):
	if not is_instance_valid(node):
		return
	# Deferred for the same reason as _detach_node: add_child is refused while
	# the parent is mid-setup, and the failure is not graceful.
	if node.get_parent() == null:
		# The level it belonged to was deleted or replaced: registering the id
		# would leave an element on no level that resolves and never saves.
		if not is_instance_valid(parent):
			return

		if parent.has_method("InsertPortal") and node.get("WallDistance") != null:
			parent.InsertPortal(node, true)
			_note_tree_pending(node)
			Global.World.SetNodeID(node, id)
			return
		parent.call_deferred("add_child", node)
		if node.has_meta("mcp_detached_prop"):
			call_deferred("_restore_detached_prop", node, id)

		if parent.has_method("AddToSearchTable"):
			parent.call_deferred("AddToSearchTable", node, false)
		_note_tree_pending(node)
	Global.World.SetNodeID(node, id)
	if refresh and node.has_method("RemakeLines"):
		node.RemakeLines()

# Deferred calls run in the order they were queued, so this one runs after the
# tree change queued just before it.
func _note_tree_pending(node) -> void:
	var key = node.get_instance_id()
	_tree_pending[key] = true
	call_deferred("_tree_settled", key)

func _tree_settled(key : int) -> void:
	_tree_pending.erase(key)

func _tree_pending_error(nodes : Array) -> String:
	if _tree_pending.empty():
		return ""
	for node in nodes:
		if is_instance_valid(node) and _tree_pending.has(node.get_instance_id()):
			return ("another request moved this element into or out of the map a moment "
				+ "ago and that has not finished; nothing was changed. Try again.")
	return ""

func _prop_detach_error(node) -> String:
	if not is_instance_valid(node) or not (node is Node2D): return ""
	if Global.Editor.Tools["SelectTool"].GetSelectableType(node) != 4: return ""
	if not node.has_method("Save") or not node.has_method("Load"):
		return "cannot safely detach this object: native save/load is unavailable. No changes were made."
	var renderers = _prop_renderers(node)
	if renderers.size() != 2:
		return "cannot safely identify this object's renderers for undo. No changes were made."
	for renderer in renderers:
		if not is_instance_valid(renderer) or not (renderer is Sprite) or renderer.get_parent() != node:
			return "cannot safely identify this object's renderers for undo. No changes were made."
	return ""

func _prop_detach_history_error(op, undoing : bool) -> String:
	var kind = str(op.get("kind", ""))
	if (kind == "create" and undoing) or (kind == "delete" and not undoing):
		return _prop_detach_error(op["node"])
	if (kind == "group" and undoing) or (kind == "delete_many" and not undoing):
		for entry in op["entries"]:
			var blocked = _prop_detach_error(entry["node"])
			if blocked != "": return blocked
	return ""

func _prop_renderers(node) -> Array:
	# Prop creates fresh main/shadow sprites on every tree entry, but leaves
	# the previous pair behind on exit. Identify the private shadow through
	# its public visibility setter, without relying on child order or names.
	var main = node.get("Sprite")
	var before = {}
	for child in node.get_children():
		if child is Sprite: before[child] = child.visible
	var had_shadow = bool(node.get("HasShadow"))
	node.set("HasShadow", not had_shadow)
	var changed = []
	for child in before:
		if child.visible != before[child]: changed.append(child)
	node.set("HasShadow", had_shadow)
	if changed.size() != 1 or changed[0] == main or main == null:
		return []
	return [main, changed[0]]

func _release_detached_prop_renderers(node):
	if not is_instance_valid(node) or node.get_parent() != null: return
	for renderer in node.get_meta("mcp_detached_renderers"):
		if is_instance_valid(renderer) and renderer.get_parent() == node:
			node.remove_child(renderer)
			renderer.free()
	node.remove_meta("mcp_detached_renderers")

func _restore_detached_prop(node, id : int):
	if not is_instance_valid(node) or not node.is_inside_tree():
		return
	if not node.has_meta("mcp_detached_prop") or not node.has_method("Load"):
		return
	# The native loader restores both the asset reference and baked custom color.
	node.Load(node.get_meta("mcp_detached_prop"))
	# Load allocates a fresh registry ID even when restoring an existing node.
	var loaded_id = _node_id_or(node, -1)
	if loaded_id != id and Global.World.HasNodeID(loaded_id):
		Global.World.RemoveNodeID(loaded_id)
	Global.World.SetNodeID(node, id)
	node.set_meta("node_id", id)
	_apply_props(node, node.get_meta("mcp_detached_appearance"))
	node.remove_meta("mcp_detached_prop")
	node.remove_meta("mcp_detached_appearance")

func _apply_props(node, snap):
	if node == null or snap == null:
		return
	if snap.get("position") != null:
		node.position = snap["position"]
	if snap.get("rotation") != null:
		node.rotation = snap["rotation"]
	if snap.get("scale") != null:
		node.scale = snap["scale"]
	if snap.get("transform") != null:
		node.transform = snap["transform"]
		_patch_write_shear(node)
	if snap.get("z_index") != null:
		node.z_index = int(snap["z_index"])
	if snap.get("rect_position") != null:
		node.set("rect_position", snap["rect_position"])
	if snap.has("portal_direction"): node.Direction = snap["portal_direction"]
	if snap.has("wall_points"):
		var moves := []
		for entry in snap["wall_portals"]:
			var portal = Global.World.GetNodeByID(int(entry["id"]))
			if portal != null:
				moves.append({ "node": portal, "position": entry["position"],
					"direction": entry["direction"], "rotation": entry["rotation"] })
		_set_wall_geometry(node, PoolVector2Array(snap["wall_points"]), moves)
	if snap.get("block_light") != null:
		# Through the same helper, so undo goes through the occluder lifecycle
		# rather than setting a property the occluders then contradict.
		_apply_block_light(node, bool(snap["block_light"]))
	if snap.get("shadow") != null:
		node.set("HasShadow", snap["shadow"])
	if snap.get("color") != null:

		_set_node_color(node, snap["color"])
	if snap.get("modulate") != null:
		# Same best-effort rationale as the colour restore above.
		_set_node_modulate(node, snap["modulate"])
	if snap.get("light") != null:
		node.color = snap["light"]["color"]
		node.energy = snap["light"]["energy"]
		node.texture_scale = snap["light"]["range"]
		node.shadow_enabled = snap["light"]["shadows"]
	if snap.get("text") != null:
		# Every text snapshot carries these, so a plain move's undo arrives
		# here too: repaint (through TextTool) only when something differs.
		var want = snap["text"]
		if _text_differs(node, want):
			node.text = want["text"]
			_paint_text(node, int(want["size"]), want["color"], str(want["font"]))

func _text_differs(node, want) -> bool:
	return node.text != want["text"] or int(node.fontSize) != int(want["size"]) \
		or node.fontColor != want["color"] or str(node.fontName) != str(want["font"])

func _generate_dungeon(req : Dictionary) -> Dictionary:
	if not Global.Editor.Tools.has("Generator"):
		return _err("this build exposes no Generator tool")
	var gen = Global.Editor.Tools["Generator"]
	if not gen.has_method("Generate"):
		return _err("Generator exposes no Generate on this Dungeondraft build")

	var design = str(req.get("design", ""))
	var switched = ""
	if design != "":
		if not (design in ["Dungeon", "Cave"]):
			return _err("'design' must be \"Dungeon\" or \"Cave\", got: " + design)
		switched = _set_wizard_design(design)
		if switched != "":
			return _err(switched)

	var before = _generated_counts()
	# Enable FIRST, then set the pickers: Enable() resets the wizard panel, so
	# anything chosen before it is discarded. The sliders are unaffected — they
	# survive and take effect — which is why only the texture pickers need this.
	var mark := _assign_mark()
	_clear_selection()
	var gen_active := _enable_tool("Generator", gen)
	var applied := {}
	if req.has("wall"):
		applied["wall"] = _apply_picker("Wall", int(req["wall"]), gen)
	if req.has("floor"):
		applied["floor"] = _apply_picker("Floor", int(req["floor"]), gen)
	gen.Generate()
	_release_tool(gen, gen_active)
	var after = _generated_counts()
	# A generated dungeon is thousands of nodes; report a capped sample plus the
	# marker, so a caller who wants them all can page with get_recent_nodes.
	var created := _assigned_since(mark, 200)
	return _ok({ "design": _current_wizard_design(), "before": before,
		"after": after, "applied": applied,
		"ids": created, "ids_since": mark, "ids_truncated": created.size() >= 200,
		"history_cleared": _forget_history(),
		"note": "replaces the level's layout and clears undo history; run it " +
			"on an empty map before placing anything by hand" })

func _apply_picker(name : String, idx : int, gen) -> String:
	var rows = _wizard_rows()
	if not rows.has(name):

		for k in rows.keys():
			if str(k).to_lower() == name.to_lower():
				name = k
				break
	if not rows.has(name):

		return ("no '" + name + "' picker available for the " +
			_current_wizard_design() + " design; available: " + str(rows.keys()))
	var control = rows[name]
	if not (control is ItemList):
		return "'" + name + "' is not a texture picker"
	var count = control.get_item_count()
	if idx < 0 or idx >= count:
		return "index %d out of range (0-%d)" % [idx, count - 1]
	control.select(idx)
	control.emit_signal("item_selected", idx)
	var meta = control.get_item_metadata(idx)
	if gen == null:
		return "selected %d (no Generator to apply it to)" % idx
	if typeof(meta) == TYPE_STRING and str(meta) != "":
		var category = "Walls" if name == "Wall" else "Terrain"
		var tex = _asset_tex(category, str(meta))
		if tex == null:
			tex = load(str(meta))
		if tex != null and gen.has_method("ChangeTexture"):
			gen.ChangeTexture(tex)
			return str(meta)
	if gen.has_method("ChangeTileset"):
		gen.ChangeTileset(idx)
		return "tileset %d" % idx
	return "selected %d, no setter available" % idx

# Press the Map Wizard's Dungeon/Cave radio. Returns "" on success or an error
# string. Matched on the button's visible text, which is stable; the node names
# are autogenerated and are not.
func _set_wizard_design(design : String) -> String:
	var box = _wizard_design_box(design)
	if box == null:
		return "could not find a '" + design + "' option in the Map Wizard panel"
	if not box.has_method("set_pressed"):
		return "the '" + design + "' option is not a pressable control"
	box.set_pressed(true)

	box.emit_signal("toggled", true)
	box.emit_signal("pressed")
	if Global.Editor.Tools.has("Generator"):
		var gen = Global.Editor.Tools["Generator"]
		if gen.has_method("OnDesignChange"):
			gen.OnDesignChange(design)
	if not box.pressed:
		return "pressing '" + design + "' did not take"
	return ""

func _generator_options(req : Dictionary) -> Dictionary:
	var panel = Global.Editor.get("MapWizardPanel")
	if panel == null:
		return _err("no MapWizardPanel on this build")
	var gen = null
	if Global.Editor.Tools.has("Generator"):
		gen = Global.Editor.Tools["Generator"]
	var rows = _wizard_rows()

	if req.has("name"):
		var name = str(req["name"])
		if not rows.has(name):
			return _err("no '%s' dial in the Map Wizard; available: %s" % [name, str(rows.keys())])
		if not req.has("value"):
			return _err("'value' is required when setting a dial")
		var control = rows[name]

		if control is ItemList:
			return _err(("'%s' cannot be set on its own: Generator.Enable() " +
				"resets the wizard panel and discards it. Pass floor= or wall= " +
				"to generate_dungeon, which applies the choice after enabling " +
				"the tool.") % name)

		var v = float(req["value"])
		var lo = float(control.min_value)
		var hi = float(control.max_value)
		if v < lo or v > hi:
			return _err("'%s' must be between %s and %s" % [name, str(lo), str(hi)])
		control.set_value(v)
		# value_changed is what the wizard listens to, and set_value does emit it.
		return _ok({ "name": name, "kind": "number", "value": control.value,
			"min": lo, "max": hi })

	var out := {}
	for name in rows.keys():
		var c = rows[name]
		if c is ItemList:
			var sel = -1
			var picked = c.get_selected_items()
			if picked.size() > 0:
				sel = picked[0]
			out[name] = { "kind": "list", "selected": sel,
				"count": c.get_item_count() }
		else:
			out[name] = { "kind": "number", "value": c.value, "min": c.min_value,
				"max": c.max_value, "step": c.step }
	return _ok({ "design": _current_wizard_design(), "dials": out })

# label text -> the Range control that follows it.
func _wizard_rows() -> Dictionary:
	var out := {}
	var panel = Global.Editor.get("MapWizardPanel")
	if panel == null:
		return out
	var align = null
	for child in panel.get_children():
		if child.get_child_count() > 0:
			align = child
			break
	if align == null:
		return out
	_collect_rows(align, out)
	return out

func _collect_rows(node, out : Dictionary) -> void:
	var pending = ""
	for child in node.get_children():
		if child is Label:
			# Stored as written but matched case-insensitively downstream; see
			# _wizard_design_box for why casing is not stable across versions.
			pending = str(child.get_text())
			continue
		# Only claim a control when a label is waiting for one.
		if pending != "":
			var control = _first_control(child)
			if control != null:
				# Skip rows the current design hides. Cave hides the Floor and
				# Wall pickers, and listing them there advertised five dials on a
				# panel showing three — two of which do nothing for that design.
				if _row_visible(child):
					out[pending] = control
				pending = ""
				continue

		if child.get_child_count() > 0:
			_collect_rows(child, out)

# Is this row on screen? Walks up to the Map Wizard panel rather than calling
# is_visible_in_tree(), which also reports false whenever the panel itself is
# closed — that would empty the listing instead of filtering it.
func _row_visible(node) -> bool:
	var panel = Global.Editor.get("MapWizardPanel")
	var cur = node
	while cur != null and cur != panel:
		if cur is CanvasItem and not cur.visible:
			return false
		cur = cur.get_parent()
	return true

func _first_control(node):
	if node is Range or node is ItemList:
		return node
	for child in node.get_children():
		var found = _first_control(child)
		if found != null:
			return found
	return null

func _current_wizard_design() -> String:
	for name in ["Dungeon", "Cave"]:
		var box = _wizard_design_box(name)
		if box != null and box.pressed:
			return name
	return "unknown"

func _wizard_design_box(label : String):
	if Global.Editor == null:
		return null
	var panel = Global.Editor.get("MapWizardPanel")
	if panel == null or not panel.has_method("get_children"):
		return null
	# Depth-first, but the panel is shallow and this only looks for CheckBoxes.
	var queue := [panel]
	var seen := 0
	while queue.size() > 0 and seen < 400:
		var node = queue.pop_front()
		for child in node.get_children():
			seen += 1

			if child is CheckBox and str(child.get_text()).to_lower() == label.to_lower():
				return child
			if child.get_child_count() > 0:
				queue.append(child)
	return null

# What the generator is expected to move, so its response can show it did
# something rather than just reporting that the call returned.
func _generated_counts() -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null:
		return {}
	return {
		"walls": _collection(level, "walls").get_child_count(),
		"objects": _collection(level, "objects").get_child_count(),
	}

func _set_verbose(req : Dictionary) -> Dictionary:
	_verbose = bool(req.get("on", true))
	print("[mcp-bridge] verbose logging %s" % ("on" if _verbose else "off"))
	return _ok({ "verbose": _verbose })

# Write a caller-supplied line into Dungeondraft's log, to separate phases of a
# test run so engine output can be attributed to the phase that caused it.
func _log_marker(req : Dictionary) -> Dictionary:
	var text = str(req.get("text", ""))
	print("[mcp-bridge] ===== %s =====" % text)
	return _ok({ "logged": text })

func _set_terrain_blending(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	if level.Terrain == null or not level.Terrain.has_method("SetSmoothBlending"):
		return _err("this build exposes no Terrain.SetSmoothBlending")
	if not req.has("enabled"):
		return _err("'enabled' is required: true for smooth blending, false for textured")
	var enabled = bool(req["enabled"])
	level.Terrain.SetSmoothBlending(enabled)
	level.Terrain.UpdateSplat()
	var now = enabled
	if level.Terrain.has_method("get_SmoothBlending"):
		now = bool(level.Terrain.get_SmoothBlending())
	if now != enabled:
		return _err("SetSmoothBlending(%s) did not take: it reads back %s"
			% [str(enabled), str(now)])
	return _ok({ "smooth_blending": now })

func _set_trace_image(req : Dictionary) -> Dictionary:
	if not Global.Editor.Tools.has("TraceImage"):
		return _err("this build exposes no TraceImage tool")
	var trace = Global.Editor.Tools["TraceImage"]
	var was_active := _enable_tool("TraceImage", trace)
	var applied := {}
	if str(req.get("path", "")) != "":
		var path = str(req["path"])
		var probe = File.new()
		if not probe.file_exists(path):
			_release_tool(trace, was_active)

			return _err(("Dungeondraft cannot open %s (%d characters). Either " +
				"nothing is there, or it cannot be read from here; on Windows a " +
				"path over 260 characters cannot be opened, so copy the image " +
				"somewhere shorter. Pass an absolute path to an image on this " +
				"machine.") % [path, path.length()])
		if not trace.has_method("OnFileSelected"):
			_release_tool(trace, was_active)
			return _err("this build exposes no TraceImage.OnFileSelected")
		trace.OnFileSelected("Image", path)
		applied["path"] = path

		_set_trace_visible(true)
	if bool(req.get("clear", false)) and trace.has_method("OnFileCleared"):
		trace.OnFileCleared("Image")
		applied["cleared"] = true
		_set_trace_visible(false)
	if req.has("scale") and trace.has_method("SetScale"):
		trace.SetScale(float(req["scale"]))
		applied["scale"] = float(req["scale"])
	if req.has("opacity") and trace.has_method("SetOpacity"):
		trace.SetOpacity(float(req["opacity"]))
		applied["opacity"] = float(req["opacity"])
	if bool(req.get("center", false)) and trace.has_method("Center"):
		trace.Center()
		applied["centered"] = true
	# Where the image's centre sits, set rather than nudged, so a retried call
	# lands in the same place. Dungeondraft saves it with the map.
	if req.has("position"):
		var at = req["position"]
		if typeof(at) != TYPE_ARRAY or at.size() != 2:
			_release_tool(trace, was_active)
			return _err("'position' must be [x, y] in woxels")
		var moved = Global.World.get("TraceImage")
		if moved == null or not is_instance_valid(moved) or not (moved is Node2D) \
				or moved.get("texture") == null:
			_release_tool(trace, was_active)
			return _err("no trace image to position; load one with path first")
		moved.position = Vector2(float(at[0]), float(at[1]))
		applied["positioned"] = true
	_release_tool(trace, was_active)
	if applied.empty():
		return _err("give at least one of path, scale, opacity, center, position or clear")
	# Read back what is drawn, not what was asked: the Sprite, not the flag.
	var sprite = Global.World.get("TraceImage")
	var drawn := false
	var size = null
	if sprite != null and is_instance_valid(sprite) and sprite is Sprite:
		drawn = sprite.is_visible_in_tree() and sprite.texture != null
		if sprite.texture != null:
			size = [sprite.texture.get_width(), sprite.texture.get_height()]
			applied["position"] = _vec(sprite.position)
	applied["visible"] = drawn
	applied["image_size"] = size
	return _ok(applied)

func _set_trace_visible(value : bool) -> void:
	if Global.World.has_method("set_TraceImageVisible"):
		Global.World.set_TraceImageVisible(value)
	var sprite = Global.World.get("TraceImage")
	if sprite != null and is_instance_valid(sprite) and sprite is CanvasItem:
		sprite.visible = value

func _map_style_snapshot():
	if Global.World.GetCurrentLevel() == null: return null
	var grid = Global.World.get("GridMesh")
	if grid == null: return null
	return { "wear": Global.World.get("BuildingWear"), "grid": grid.texture }

func _get_map_style() -> Dictionary:
	var snap = _map_style_snapshot()
	if snap == null: return _err("no map with a grid is open")
	var wear_path = "" if snap["wear"] == null else str(snap["wear"].resource_path)
	var grid_path = "" if snap["grid"] == null else str(snap["grid"].resource_path)
	var wi = MAP_WEAR_TEXTURES.find(wear_path)
	var gi = MAP_GRID_TEXTURES.find(grid_path)
	return _ok({ "scope": "map",
		"building_wear": MAP_WEAR_NAMES[wi] if wi >= 0 else null,
		"grid_style": MAP_GRID_NAMES[gi] if gi >= 0 else null,
		"building_wear_texture": wear_path, "grid_texture": grid_path,
		"grid_visible": Global.World.get("GridMesh").visible,
		"options": { "building_wear": MAP_WEAR_NAMES, "grid_style": MAP_GRID_NAMES } })

func _restore_map_style(snap):
	if snap == null or Global.World.GetCurrentLevel() == null: return
	var grid = Global.World.get("GridMesh")
	if grid == null: return
	var settings = Global.Editor.Tools["MapSettings"]
	var was_active := _enable_tool("MapSettings", settings)
	Global.World.SetBuildingWear(snap["wear"])
	grid.texture = snap["grid"]
	settings.UpdateStyleFromWorld()
	_release_tool(settings, was_active)

func _set_map_style(req : Dictionary) -> Dictionary:
	var before = _map_style_snapshot()
	if before == null: return _err("no map with a grid is open")
	if not Global.Editor.Tools.has("MapSettings"):
		return _err("this build exposes no MapSettings tool")
	var settings = Global.Editor.Tools["MapSettings"]
	if not settings.has_method("SetBuildingWear") or not settings.has_method("SetGridStyle") \
			or not settings.has_method("UpdateStyleFromWorld") or not Global.World.has_method("SetBuildingWear"):
		return _err("this build cannot apply and restore map styles")
	if not req.has("building_wear") and not req.has("grid_style"):
		return _err("give at least one of building_wear or grid_style")
	# Validate the entire request before the first mutation.
	var wi = -1
	var gi = -1
	if req.has("building_wear"):
		wi = MAP_WEAR_NAMES.find(req.get("building_wear"))
		if wi < 0: return _err("building_wear must be one of: " + str(MAP_WEAR_NAMES))
	if req.has("grid_style"):
		gi = MAP_GRID_NAMES.find(req.get("grid_style"))
		if gi < 0: return _err("grid_style must be one of: " + str(MAP_GRID_NAMES))
	var was_active := _enable_tool("MapSettings", settings)
	if wi >= 0: settings.SetBuildingWear(wi)
	if gi >= 0: settings.SetGridStyle(gi)
	var out = _get_map_style()
	_release_tool(settings, was_active)
	if not out.get("ok", false) or \
			(wi >= 0 and out["result"].get("building_wear") != req.get("building_wear")) or \
			(gi >= 0 and out["result"].get("grid_style") != req.get("grid_style")):
		_restore_map_style(before)
		return _err("map style readback did not match; previous textures restored")
	return out

func _set_water_style(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var water = level.get("WaterMesh")
	if water == null:
		return _err("this level exposes no WaterMesh")
	if not water.has_method("Save") or not water.has_method("Load") \
			or not water.has_method("UpdateMesh"):
		return _err("this build's WaterMesh cannot be restyled (no Save/Load/UpdateMesh)")
	var bad_water_color = _bad_color(req, ["deep_color", "shallow_color"])
	if bad_water_color != null: return bad_water_color
	var blend = null
	if req.has("blend_distance"):
		blend = float(req["blend_distance"])
		if blend < 0.0:
			return _err("'blend_distance' cannot be negative")
	var deep = null
	if str(req.get("deep_color", "")) != "":
		deep = _color(req["deep_color"], Color(0.09, 0.19, 0.33))
	var shallow = null
	if str(req.get("shallow_color", "")) != "":
		shallow = _color(req["shallow_color"], Color(0.25, 0.45, 0.5))
	# The mesh-level values are what Dungeondraft's own WaterBrush sets, so keep
	# them in step; they are not what saves (see _recolour_water).
	if deep != null: water.set("DeepColor", deep)
	if shallow != null: water.set("ShallowColor", shallow)
	if blend != null: water.set("BlendDistance", blend)
	if req.has("border"):
		if water.has_method("DisableBorder"):
			water.DisableBorder(not bool(req["border"]))
		else:
			water.set("disableBorder", not bool(req["border"]))

	var bodies = _recolour_water(water, deep, shallow, blend, {})
	if bodies < 0:
		return _err("could not read this level's water to restyle it")
	var out = _water_style_readback(water)
	out["bodies_restyled"] = bodies
	return _ok(out)

func _recolour_water(water, deep, shallow, blend, keep : Dictionary) -> int:
	var data = water.Save()
	if typeof(data) != TYPE_DICTIONARY or typeof(data.get("tree")) != TYPE_DICTIONARY:
		return -1
	var count = _recolour_water_node(data["tree"], deep, shallow, blend, keep, true)
	if count > 0:
		water.Load(data)
	water.UpdateMesh(false)
	return count

func _recolour_water_node(node : Dictionary, deep, shallow, blend, keep : Dictionary, root : bool) -> int:
	var count := 0
	# The root is a container with an empty polygon and zeroed colours in every
	# saved map; it is not a body and is left exactly as Dungeondraft wrote it.
	if not root and not keep.has(node.get("ref")):
		if deep != null: node["deep_color"] = _html(deep, true)
		if shallow != null: node["shallow_color"] = _html(shallow, true)
		if blend != null: node["blend_distance"] = blend
		count += 1
	var children = node.get("children", [])
	if typeof(children) == TYPE_ARRAY:
		for child in children:
			if typeof(child) == TYPE_DICTIONARY:
				count += _recolour_water_node(child, deep, shallow, blend, keep, false)
	return count

# Every body's style, keyed by ref, from what will actually be saved.
func _water_bodies(water) -> Dictionary:
	var out := {}
	var data = water.Save()
	if typeof(data) == TYPE_DICTIONARY and typeof(data.get("tree")) == TYPE_DICTIONARY:
		_collect_water_bodies(data["tree"], out, true)
	return out

func _collect_water_bodies(node : Dictionary, out : Dictionary, root : bool) -> void:
	if not root:
		out[node.get("ref")] = [str(node.get("deep_color", "")),
			str(node.get("shallow_color", "")), float(node.get("blend_distance", 0.0))]
	var children = node.get("children", [])
	if typeof(children) == TYPE_ARRAY:
		for child in children:
			if typeof(child) == TYPE_DICTIONARY:
				_collect_water_bodies(child, out, false)

# Read the style back off the bodies, because they are what saves. A level
# whose bodies disagree reports that rather than one of them.
func _water_style_readback(water) -> Dictionary:
	var out := {}
	var bodies = _water_bodies(water)
	out["bodies"] = bodies.size()
	var styles := {}
	for ref in bodies:
		styles[str(bodies[ref])] = bodies[ref]
	if styles.size() == 1:
		var only = styles.values()[0]
		out["deep_color"] = "#" + _html(Color(only[0]), false)
		out["shallow_color"] = "#" + _html(Color(only[1]), false)
		out["blend_distance"] = only[2]
	elif styles.size() > 1:
		out["mixed_styles"] = styles.size()
	else:
		# No water yet: report what the mesh holds, which is what the bridge
		# will give the next body drawn on this level.
		var deep = water.get("DeepColor")
		if deep is Color: out["deep_color"] = "#" + _html(deep, false)
		var shallow = water.get("ShallowColor")
		if shallow is Color: out["shallow_color"] = "#" + _html(shallow, false)
		var blend_now = water.get("BlendDistance")
		if blend_now != null: out["blend_distance"] = float(blend_now)
	var no_border = water.get("disableBorder")
	if no_border != null: out["border"] = not bool(no_border)
	return out

func _get_terrain(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	if level.Terrain == null or not level.Terrain.has_method("CloneSplatImage"):
		return _err("this build exposes no Terrain.CloneSplatImage")
	var img = level.Terrain.CloneSplatImage()
	if img == null: return _err("CloneSplatImage returned nothing")

	var iw = img.get_width()
	var ih = img.get_height()
	if iw <= 0 or ih <= 0:
		return _err("splat image is empty")

	var dims = Global.World.WoxelDimensions
	var x0 = 0.0
	var y0 = 0.0
	var w = float(dims.x)
	var h = float(dims.y)
	if req.has("rect"):
		var r = req["rect"]
		if typeof(r) != TYPE_ARRAY or r.size() < 4:
			return _err("'rect' must be [x, y, w, h] in woxels")
		x0 = float(r[0]); y0 = float(r[1]); w = float(r[2]); h = float(r[3])
	if w <= 0.0 or h <= 0.0:
		return _err("rect width and height must be positive")

	var n = int(req.get("samples", 16))
	if n < 2: n = 2
	if n > 64: n = 64

	var rows := []
	img.lock()
	for j in range(n):
		var row := []
		for i in range(n):
			var wx = x0 + w * (float(i) / float(n - 1))
			var wy = y0 + h * (float(j) / float(n - 1))
			var px = int(clamp(wx / float(dims.x) * float(iw), 0, iw - 1))
			var py = int(clamp(wy / float(dims.y) * float(ih), 0, ih - 1))
			var c = img.get_pixel(px, py)

			row.append([stepify(c.r, 0.01), stepify(c.g, 0.01),
				stepify(c.b, 0.01), stepify(c.a, 0.01)])
		rows.append(row)
	img.unlock()

	var rows2 := []
	var img2 = _clone_splat2(level)
	if img2 != null and img2.get_width() == iw and img2.get_height() == ih:
		img2.lock()
		for j2 in range(n):
			var row2 := []
			for i2 in range(n):
				var wx2 = x0 + w * (float(i2) / float(n - 1))
				var wy2 = y0 + h * (float(j2) / float(n - 1))
				var px2 = int(clamp(wx2 / float(dims.x) * float(iw), 0, iw - 1))
				var py2 = int(clamp(wy2 / float(dims.y) * float(ih), 0, ih - 1))
				var c2 = img2.get_pixel(px2, py2)
				row2.append([stepify(c2.r, 0.01), stepify(c2.g, 0.01),
					stepify(c2.b, 0.01), stepify(c2.a, 0.01)])
			rows2.append(row2)
		img2.unlock()

	var blending = null
	if level.Terrain.has_method("get_SmoothBlending"):
		blending = bool(level.Terrain.get_SmoothBlending())

	var out := {
		"rect": [x0, y0, w, h],
		"samples": n,
		"splat_size": [iw, ih],
		"slots": _terrain_slots(level),
		"weights": rows,
		"weights2": rows2,
		"smooth_blending": blending,
		"note": ("the four weights are slots 0-3 read directly from the splat " +
			"image's RGBA channels; slots 1-3 are explicitly paintable and rise " +
			"when painted, while slot 0 is not itself a paintable channel — it " +
			"is whatever fraction channels 1-3 leave unclaimed, so a blank map's " +
			"[1,0,0,0] means 100% unclaimed base, not 100% painted into slot 0, " +
			"and paint_terrain(slot=0) is accepted but never changes this " +
			"readback. Samples are row-major from the rect's top-left and sum " +
			"to ~1. weights2 holds slots 4-7 from the second splat image in the " +
			"same shape, empty on a build that does not expose it. " +
			"smooth_blending is the level's blend mode: true smooth, false " +
			"textured."),
	}
	if bool(req.get("render", false)):
		out["render"] = _terrain_render_state(level, req.get("at", null))
	if _patch_terrain_extended():
		out["extended_slots"] = true
		out["extended_note"] = "the Unofficial Patch's 24 terrain slots are on for " + \
			"this level. Slots 8-23 live in the patch's own images, which these " + \
			"weights do not include, so they may not sum to 1, and the bridge will " + \
			"not paint this level"
	return _ok(out)

func _terrain_render_state(level, at) -> Dictionary:
	var terrain = level.Terrain
	var out := {}
	if terrain.has_method("get_ExpandedSlots"):
		out["expanded_slots"] = bool(terrain.get_ExpandedSlots())
	var materials := {}
	if terrain.has_method("get_ShaderMaterial"):
		materials["ShaderMaterial"] = terrain.get_ShaderMaterial()
	materials["material"] = terrain.get_material()
	var drawn = materials["material"]
	out["material_is_shader_material"] = drawn != null and drawn == materials.get("ShaderMaterial")
	var pixel = null
	if at is Array and at.size() >= 2 and terrain.has_method("WorldToTexture"):
		pixel = terrain.WorldToTexture(Vector2(float(at[0]), float(at[1])))
		out["pixel"] = [int(pixel.x), int(pixel.y)]
	for key in materials.keys():
		var mat = materials[key]
		var desc := {}
		if mat == null or not (mat is ShaderMaterial):
			desc["kind"] = "none" if mat == null else str(mat.get_class())
			out[key] = desc
			continue
		desc["shader"] = "" if mat.shader == null else str(mat.shader.resource_path)
		var params := {}
		for name in ["splat", "splat2", "texture_1", "texture_2", "texture_5", "texture_6"]:
			var value = mat.get_shader_param(name)
			if value == null:
				params[name] = null
			elif value is Texture:
				var entry := { "path": str(value.resource_path),
					"size": [value.get_width(), value.get_height()] }
				if pixel != null and name.begins_with("splat"):
					var data = value.get_data()
					if data != null and pixel.x >= 0 and pixel.y >= 0 \
							and pixel.x < data.get_width() and pixel.y < data.get_height():
						data.lock()
						var c = data.get_pixel(int(pixel.x), int(pixel.y))
						data.unlock()
						entry["at_pixel"] = [c.r, c.g, c.b, c.a]
				params[name] = entry
			else:
				params[name] = str(value)
		desc["params"] = params
		out[key] = desc
	if pixel != null:
		for pair in [["cpu_splat", "CloneSplatImage"], ["cpu_splat2", "CloneSplatImage2"]]:
			if pair[1] == "CloneSplatImage2" and not out.get("expanded_slots", false):
				continue
			var img = terrain.call(pair[1])
			if img != null and pixel.x >= 0 and pixel.y >= 0 \
					and pixel.x < img.get_width() and pixel.y < img.get_height():
				img.lock()
				var c = img.get_pixel(int(pixel.x), int(pixel.y))
				img.unlock()
				out[pair[0]] = [c.r, c.g, c.b, c.a]
	return out

func _terrain_slots(level) -> Array:
	var out := []
	if level.Terrain == null or not level.Terrain.has_method("get_Textures"):
		return out
	var textures = level.Terrain.get_Textures()

	for i in range(8):
		var tex = textures[i] if (textures != null and i < textures.size()) else null
		out.append(tex.resource_path if (tex != null and tex is Texture) else "")
	return out

# The level a history entry belongs to. -1 means the entry predates level
# ownership, in which case the current level is the best available answer.
func _level_for_history(level_id : int):
	if level_id < 0:
		return Global.World.GetCurrentLevel()
	var level = _level_by_id(level_id)
	if level == null:
		print("[mcp-bridge] history entry names level %d, which no longer exists" % level_id)
	return level

func _restore_terrain_slots(slots, level_id : int) -> void:
	if typeof(slots) != TYPE_ARRAY:
		return
	var level = _level_for_history(level_id)
	if level == null or level.Terrain == null:
		return
	for i in range(slots.size()):
		var path = str(slots[i])
		if path == "":
			continue
		var tex = _asset_tex("Terrain", path)
		if tex != null:
			level.Terrain.SetTexture(tex, i)
	level.Terrain.UpdateSplat()

func _clone_splat2(level):
	if level == null or level.Terrain == null:
		return null
	if not level.Terrain.has_method("CloneSplatImage2"):
		return null
	if level.Terrain.has_method("get_ExpandedSlots") and not level.Terrain.get_ExpandedSlots():
		return null
	return level.Terrain.CloneSplatImage2()

# Can this level take a second splat image? RestoreSplat2 on a level whose
# slots 4-7 are off crashed Dungeondraft on Windows (access violation, 3 of 3;
# macOS survived it), so every call checks the level, not only the image.
func _splat2_ok(terrain) -> bool:
	return terrain != null and terrain.has_method("RestoreSplat2") \
			and terrain.has_method("get_ExpandedSlots") and terrain.get_ExpandedSlots()

func _restore_splat(img, img2, level_id : int):
	if img == null:
		return
	var level = _level_for_history(level_id)
	if level == null:
		return
	# A resize between snapshot and undo leaves an image of the wrong raster
	# size. Restoring it would corrupt the splat rather than reverse an edit.
	var current = level.Terrain.CloneSplatImage()
	if current != null and img is Image and current.get_size() != img.get_size():
		print("[mcp-bridge] refusing terrain undo: snapshot %s vs splat %s (resized?)"
			% [str(img.get_size()), str(current.get_size())])
		return

	if img2 != null and _splat2_ok(level.Terrain):
		level.Terrain.RestoreSplat2(img, img2)
	elif _splat2_ok(level.Terrain) and img is Image:

		level.Terrain.RestoreSplat2(img,
			_blank_splat(img.get_width(), img.get_height(), Color(0, 0, 0, 0)))
	else:
		level.Terrain.RestoreSplat(img)
	level.Terrain.UpdateSplat()

func _material_snapshot(level, mesh, layer : int, tex, smooth : bool):
	if mesh == null or not mesh.has_method("get_Bitmap") or not mesh.has_method("SetBitmap"):
		return null
	var bm = mesh.get_Bitmap()
	if not (bm is BitMap):
		return null
	return { "level": int(level.ID), "layer": layer, "texture": tex, "smooth": smooth,
		"bitmap": bm.duplicate(true), "dimensions": Global.World.WoxelDimensions }

func _material_mesh(snap):
	var level = Global.World.GetCurrentLevel()
	if level == null or int(level.ID) != int(snap["level"]):
		return null
	return level.GetOrMakeMaterialMesh(int(snap["layer"]), snap["texture"], bool(snap["smooth"]))

# Refuse before popping history, as for caves.
func _material_history_error(op) -> String:
	if op.get("kind") != "material": return ""
	var level = Global.World.GetCurrentLevel()
	if level == null or int(level.ID) != int(op["before"]["level"]):
		return "select the material edit's original level before undo/redo"
	if op["before"]["dimensions"] != Global.World.WoxelDimensions:
		return "the map was resized after this material edit; refusing undo/redo"
	var mesh = _material_mesh(op["before"])
	if mesh == null or not (mesh.get_Bitmap() is BitMap) \
			or mesh.get_Bitmap().get_size() != op["before"]["bitmap"].get_size():
		return "material mesh unavailable for undo/redo"
	return ""

func _restore_material(snap) -> void:
	var mesh = _material_mesh(snap)
	if mesh == null: return
	mesh.SetBitmap(snap["bitmap"].duplicate(true))
	if mesh.has_method("UpdateMesh"):
		mesh.UpdateMesh()

func _cave_snapshot():
	var cave = _cave_mesh()
	if cave == null: return null
	var bm = cave.get_Bitmap()
	var entrances = cave.get("entranceBitmap")
	var snap = null
	if bm is BitMap and entrances is BitMap and bm.get_size() == entrances.get_size():
		snap = { "floor": bm.duplicate(true), "entrances": entrances.duplicate(true),
			"dimensions": Global.World.WoxelDimensions }
	_release_tool_named("CaveBrush")
	return snap

# Refuse before popping history: a refused undo must remain available.
func _cave_history_error(op) -> String:
	if op.get("kind") != "cave": return ""
	var level = Global.World.GetCurrentLevel()
	if level == null or int(level.ID) != int(op.get("level", -1)):
		return "select the cave edit's original level before undo/redo"
	var cave = level.get("CaveMesh")
	if cave == null: return "cave mesh unavailable for undo/redo"
	var bm = cave.get_Bitmap()
	var entrances = cave.get("entranceBitmap")
	if not (bm is BitMap) or not (entrances is BitMap):
		return "cave bitmaps unavailable for undo/redo"
	var size = bm.get_size()
	if op["before"]["dimensions"] != Global.World.WoxelDimensions \
			or entrances.get_size() != size or op["before"]["floor"].get_size() != size \
			or op["after"]["floor"].get_size() != size:
		return "cave bitmap size changed; refusing undo/redo after resize"
	return ""

func _restore_cave(snap, level_id : int):
	if snap == null: return
	var level = Global.World.GetCurrentLevel()
	if level == null or int(level.ID) != level_id: return
	var cave = _cave_mesh()
	if cave == null: return
	cave.SetBitmap(snap["floor"].duplicate(true))
	cave.SetEntranceBitmap(snap["entrances"].duplicate(true))
	cave.FinalizeMeshAndBorders()
	cave.UpdateMesh()
	_release_tool_named("CaveBrush")

func _apply_block_light(node, wants : bool) -> void:
	if node == null or not node.has_method("SetBlockLight"):
		return
	node.set("BlockLight", wants)
	node.SetBlockLight(wants)
	if wants:
		if node.has_method("GenerateOccluder"):
			node.GenerateOccluder()
		if node.has_method("UpdateOccluders"):
			node.UpdateOccluders()
	elif node.has_method("ClearOccluders"):
		node.ClearOccluders()

func _snapshot(node) -> Dictionary:
	var s := {}
	if node.get("Direction") != null: s["portal_direction"] = node.Direction
	if node.has_method("set_Points") and node.has_method("RemakeLines"):
		s["wall_points"] = PoolVector2Array(node.Points)
		s["wall_portals"] = []
		for portal in node.Portals:
			s["wall_portals"].append({ "id": _id(portal), "position": portal.position,
				"rotation": portal.rotation, "direction": portal.Direction })
	if node is Node2D:
		s["position"] = node.position
		s["rotation"] = node.rotation
		s["scale"] = node.scale
		# Rotation and scale cannot carry a Free Transform skew; see
		# _patch_is_sheared.
		if _patch_is_sheared(node):
			s["transform"] = node.transform

		s["z_index"] = node.z_index

	if not (node is Node2D) and node.get("rect_position") != null:
		s["rect_position"] = node.get("rect_position")
	if node.get("HasShadow") != null:
		s["shadow"] = node.get("HasShadow")

	var blocking = node.get("BlockLight")
	if blocking != null:
		s["block_light"] = bool(blocking)
	var mod_tint = _read_node_modulate(node)
	if mod_tint != null:
		s["modulate"] = mod_tint
	var col = _read_node_color(node)
	if col != null:
		s["color"] = col
	if _is_light(node):
		s["light"] = { "color": node.color, "energy": node.energy,
			"range": node.texture_scale, "shadows": node.shadow_enabled }
	if _is_text(node):
		s["text"] = { "text": node.text, "size": int(node.fontSize),
			"color": node.fontColor, "font": str(node.fontName) }
	return s

# Why an edit cannot run right now (paused, saving, exporting), or null.
# The refusal for a command that must not overlap a save; why says what the
# overlap would do.
func _saving_refusal(why : String) -> Dictionary:
	return _err(("Dungeondraft is saving %s right now%s, and %s. Retry in a moment; " +
		"get_status reports saving.in_flight.")
		% [_save_path, (" (an automatic backup)" if _save_is_backup else ""), why])

func _edit_refusal(cmd):
	# The user paused the assistant from the panel. Reads, renders and status
	# still answer, so an assistant can see why and say so; nothing that
	# changes the map runs until the user unticks it. Undo/redo are edits too.
	if _paused and not (cmd in SAFE_DURING_SAVE):
		return _err("Paused in Dungeondraft: the user has paused AI edits from " +
			"the Battlemap MCP Bridge panel (Settings tools). Reads, screenshots and " +
			"exports still work. Tell the user, and wait for them to untick " +
			"Pause before editing again.")

	if not (cmd in SAFE_DURING_SAVE) and _saving():
		return _saving_refusal("edits made during a save are dropped from the file")

	if _export_running() and (cmd in UNSAFE_DURING_EXPORT or not (cmd in SAFE_DURING_SAVE)):
		return _err(("export %s is still rendering (%d chunks so far), and it renders " +
			"by moving the camera over the map, so this command would corrupt it " +
			"or read a half-drawn view. Wait for get_operation(%s) to report " +
			"completed or failed, then retry.%s")
			% [_export_job["operation_id"], _export_job["chunks_rendered"],
			_export_job["operation_id"],
			(" It is " + _operation_view(_export_job)["recovery"]) if _export_job["overdue"] else ""])
	return null

# Dispatch with a guard so a bad command can never take down the TCP loop.
func _safe_dispatch(req : Dictionary) -> Dictionary:
	var cmd = req.get("cmd", "")
	_note_request(str(cmd))

	var busy = _edit_refusal(cmd)
	if busy != null:
		return busy

	if cmd != "preview_assets":
		var unusable_asset = _unincluded_pack_asset(req)
		if unusable_asset != "":
			return _err(unusable_asset)

	if cmd in TERRAIN_PAINT_CMDS:
		var extended = _patch_terrain_refusal()
		if extended != null:
			return extended

	match cmd:
		# --- read / query ---
		"ping": return _ok({ "pong": true, "protocol": PROTOCOL_VERSION, "paused": _paused,
			"engine": Engine.get_version_info(), "bridge_sha256": _bridge_sha256(),
			"bridge_root": Global.get("Root", ""), "process_id": OS.get_process_id(),
			"bridge_instance": _instance_id, "unofficial_patch": _patch_info(),
			"soft_shadows": _soft_shadows_info(),
			"animated_doors": _animated_doors_info(),
			"theme_search": _theme_search_info(),
			"better_terrain": _better_terrain_info(),
			"bridge_version": _bridge_version })
		"get_status": return _get_status()
		"list_asset_categories": return _list_asset_categories()
		"list_asset_packs": return _list_asset_packs()
		"list_assets": return _list_assets(req)
		"theme_terms": return _theme_terms(req)
		"list_elements": return _list_elements(req)
		"get_composition_snapshot": return _get_composition_snapshot()
		"get_element": return _get_element(req)
		"preview_assets": return _preview_assets(req)
		"list_levels": return _list_levels()
		"get_terrain": return _get_terrain(req)
		"set_terrain_blending": return _set_terrain_blending(req)
		"set_water_style": return _set_water_style(req)
		"get_map_style": return _get_map_style()
		"set_map_style": return _set_map_style(req)
		"paint_material": return _paint_material(req)
		"set_trace_image": return _set_trace_image(req)
		"set_verbose": return _set_verbose(req)
		"get_save_directory": return _get_save_directory(req)
		"set_save_directory": return _set_save_directory(req)
		"log_marker": return _log_marker(req)
		"add_floor": return _add_floor(req)
		"generate_dungeon": return _generate_dungeon(req)
		"generator_options": return _generator_options(req)
		"delete_level": return _delete_level(req)
		"set_map_size": return _set_map_size(req)
		"set_grid": return _set_grid(req)
		"get_cave": return _get_cave(req)
		"set_cave_entrance": return _set_cave_entrance(req)
		"dig_cave": return _dig_cave(req)
		"add_water": return _add_water(req)
		"save_map": return _save_map(req)
		"open_map": return _open_map(req)
		"set_ambient_light": return _set_ambient_light(req)
		"list_prefabs": return _list_prefabs(req)
		"place_prefab": return _place_prefab(req)
		"tool_action": return _tool_action(req)
		"set_tool_option": return _set_tool_option(req)
		"clear_caves": return _clear_caves(req)
		"get_recent_nodes": return _get_recent_nodes(req)
		"get_tool_layer": return _get_tool_layer(req)
		"get_snap_settings": return _get_snap_settings(req)
		"checkpoint": return _checkpoint(req)
		"rollback_checkpoint": return _rollback_checkpoint(req)
		"list_checkpoints": return _list_checkpoints(req)
		"set_tool_layer": return _set_tool_layer(req)
		"select_tool": return _select_tool(req)
		"list_tool_controls": return _list_tool_controls(req)
		# --- create ---
		"import_image": return _import_image(req)
		"set_soft_shadow": return _set_soft_shadow(req)
		"set_animated_door": return _set_animated_door(req)
		"place_object": return _place_object(req)
		"place_objects": return _place_objects(req)
		"check_objects": return _check_objects(req)
		"merge_walls": return _merge_walls(req)
		"reshape_wall": return _reshape_wall(req)
		"draw_wall": return _draw_wall(req)
		"draw_path": return _draw_path(req)
		"add_light": return _add_light(req)
		"add_portal": return _add_portal(req)
		"add_roof": return _add_roof(req)
		"add_text": return _add_text(req)
		"place_pattern": return _place_pattern(req)
		"build_room": return _build_room(req)
		"scatter_objects": return _scatter_objects(req)
		# --- terrain ---
		"set_terrain_slot": return _set_terrain_slot(req)
		"fill_terrain": return _fill_terrain(req)
		"repair_terrain": return _repair_terrain(req)
		"fill_region": return _fill_region(req)
		"paint_terrain": return _paint_terrain(req)
		"paint_path": return _paint_path(req)
		# --- modify / delete ---
		"move_element": return _move_element(req)
		"move_elements": return _move_elements(req)
		"modify_object": return _modify_object(req)
		"duplicate_object": return _duplicate_object(req)
		"delete_element": return _delete_element(req)
		"delete_elements": return _delete_elements(req)
		# --- levels ---
		"add_level": return _add_level(req)
		"rename_level": return _rename_level(req)
		"clone_level": return _clone_level(req)
		"reorder_levels": return _reorder_levels(req)
		"set_level": return _set_level(req)
		# --- capture ---
		"screenshot": return _screenshot(req)
		"export_map": return _export_map(req)
		"vtt_object_outlines": return _vtt_object_outlines(req)
		"get_operation": return _get_operation(req)
		# --- camera ---
		"get_camera": return _get_camera()
		"set_camera": return _set_camera(req)
		"focus_element": return _focus_element(req)
		"fit_elements": return _fit_elements(req)
		# --- history (bridge-managed undo/redo of the model's own edits) ---
		"undo": return _do_undo()
		"redo": return _do_redo()
		# --- selection ---
		"select_elements": return _select_elements(req)
		"clear_selection": return _clear_selection()

		_: return _err("unknown cmd: " + str(cmd))

# Scanning a texture for its colour mask costs ~2ms. Worth it for a listing a
# caller is about to choose from; not for one of thousands.
const COLORABLE_SCAN_MAX := 200

const ASSET_CATEGORIES := [
	"Objects", "Walls", "Paths", "Terrain", "Lights", "Portals", "Roofs",
	"Patterns", "Patterns Colorable", "Caves", "Materials",
	"Simple Tiles", "Smart Tiles", "Smart Tiles Double",
]

# ---------------------------------------------------------------------------
# Read / query
# ---------------------------------------------------------------------------

func _get_status() -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null:
		return _ok({ "map_open": false, "bridge_instance": _instance_id,
			"paused": _paused })
	var counts := {}
	for kind in COLLECTIONS:
		counts[kind] = _real_children(level, kind).size()
	if counts.has("portals"):
		counts["portals"] += _wall_mounted_portals(level).size()
	return _ok({
		"map_open": true,
		"paused": _paused,
		# What the panel's update line says, "" when it shows none.
		"panel_update_notice": _update_notice,

		"map_file": _current_map_file(),

		"level_id": level.ID,
		"level_count": Global.World.levels.size(),
		"map_size_woxels": [Global.World.WoxelDimensions.x, Global.World.WoxelDimensions.y],
		"map_center": [Global.World.WoxelDimensions.x * 0.5, Global.World.WoxelDimensions.y * 0.5],
		"counts": counts,
		"layers": _layer_summary(level),
		"active_tool": Global.Editor.ActiveToolName,
		"undo_depth": _undo_stack.size(),
		"redo_depth": _redo_stack.size(),
		"max_undo": MAX_UNDO_OPS,
		# Ops holding terrain/cave image snapshots, bounded by memory rather
		# than by count; see SNAPSHOT_BUDGET_BYTES.
		"snapshot_ops": _snapshot_op_count(),
		"snapshot_bytes": _snapshot_total_bytes(),
		"snapshot_budget_bytes": SNAPSHOT_BUDGET_BYTES,
		# Process-wide engine counters. Orphans are nodes outside the tree that
		# nothing has freed; history holds detached elements there on purpose.
		"engine_objects": {
			"objects": int(Performance.get_monitor(Performance.OBJECT_COUNT)),
			"nodes": int(Performance.get_monitor(Performance.OBJECT_NODE_COUNT)),
			"orphan_nodes": int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT)),
		},
		"saving": _save_state(),
		"export": _operation_view(_export_job) if _export_running() else null,

		"asset_packs": _asset_pack_counts(),
		"signals": _signals.keys(),
		"node_log_seq": _assign_seq,
		# Which bridge instance answered. Every map load starts a new one, and for a
		# moment the old one still answers with the NEW map_file but the OLD map's
		# contents; open_map waits for a changed instance rather than a changed path.
		"bridge_instance": _instance_id,
		"unofficial_patch": _patch_info(),
		"soft_shadows": _soft_shadows_info(),
		"animated_doors": _animated_doors_info(),
		"theme_search": _theme_search_info(),
		"better_terrain": _better_terrain_info(),
		# A dialog is holding the editor's input: a popup from Dungeondraft or a
		# mod (the Unofficial Patch shows several on its own). The bridge still
		# answers, but the user may need to close it.
		"dialog_open": _dialog_open(),
		# The Environment tool's map-wide tint. A Universal VTT export carries it,
		# and nothing else reported it.
		"ambient_light": _ambient_light(),
	})

func _dialog_open() -> bool:
	var viewport = Global.Editor.get_viewport() if Global.Editor != null else null
	return viewport != null and viewport.gui_has_modal_stack()

func _layer_summary(level) -> Dictionary:
	var out := {}

	# Water and cave are both MeshInstance2D: a mesh with no surfaces has
	# nothing drawn into it.
	out["water"] = _mesh_has_geometry(level.get("WaterMesh"))
	out["cave"] = _mesh_has_geometry(level.get("CaveMesh"))

	var floors = level.get("FloorShapes")
	if floors != null and floors.has_method("get_polygon_count"):
		out["floor_shapes"] = floors.get_polygon_count()

	var patterns = level.get("PatternShapes")
	if patterns != null and patterns.has_method("GetShapes"):
		out["pattern_shapes"] = patterns.GetShapes().size()

	var tiles = level.get("TileMap")
	if tiles != null and tiles.has_method("get_used_cells"):
		out["tile_cells"] = tiles.get_used_cells().size()

	# Terrain is always present — the question is whether anything is painted
	# over the base, which get_terrain answers properly by sampling.
	out["terrain"] = "use get_terrain to sample what is painted"
	return out

func _mesh_has_geometry(node) -> bool:
	if node == null:
		return false
	var mesh = node.get("mesh")
	if mesh == null or not mesh.has_method("get_surface_count"):
		return false
	return mesh.get_surface_count() > 0

const PACKS_DIR := "res://packs"

func _list_asset_packs() -> Dictionary:
	var installed := []
	var dir = Directory.new()
	if dir.open(PACKS_DIR) == OK and dir.list_dir_begin(true, true) == OK:
		var entry = dir.get_next()
		while entry != "":
			if dir.current_is_dir():
				installed.append(_read_pack_manifest(entry))
			entry = dir.get_next()
		dir.list_dir_end()
	var included := []
	for pack in _map_asset_manifest():
		included.append(_describe_asset_pack(pack))
	var included_ids := {}
	for pack in included:
		included_ids[str(pack.get("id", ""))] = true
	var unused := []
	for pack in installed:
		if not included_ids.has(str(pack.get("id", ""))):
			# The full manifest, not a bare id: these are exactly the packs a
			# caller has to CHOOSE between, and an id like "8XXbciV2" says
			# nothing about a pack's subject.
			unused.append(pack)
	return _ok({
		"installed": installed,
		"included_in_this_map": included,
		"installed_but_not_in_this_map": unused,
		# Dungeondraft's thumbnail cache, user://.thumbnails. A pack's first
		# load in a profile builds its thumbnails, and that can crash the editor
		# (measured 2026-11-29, macOS); the companion counts what is missing.
		"thumbnails_dir": OS.get_user_data_dir().plus_file(".thumbnails"),
		"note": ("a map can only use assets from the packs it INCLUDES. Packs " +
			"listed in installed_but_not_in_this_map are mounted but invisible " +
			"to list_assets on this map, and anything placed from one would not " +
			"survive a reload."),
	})

# The AssetPack array of the open map, or an empty array. Read-only.
func _map_asset_manifest() -> Array:
	var header = Global.get("Header")
	if header == null:
		return []
	var manifest = header.get("AssetManifest")
	if manifest == null:
		return []
	return manifest

func _read_pack_manifest(pack_id : String) -> Dictionary:
	var out := { "id": pack_id, "name": "", "version": "", "author": "" }
	var f = File.new()
	if f.open("%s/%s/pack.json" % [PACKS_DIR, pack_id], File.READ) != OK:
		return out
	var raw = f.get_as_text()
	f.close()
	# A pack's own file, so the same depth guard as a peer's bytes.
	var manifest = _parse_peer_json(raw)
	if typeof(manifest) != TYPE_DICTIONARY:
		return out
	for key in ["name", "version", "author", "keywords",
			"allow_3rd_party_mapping_software_to_read", "custom_color_overrides"]:
		if manifest.has(key):
			out[key] = manifest[key]
	return out

func _describe_asset_pack(pack) -> Dictionary:
	var out := {}
	if pack == null:
		return out
	for pair in [["id", "ID"], ["name", "Name"], ["version", "Version"], ["author", "Author"]]:
		var value = pack.get(pair[1])
		out[pair[0]] = "" if value == null else str(value)
	return out

# How many packs are mounted, and how many this map includes. Cheap enough for
# get_status: it counts directories, it does not read any asset.
func _asset_pack_counts() -> Dictionary:
	var installed := 0
	var dir = Directory.new()
	if dir.open(PACKS_DIR) == OK and dir.list_dir_begin(true, true) == OK:
		var entry = dir.get_next()
		while entry != "":
			if dir.current_is_dir():
				installed += 1
			entry = dir.get_next()
		dir.list_dir_end()
	return { "included": _map_asset_manifest().size(), "installed": installed }

# The ids of the packs THIS MAP includes, as a lookup.
func _included_pack_ids() -> Dictionary:
	var ids := {}
	for pack in _map_asset_manifest():
		var id = str(_describe_asset_pack(pack).get("id", ""))
		if id != "":
			ids[id] = true
	return ids

func _collect_pack_paths(value, out : Array) -> void:
	if typeof(value) == TYPE_STRING:
		if str(value).begins_with(PACKS_DIR + "/"):
			out.append(str(value))
	elif typeof(value) == TYPE_ARRAY:
		for entry in value:
			_collect_pack_paths(entry, out)
	elif typeof(value) == TYPE_DICTIONARY:
		for key in value.keys():
			_collect_pack_paths(value[key], out)

# The pack id in res://packs/<id>/..., or "" for a core asset.
func _pack_id_of(path : String) -> String:
	var prefix = PACKS_DIR + "/"
	if not path.begins_with(prefix):
		return ""
	var rest = path.substr(prefix.length())
	var cut = rest.find("/")
	if cut < 0:
		return rest
	return rest.substr(0, cut)

# A signature of the included packs, so a cache built while one map was open is
# not reused after another is opened.
func _manifest_signature() -> String:
	var ids := []
	for id in _included_pack_ids().keys():
		ids.append(str(id))
	ids.sort()
	return PoolStringArray(ids).join(",")

func _unincluded_pack_asset(req : Dictionary) -> String:
	var paths := []
	for key in req.keys():
		_collect_pack_paths(req[key], paths)
	return _unincluded_pack_path(paths)

func _unincluded_pack_path(paths : Array) -> String:
	if paths.size() == 0:
		return ""
	var included = _included_pack_ids()
	for path in paths:
		var owner = _pack_id_of(str(path))
		if owner != "" and not included.has(owner):
			return (("'%s' belongs to asset pack '%s', which THIS MAP does not " +
				"include. It would place and save, then vanish when the map is " +
				"reopened. Prepare a copy of the map that includes the pack, or " +
				"choose from the assets list_assets offers here.")
				% [str(path), owner])
	return ""

func _list_asset_categories() -> Dictionary:
	var out := []
	var populated := []
	for cat in ASSET_CATEGORIES:
		var all = Script.GetAssetList(cat)
		var n = 0 if all == null else all.size()
		out.append({ "name": cat, "count": n })
		if n > 0:
			populated.append(cat)
	return _ok({ "categories": ASSET_CATEGORIES, "counts": out,
		"populated": populated })

func _preview_assets(req : Dictionary) -> Dictionary:
	var category = str(req.get("category", "Objects"))
	if not (category in ASSET_CATEGORIES):
		return _err("unknown asset category: %s; expected one of %s"
			% [category, str(ASSET_CATEGORIES)])
	var assets = req.get("assets", [])
	if typeof(assets) != TYPE_ARRAY or assets.size() == 0:
		return _err("'assets' must be a non-empty array of asset paths from list_assets")
	if assets.size() > PREVIEW_MAX_ASSETS:
		return _err("'assets' capped at %d per sheet; narrow the candidates first"
			% PREVIEW_MAX_ASSETS)
	var columns = int(clamp(int(req.get("columns", 4)), 1, 8))
	var cell = int(clamp(int(req.get("cell_px", 128)), 32, 256))
	var path = _output_path(req.get("name", "asset_preview.png"))
	if path == "": return _err("invalid 'name': pass a bare filename, not a path")

	var rows = int(ceil(float(assets.size()) / float(columns)))
	var sheet = Image.new()
	sheet.create(columns * cell, rows * cell, false, Image.FORMAT_RGBA8)
	sheet.fill(PREVIEW_BG)

	var missing := []
	var colorable := []
	var textures := []
	for i in range(assets.size()):
		var asset = str(assets[i])
		var tex = _asset_tex(category, asset)
		if tex == null:
			tex = _unincluded_pack_texture(asset)
		textures.append(tex)

	var true_scale = bool(req.get("true_scale", false))
	var largest = 0
	for tex in textures:
		if tex != null:
			var tsize = _preview_size(category, tex)
			largest = max(largest, max(tsize.x, tsize.y))
	var sizes := []
	var drawn := []
	for i in range(assets.size()):
		var asset = str(assets[i])
		var tex = textures[i]
		sizes.append(null)
		drawn.append(null)
		if tex == null:
			missing.append(asset)
			continue
		var tex_size = tex.get_size()
		sizes[i] = [int(tex_size.x), int(tex_size.y)]
		if category == "Objects":
			var used = _opaque_rect(tex)
			if used.size() == 4:
				drawn[i] = used
		var img = tex.get_data()
		if img == null:
			missing.append(asset)
			continue
		var cx = (i % columns) * cell
		var cy = int(i / columns) * cell
		if _mask_fraction(tex) > 0.0:
			colorable.append(asset)
			var ground = Image.new()
			ground.create(cell, cell, false, Image.FORMAT_RGBA8)
			ground.fill(PREVIEW_BG_COLORABLE)
			sheet.blit_rect(ground, Rect2(0, 0, cell, cell), Vector2(cx, cy))
		img.convert(Image.FORMAT_RGBA8)

		if category == "Walls" and img.get_width() > img.get_height() * 2:
			img = img.get_rect(Rect2(0, 0, img.get_height() * 2, img.get_height()))
		var w = img.get_width()
		var h = img.get_height()
		if w < 1 or h < 1:
			missing.append(asset)
			continue
		# Fit inside the cell preserving aspect, so a long table is not squashed
		# into a square and judged on a shape it does not have.
		var factor = min(float(cell) / float(w), float(cell) / float(h))
		if true_scale and largest > 0:
			factor = float(cell) / float(largest)
		var nw = int(max(1, int(float(w) * factor)))
		var nh = int(max(1, int(float(h) * factor)))
		img.resize(nw, nh, Image.INTERPOLATE_BILINEAR)

		if (category in TILE_PREVIEW_CATEGORIES or category in ["Walls", "Patterns"]) \
				and _is_greyscale(img):
			_tint_image(img, DEFAULT_PATTERN_TINT)
		# blend, not blit: these carry alpha, and blitting would punch the
		# transparent border through the ground and lose the silhouette.
		sheet.blend_rect(img, Rect2(0, 0, nw, nh),
			Vector2(cx + (cell - nw) / 2, cy + (cell - nh) / 2))

	var err = sheet.save_png(path)
	if err != OK:
		return _err("save_png failed (err %d): %s" % [err, path])
	var out := { "path": path, "columns": columns, "rows": rows, "cell_px": cell,
		"count": assets.size(), "colorable": colorable, "missing": missing,
		"width": sheet.get_width(), "height": sheet.get_height(),
		"sizes": sizes, "drawn": drawn, "true_scale": true_scale }
	if true_scale and largest > 0:
		# Texture pixels are woxels for a prop at scale 1.
		out["woxels_per_cell"] = int(largest)
	return _ok(out)

# The pixel size a preview cell shows of this texture: a wall is cropped to a
# run twice as long as it is thick.
func _preview_size(category : String, tex) -> Vector2:
	var size = tex.get_size()
	if category == "Walls" and size.x > size.y * 2:
		return Vector2(size.y * 2, size.y)
	return size

# Wall textures are either greyscale masks the wall tool colours at placement or
# full-colour pack art. Only a mask wants tinting: multiplying a coloured wall
# would misrepresent the very thing the preview exists to show.
func _is_greyscale(img : Image) -> bool:
	return _greyscale_from(_colour_stats(img))

func _colour_stats(img : Image) -> Dictionary:
	img.lock()
	var opaque := 0
	var coloured := 0
	var red := 0
	var spread_sum := 0.0
	for y in range(0, img.get_height(), 2):
		for x in range(0, img.get_width(), 2):
			var c = img.get_pixel(x, y)
			if c.a < 0.5:
				continue
			opaque += 1
			var spread = max(abs(c.r - c.g), max(abs(c.g - c.b), abs(c.r - c.b)))
			if spread > 0.08:
				coloured += 1
				spread_sum += spread
				if c.r - max(c.g, c.b) > 0.08 and abs(c.g - c.b) <= 0.08:
					red += 1
	img.unlock()
	return { "opaque": opaque, "coloured": coloured,
		"coloured_share": float(coloured) / float(opaque) if opaque > 0 else 0.0,
		"mean_spread": spread_sum / float(coloured) if coloured > 0 else 0.0,
		"red_share": float(red) / float(coloured) if coloured > 0 else 0.0 }

func _greyscale_from(stats : Dictionary) -> bool:
	return int(stats["opaque"]) > 0 and int(stats["coloured"]) <= int(stats["opaque"]) / 50

func _red_mask_from(stats : Dictionary) -> bool:
	return (int(stats["coloured"]) > 0 and float(stats["red_share"]) >= RED_MASK_MIN_SHARE
		and float(stats["mean_spread"]) >= RED_MASK_MIN_SPREAD)

func _texture_colour_stats(tex) -> Dictionary:
	var key = str(tex.resource_path)
	if key != "" and _pattern_greyscale_cache.has(key):
		return _pattern_greyscale_cache[key]
	var stats := { "opaque": 0, "coloured": 0, "coloured_share": 0.0, "mean_spread": 0.0,
		"red_share": 0.0 }
	var img = tex.get_data()
	if img != null:
		img = img.duplicate()
		if img.is_compressed():
			img.decompress()
		img.convert(Image.FORMAT_RGBA8)
		if img.get_width() > 0 and img.get_height() > 0:
			img.resize(PATTERN_GREYSCALE_SAMPLE_PX, PATTERN_GREYSCALE_SAMPLE_PX, Image.INTERPOLATE_BILINEAR)
			stats = _colour_stats(img)
	if key != "":
		_pattern_greyscale_cache[key] = stats
	return stats

# Multiply an image by a colour, keeping alpha — what the tile tools do at
# placement, applied to a preview-sized copy. Runs after the resize, so it
# touches at most one cell's worth of pixels.
func _tint_image(img : Image, tint : Color) -> void:
	img.lock()
	for y in range(img.get_height()):
		for x in range(img.get_width()):
			var c = img.get_pixel(x, y)
			img.set_pixel(x, y, Color(c.r * tint.r, c.g * tint.g, c.b * tint.b, c.a))
	img.unlock()

func _list_assets(req : Dictionary) -> Dictionary:
	var category = req.get("category", "Objects")
	var search = str(req.get("search", "")).to_lower()
	var limit = int(req.get("limit", 100))
	var vanilla_only = bool(req.get("vanilla_only", false))

	var only = req.get("only", [])
	var only_set := {}
	if typeof(only) == TYPE_ARRAY:
		for wanted in only:
			only_set[str(wanted)] = true

	var terms := []
	if typeof(req.get("terms")) == TYPE_ARRAY:
		for term in req["terms"]:
			var lowered = str(term).to_lower()
			if lowered != "":
				terms.append(lowered)

	if not (category in ASSET_CATEGORIES):
		return _err("unknown asset category: %s; expected one of %s"
			% [str(category), str(ASSET_CATEGORIES)])
	var all = Script.GetAssetList(category)
	if all == null:
		return _err("unknown asset category: " + str(category))
	# An empty category is a real state, not an error — "Patterns" ships empty
	# and fills only from asset packs — but saying so beats returning nothing.
	if all.size() == 0:
		var have := []
		for cat in ASSET_CATEGORIES:
			var other = Script.GetAssetList(cat)
			if other != null and other.size() > 0:
				have.append(cat)
		return _err(("category '%s' exists but holds no assets in this " +
			"installation (it fills from asset packs); categories with assets: %s")
			% [str(category), str(have)])
	var out := []
	var matched := 0
	var hidden := 0
	var included_packs = _included_pack_ids()
	for path in all:

		var owning_pack = _pack_id_of(str(path))
		if owning_pack != "" and not included_packs.has(owning_pack):
			hidden += 1
			continue
		if vanilla_only and not str(path).begins_with("res://textures/"):
			continue
		if only_set.size() > 0 and not only_set.has(str(path)):
			continue
		if search != "" and str(path).to_lower().find(search) == -1:
			continue
		if terms.size() > 0:
			var lowered_path = str(path).to_lower()
			var missing_term := false
			for term in terms:
				if lowered_path.find(term) == -1:
					missing_term = true
					break
			if missing_term:
				continue
		matched += 1
		if out.size() < limit:
			out.append(path)

	var colorable := []
	var sizes := []
	var drawn := []
	var scanned = out.size() <= COLORABLE_SCAN_MAX
	if scanned:
		for i in range(out.size()):
			var tex = _asset_tex(category, out[i])
			if _mask_fraction(tex) > 0.0:
				colorable.append(i)
			if tex == null:
				sizes.append([])
				drawn.append([])
				continue
			sizes.append(_vec(tex.get_size()))
			drawn.append(_opaque_rect(tex))

	return _ok({ "category": category, "total": all.size() - hidden,
		"total_unfiltered": all.size(), "matched": matched,
		"returned": out.size(), "assets": out, "colorable": colorable,
		"hidden_unusable": hidden,
		"colorable_scanned": scanned,
		# [w, h] canvas and [x, y, w, h] drawn rect from its top-left; [] when
		# the texture could not be read. null when the scan was skipped.
		"sizes": sizes if scanned else null,
		"drawn": drawn if scanned else null,
		"colorable_are": "indices into assets",
		# Only when it applies. The note was attached to every listing, including
		# the ones where `colorable` was empty and it said nothing at all.
		"note": (("assets at the 'colorable' indices have a colour mask: they take " +
			"color= when placed, and the mask shows red without one. Colour " +
			"is baked at placement and cannot be changed afterwards.")
			if colorable.size() > 0 else "") })

func _cave_mesh():
	if not Global.Editor.Tools.has("CaveBrush"):
		return null
	var brush = Global.Editor.Tools["CaveBrush"]
	brush.call("Enable")
	if not brush.has_method("get_Mesh"):
		return null
	return brush.call("get_Mesh")

func _paint_material(req : Dictionary) -> Dictionary:
	var bad_material_layer = _bad_layer(req)
	if bad_material_layer != null: return bad_material_layer
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	if not level.has_method("GetOrMakeMaterialMesh"):
		return _err("this build exposes no Level.GetOrMakeMaterialMesh")
	var tex = _asset_tex("Materials", req.get("asset", ""))
	if tex == null:
		return _err("could not load material asset: " + str(req.get("asset")) +
			" — pass a path from list_assets(category='Materials')")
	var pts = _points(req.get("points", []))
	if pts.size() < 1:
		return _err("'points' needs >= 1 [x,y] pair")
	var size = int(req.get("size", 2))
	if size < 1 or size > MAX_MATERIAL_SIZE:
		return _err(("'size' must be between 1 and %d (brush radius in cells): " +
			"Dungeondraft's material mesh paints nothing past %d. Paint a wider " +
			"patch as more points.") % [MAX_MATERIAL_SIZE, MAX_MATERIAL_SIZE])
	var layer = int(req.get("layer", MATERIAL_DEFAULT_LAYER))
	var smooth = bool(req.get("smooth", true))

	var mesh = level.GetOrMakeMaterialMesh(layer, tex, smooth)
	if mesh == null:
		return _err("GetOrMakeMaterialMesh returned nothing for layer %d" % layer)
	# Apply it to the mesh that came back, whether it was made or reused.
	if mesh.get("Smooth") != null:
		mesh.set("Smooth", smooth)
	elif mesh.has_method("SetSmooth"):
		mesh.SetSmooth(smooth)
	var value = not bool(req.get("erase", false))
	_material_before = _material_snapshot(level, mesh, layer, tex, smooth)
	if mesh.has_method("OnDrawingBegin"):
		mesh.OnDrawingBegin()
	var dabs := 0

	for world_point in pts:
		mesh.SetCircle(world_point, size, value)
		dabs += 1
	if mesh.has_method("OnDrawingEnd"):
		mesh.OnDrawingEnd()
	if mesh.has_method("UpdateMesh"):
		mesh.UpdateMesh()

	var cell = mesh.get("CellSize")
	if cell == null and mesh.has_method("get_CellSize"):
		cell = mesh.call("get_CellSize")
	return _ok({ "layer": layer, "dabs": dabs, "size": size, "erased": not value,
		"smooth": (bool(mesh.get("Smooth")) if mesh.get("Smooth") != null else smooth),
		"smooth_reported_from_mesh": (mesh.get("Smooth") != null),
		"cell_size_woxels": (float(cell) if cell != null else null),
		"covered_woxels": (float(cell) * size * 2.0 if cell != null else null) })

func _cave_cell(cave, world : Vector2) -> Vector2:
	var cs = cave.call("get_CellSize")
	var buf = int(cave.get("MapEdgeBuffer"))
	return Vector2(int(floor(world.x / cs)) + buf, int(floor(world.y / cs)) + buf)

func _tool_control(tname : String, cname : String):
	if not Global.Editor.Tools.has(tname):
		return null
	var tool = Global.Editor.Tools[tname]
	var controls = tool.get("Controls")
	if controls == null or not controls.has(cname):
		return null
	return { "tool": tool, "control": controls[cname] }

const USER_OWNED_TOOLS := {
	"mcp_bridge": "the Battlemap MCP Bridge panel holds the user's own settings, including Pause",
	"snappy_mod": "the Custom Snap Mod's settings are the user's snap grid",
}

func _user_owned(tname : String):
	if USER_OWNED_TOOLS.has(tname):
		return _err("refused: %s, and only the user changes them in Dungeondraft" % USER_OWNED_TOOLS[tname])
	return null

func _tool_action(req : Dictionary) -> Dictionary:
	var tname = str(req.get("tool", ""))
	var cname = str(req.get("control", ""))
	var owned = _user_owned(tname)
	if owned != null: return owned
	var tc = _tool_control(tname, cname)
	if tc == null:
		return _err("no control '" + cname + "' on tool '" + tname + "'; call list_tool_controls")
	var tool = tc["tool"]
	var ctrl = tc["control"]
	if not ctrl.has_signal("pressed"):
		return _err("control '" + cname + "' is not a button (it has no 'pressed' signal)")

	if tname == "SelectTool" and cname == "MERGE_WALLS":
		for thing in tool.get_Selected():
			if thing == null or not is_instance_valid(thing):
				return _err("wall merge selection contains an unavailable element; select again")
			var portals = thing.get("Portals")
			if portals != null and portals.size() > 0:
				return _err("cannot merge walls with mounted portals: native merging can delete doors/windows")
	var was_active := _enable_tool(tname, tool, bool(req.get("enable", true)))
	if ctrl.has_method("is_disabled") and ctrl.is_disabled():
		_release_tool(tool, was_active)
		return _err("control '" + cname + "' is disabled right now (it may need a selection first)")
	ctrl.emit_signal("pressed")
	if bool(req.get("disable_after", true)):
		_release_tool(tool, was_active)
	return _ok({ "tool": tname, "control": cname, "pressed": true })

# The control that actually carries set_pick_color: either the named control
# itself, or a child of it when the panel wraps the picker in a container.
func _colour_picker_in(ctrl, depth : int = 3):
	if ctrl == null or depth < 0:
		return null
	if ctrl.has_method("set_pick_color"):
		return ctrl

	for child in ctrl.get_children():
		var found = _colour_picker_in(child, depth - 1)
		if found != null:
			return found
	return null

func _set_tool_option(req : Dictionary) -> Dictionary:
	var bad_option_color = _bad_color(req, ["color"])
	if bad_option_color != null: return bad_option_color
	var tname = str(req.get("tool", ""))
	var cname = str(req.get("control", ""))
	var owned = _user_owned(tname)
	if owned != null: return owned
	var tc = _tool_control(tname, cname)
	if tc == null:
		return _err("no control '" + cname + "' on tool '" + tname + "'; call list_tool_controls")
	var tool = tc["tool"]
	var ctrl = tc["control"]
	var was_active := _enable_tool(tname, tool, bool(req.get("enable", true)))

	var applied = ""
	# Boolean toggle
	if req.has("pressed") and ctrl.has_method("set_pressed"):
		ctrl.set_pressed(bool(req["pressed"]))
		if ctrl.has_signal("toggled"): ctrl.emit_signal("toggled", bool(req["pressed"]))
		applied = "pressed"

	elif req.has("color") and _colour_picker_in(ctrl) != null:
		var picker = _colour_picker_in(ctrl)
		var col = _color(req["color"], Color(1, 1, 1))
		picker.set_pick_color(col)
		if picker.has_signal("color_changed"): picker.emit_signal("color_changed", col)
		applied = "color"

	elif (req.has("item") or req.has("item_index") or req.has("item_metadata")) \
			and ctrl.has_method("get_item_count") and ctrl.has_method("select"):
		var count = ctrl.get_item_count()
		var idx = -1
		if req.has("item_index"):
			idx = int(req["item_index"])
			if idx < 0 or idx >= count:
				_release_tool(tool, was_active)
				return _err("control '%s' has %d items, so index %d is out of range"
					% [cname, count, idx])
		elif req.has("item_metadata"):
			var want_meta = str(req["item_metadata"])
			if ctrl.has_method("get_item_metadata"):
				for i in range(count):
					var meta = ctrl.get_item_metadata(i)
					if meta != null and str(meta).find(want_meta) != -1:
						idx = i
						break
			if idx < 0:
				_release_tool(tool, was_active)
				return _err(("control '%s' has no item whose metadata contains '%s' " +
					"(%d items). list_tool_controls shows what it holds.")
					% [cname, want_meta, count])
		else:
			var want = str(req["item"])
			if want.strip_edges() == "":
				# An empty string MATCHES a blank label, so this used to select
				# item 0 of a texture selector and report success. Refuse: it
				# names nothing.
				_release_tool(tool, was_active)
				return _err(("'item' is empty, which names nothing — it would match " +
					"the first blank-labelled entry. Use item_index, or " +
					"item_metadata to match an asset path."))
			var labelled := 0
			for i in range(count):
				if str(ctrl.get_item_text(i)).strip_edges() != "":
					labelled += 1
				if str(ctrl.get_item_text(i)) == want:
					idx = i
					break
			if idx < 0:
				_release_tool(tool, was_active)
				if labelled == 0:
					return _err(("control '%s' has %d items and NONE of them has a " +
						"visible label, so it cannot be selected by text. Use " +
						"item_index, or item_metadata to match an asset path.")
						% [cname, count])
				return _err("control '" + cname + "' has no item '" + want + "'")
		ctrl.select(idx)
		if ctrl.has_signal("item_selected"): ctrl.emit_signal("item_selected", idx)
		applied = "item"
	# Numeric
	elif req.has("value") and ctrl.has_method("set_value"):
		ctrl.set_value(float(req["value"]))
		if ctrl.has_signal("value_changed"): ctrl.emit_signal("value_changed", float(req["value"]))
		applied = "value"
	else:
		_release_tool(tool, was_active)
		return _err("give one of: pressed (bool), color ('#rrggbb'), item (text), value (number) — and the control must support it")

	if bool(req.get("disable_after", true)):
		_release_tool(tool, was_active)
	return _ok({ "tool": tname, "control": cname, "applied": applied })

func _ambient_light():
	var level = Global.World.GetCurrentLevel()
	if level == null or not level.has_method("SaveEnvironment"):
		return null
	var env = level.SaveEnvironment()
	if typeof(env) != TYPE_DICTIONARY:
		return null
	var value = env.get("ambient_light")
	if value is Color:
		return "#" + _html(value, false)
	var text = str(value) if value != null else ""
	if text.length() == 8 and text.is_valid_hex_number():
		return "#" + text.substr(2)
	if text.length() == 6 and text.is_valid_hex_number():
		return "#" + text
	return null

func _set_ambient_light(req : Dictionary) -> Dictionary:

	var bad_ambient_color = _bad_color(req, ["color"])
	if bad_ambient_color != null: return bad_ambient_color
	if not Global.Editor.Tools.has("Environment"):
		return _err("this build exposes no Environment tool")
	var env = Global.Editor.Tools["Environment"]
	if not env.has_method("SetAmbientLight"):
		return _err("Environment exposes no SetAmbientLight")
	if not req.has("color") or str(req.get("color", "")) == "":
		return _err("'color' is required, as '#rrggbb'")
	var col = _color(req["color"], Color(1, 1, 1))
	var env_active := _enable_tool("Environment", env)
	env.SetAmbientLight(col)
	var got = null
	if env.has_method("get_AmbientLight"):
		var c = env.get_AmbientLight()
		if c is Color: got = "#" + _html(c, false)
	_release_tool(env, env_active)
	return _ok({ "ambient_light": got })

func _prefab_controls():
	if not Global.Editor.Tools.has("PrefabTool"):
		return null
	var tool = Global.Editor.Tools["PrefabTool"]
	var controls = tool.get("Controls")
	if controls == null or not controls.has("Set") or not controls.has("List"):
		return null
	return { "tool": tool, "set": controls["Set"], "list": controls["List"] }

func _list_prefabs(req : Dictionary) -> Dictionary:
	var c = _prefab_controls()
	if c == null: return _err("PrefabTool controls unavailable")
	var tool = c["tool"]
	var was_active := _enable_tool("PrefabTool", tool)

	var sets := []
	var setbtn = c["set"]
	if setbtn.has_method("get_item_count"):
		for i in range(setbtn.get_item_count()):
			sets.append(str(setbtn.get_item_text(i)))

	if req.has("set") and str(req["set"]) != "" and setbtn.has_method("select"):
		var want = str(req["set"])
		var found := false
		for i in range(setbtn.get_item_count()):
			if str(setbtn.get_item_text(i)) == want:
				setbtn.select(i)
				if setbtn.has_signal("item_selected"):
					setbtn.emit_signal("item_selected", i)
				found = true
				break
		if not found:
			_release_tool(tool, was_active)
			return _err("no prefab set named '%s'; available: %s" % [want, str(sets)])

	var prefabs := []
	var lst = c["list"]
	if lst.has_method("get_item_count"):
		for i in range(lst.get_item_count()):
			prefabs.append(str(lst.get_item_text(i)))

	var current = ""
	if setbtn.has_method("get_selected") and setbtn.has_method("get_item_text"):
		var si = setbtn.get_selected()
		if si >= 0: current = str(setbtn.get_item_text(si))
	_release_tool(tool, was_active)
	return _ok({ "sets": sets, "current_set": current, "prefabs": prefabs })

func _place_prefab(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var c = _prefab_controls()
	if c == null: return _err("PrefabTool controls unavailable")
	var tool = c["tool"]
	var name = str(req.get("name", ""))
	if name == "": return _err("'name' is required; call list_prefabs to see what is available")

	# Snapshot before touching the tool at all: selecting the list item is what
	# places the prefab, not Confirm, so a count taken after Enable/select
	# misses the objects and wrongly reports placed:false.
	var before = level.Objects.get_child_count()
	var mark := _assign_mark()
	var was_active := _enable_tool("PrefabTool", tool)
	var setbtn = c["set"]
	if req.has("set") and setbtn.has_method("select"):
		var want = str(req["set"])
		var found = false
		for i in range(setbtn.get_item_count()):
			if str(setbtn.get_item_text(i)) == want:
				setbtn.select(i)
				if setbtn.has_signal("item_selected"):
					setbtn.emit_signal("item_selected", i)
				found = true
				break
		# A mistyped set used to place from whichever set was current.
		if not found:
			_release_tool(tool, was_active)
			return _err("no prefab set named '%s'; call list_prefabs to see the sets" % want)

	var lst = c["list"]
	var idx = -1
	if lst.has_method("get_item_count"):
		for i in range(lst.get_item_count()):
			if str(lst.get_item_text(i)) == name:
				idx = i
				break
	if idx < 0:
		_release_tool(tool, was_active)
		return _err("no prefab named '" + name + "' in the selected set; call list_prefabs")

	var prefab_set := ""
	if setbtn.has_method("get_selected") and setbtn.get_selected() >= 0:
		prefab_set = str(setbtn.get_item_text(setbtn.get_selected()))
	var listed := []
	_collect_pack_paths(_parse_peer_json(_prefab_file_text(prefab_set, name)), listed)
	var refused = _unincluded_pack_path(listed)
	if refused != "":
		_release_tool(tool, was_active)
		return _err("prefab '%s' was not placed: %s" % [name, refused])
	if lst.has_method("select"): lst.select(idx)
	if lst.has_signal("item_selected"): lst.emit_signal("item_selected", idx)

	if tool.has_method("Confirm"): tool.Confirm()
	var after = level.Objects.get_child_count()
	_release_tool(tool, was_active)

	var created := _assigned_since(mark)

	var textures := []
	for id in created:
		var node = Global.World.GetNodeByID(int(id))
		if node != null:
			for kind in [4, 5, 8]:
				textures.append(_texture_path(node, kind))
	var outside = _unincluded_pack_path(textures)
	if outside != "":
		for id in created:
			_discard_node(int(id))
		return _err("prefab '%s' was not placed: %s" % [name, outside])
	var wants_position = req.has("x") or req.has("y") or float(req.get("rotation", 0.0)) != 0.0
	if _signals.has("OnAssignNode"):
		var out = { "prefab": name, "objects_before": before, "objects_after": after,
			"placed": not created.empty(), "ids": created }
		if wants_position:
			out["placement"] = _place_prefab_at(level, created, req)
		return _ok(out)
	var legacy = { "prefab": name, "objects_before": before, "objects_after": after,
		"placed": after > before }
	if wants_position:
		legacy["note"] = "position ignored: this build cannot identify what a prefab placed"
	return _ok(legacy)

func _prefab_file_text(prefab_set : String, prefab : String) -> String:
	for root in ["user://prefabs", "res://prefabs"]:
		var path = "%s/%s/%s.dungeondraft_prefab" % [root, prefab_set, prefab]
		var f = File.new()
		if f.file_exists(path) and f.open(path, File.READ) == OK:
			var text = f.get_as_text() if f.get_len() <= MAX_LINE_BYTES else ""
			f.close()
			return text
	return ""

# Centre all supported prefab geometry, then translate/rotate as one rigid group.
func _place_prefab_at(level, created, req : Dictionary) -> Dictionary:
	var group = _movable_group(created)
	var centre = _group_centre(group["nodes"])
	var target = Vector2(float(req.get("x", centre.x)), float(req.get("y", centre.y)))
	var moved = _transform_group(group, target - centre, deg2rad(float(req.get("rotation", 0.0))), centre)
	var skipped = []
	for entry in group["unsupported"]: skipped.append(entry["id"])
	return { "moved": moved.size(), "skipped": skipped, "unsupported": group["unsupported"],
		"centre": _vec(target), "authored_centre": _vec(centre) }

# Remove an element a failed command made, as delete_element does, then free
# it: the command returns an error, so no history op will ever own the node,
# and a detached node nothing frees stays an orphan for the process.
func _rollback_created(id : int) -> bool:
	var node = Global.World.GetNodeByID(id)
	if not _delete_element({ "id": id }).get("ok", false):
		return false
	if is_instance_valid(node):
		node.call_deferred("queue_free")
	return true

# Remove a node a failed command made: out of the tree and freed, since no
# history op will own it.
func _discard_node(id : int) -> void:
	var node = Global.World.GetNodeByID(id)
	if node == null:
		return
	_detach_node(node, id)
	node.call_deferred("queue_free")

func _save_directory() -> String:
	var cfg = _read_config()
	var dir = _normalise_dir(str(cfg.get("save_directory", "")))
	if dir != "":

		var cfg_dir = Directory.new()
		if cfg_dir.dir_exists(dir):
			return dir
	if Global.Editor != null and Global.Editor.has_method("GetMapDirectory"):

		var dd_dir = _normalise_dir(str(Global.Editor.GetMapDirectory()))
		var dd = Directory.new()
		if dd_dir != "" and dd.dir_exists(dd_dir):
			# Create our subdirectory on demand. This is the one directory the
			# bridge owns, so making it is safe; the parent must already exist,
			# which is why it is checked first rather than created blindly.
			var sub = dd_dir + "/" + SAVE_SUBDIR
			if not dd.dir_exists(sub):
				if dd.make_dir_recursive(sub) != OK:
					return dd_dir
			return sub
	return ""

func _normalise_dir(raw : String) -> String:
	var out = raw.replace("\\", "/").strip_edges()
	while out.length() > 1 and out.ends_with("/") and not out.ends_with(":/"):
		out = out.substr(0, out.length() - 1)
	return out

func _read_config() -> Dictionary:
	return _read_json_file(_config_path())

func _write_config(cfg : Dictionary) -> bool:
	return _write_json_file(_config_path(), cfg)

# The bridge's own JSON files (config, panel settings). A file that does not
# parse reads as {}.
func _read_json_file(path : String) -> Dictionary:
	var f = File.new()
	if path == "":
		return {}
	# Only a write interrupted between removing the old file and renaming the
	# new one leaves the new one under its temporary name alone (Windows'
	# rename removes the target first); it is complete, so read it.
	if not f.file_exists(path) and f.file_exists(path + ".tmp"):
		path += ".tmp"
	if f.open(path, File.READ) != OK:
		return {}
	var parsed = JSON.parse(f.get_as_text())
	f.close()
	if parsed.error != OK or typeof(parsed.result) != TYPE_DICTIONARY:
		return {}
	return parsed.result

func _write_json_file(path : String, data : Dictionary) -> bool:
	var f = File.new()
	if path == "" or f.open(path + ".tmp", File.WRITE) != OK:
		return false
	f.store_line(JSON.print(data, "\t"))
	f.close()
	return Directory.new().rename(path + ".tmp", path) == OK

func _get_save_directory(req : Dictionary) -> Dictionary:
	var cfg = _read_config()
	var configured = str(cfg.get("save_directory", ""))
	var effective = _save_directory()
	var d = Directory.new()
	var configured_missing = (configured != ""
		and not d.dir_exists(_normalise_dir(configured)))
	var out = { "configured": configured, "effective": effective,
		"exists": effective != "" and d.dir_exists(effective),
		"source": ("setting" if configured != "" and not configured_missing
			else "Dungeondraft's map directory / " + SAVE_SUBDIR),
		"configured_missing": configured_missing,
		"config_file": _config_path() }
	if configured_missing:
		out["note"] = ("the configured save directory no longer exists, so saves go to "
			+ effective + " — set_save_directory with a new path, or \"\" to clear it")
	return _ok(out)

func _set_save_directory(req : Dictionary) -> Dictionary:
	var dir = _normalise_dir(str(req.get("path", "")))
	var cfg = _read_config()
	if dir == "":
		cfg.erase("save_directory")
		if not _write_config(cfg):
			return _err("could not write " + _config_path())
		return _ok({ "cleared": true, "effective": _save_directory() })
	var d = Directory.new()
	if not d.dir_exists(dir):
		return _err("no such directory: " + dir)
	cfg["save_directory"] = dir
	if not _write_config(cfg):
		return _err("could not write " + _config_path())
	return _ok({ "configured": dir, "effective": _save_directory() })

# Validate a caller-supplied map filename. Same shape as _output_path's rules:
# a bare name only, so there is no traversal to reason about and the save
# directory is the only place a map can land.
func _map_filename(raw) -> String:
	var name = str(raw).strip_edges()
	if name == "" or name.begins_with("."):
		return ""
	# All of these are illegal on Windows. Reject them on every platform so a
	# map name accepted on macOS never becomes an editor-save failure on Windows.
	var invalid = ["<", ">", ":", "\"", "/", "\\", "|", "?", "*"]
	for character in invalid:
		if name.find(character) != -1:
			return ""
	if name.ends_with(".") or name.ends_with(" "):
		return ""
	for i in range(name.length()):
		var code = name.ord_at(i)
		if code < 0x20 or code == 0x7F:
			return ""
	var base = name.split(".")[0].strip_edges().to_upper()
	var reserved = ["CON", "PRN", "AUX", "NUL"]
	if base in reserved:
		return ""
	var device_numbers = ["1", "2", "3", "4", "5", "6", "7", "8", "9"]
	if base.length() == 4 and base.substr(0, 3) in ["COM", "LPT"] and base.substr(3, 1) in device_numbers:
		return ""
	if not name.to_lower().ends_with(".dungeondraft_map"):
		name += ".dungeondraft_map"
	if name.to_utf8().size() > 255:
		return ""
	return name

func _save_map(req : Dictionary) -> Dictionary:
	if Global.Editor == null:
		return _err("no Editor available")
	var current = _current_map_file()

	if not req.has("filename") or str(req["filename"]).strip_edges() == "":
		if current == "":
			return _err("this map has no path yet. Pass filename= to save it " +
				"into the configured directory (see get_save_directory); " +
				"saving without one would open a modal Save As dialog that " +
				"freezes the bridge until closed by hand.")
		return _do_save(current, "existing path")

	var name = _map_filename(req["filename"])
	if name == "":
		return _err("'filename' must be a Windows-safe bare name — no path separators, " +
			"reserved devices, illegal characters, or trailing dots/spaces")
	var dir = _save_directory()
	if dir == "":
		return _err("no save directory: set one with set_save_directory")
	var d = Directory.new()
	if not d.dir_exists(dir):
		return _err("save directory does not exist: " + dir)
	var target = dir + "/" + name
	var configured_dir = _normalise_dir(str(_read_config().get("save_directory", "")))
	var fell_back = configured_dir != "" and not d.dir_exists(configured_dir)

	var f = File.new()
	if f.file_exists(target) and target != current and not bool(req.get("overwrite", false)):
		return _err(("'%s' already exists and is not the map you have open " +
			"(%s). Refusing to overwrite a file this session did not create or " +
			"open. Choose another name, or pass overwrite=true if you really " +
			"mean to replace it.") % [name, ("nothing open" if current == "" else current)])

	# Say which directory was used when it is not the one that was configured,
	# so a save landing somewhere unexpected explains itself in the reply.
	return _do_save(target, ("default directory — the configured one is gone"
		if fell_back else "configured directory"))

func _current_map_file() -> String:
	if Global.Editor == null:
		return ""
	var value = Global.Editor.get("CurrentMapFile")
	if value == null:
		return ""
	var text = str(value)
	if text == "Null" or text == "<null>":
		return ""
	return text

# Why a SaveMap call started nothing. The two cases need opposite advice: one is
# worth a retry in a few seconds, the other cannot succeed at all this session.
func _save_not_started_message() -> String:
	if _save_stale_path != "":
		return ("Dungeondraft did not start a save. The previous save (%s) " +
			"started and never finished, which is what a save that crashed " +
			"inside Dungeondraft looks like — and after one of those it refuses " +
			"every save, its own File > Save included. Nothing more can be " +
			"written this session: only a restart recovers, and a restart " +
			"discards every unsaved edit. Stop building and tell the user. The " +
			"last file written was %s (saves_seen %d).") % [_save_stale_path,
			(_last_save_path if _last_save_path != "" else "none"), _saves_seen]
	return ("Dungeondraft did not start a save. It declines while it is " +
		"backing up or busy, so retry in a few seconds. If it keeps declining, " +
		"check get_status.saving and the Dungeondraft log for an exception " +
		"under World.Save.")

func _do_save(path : String, how : String) -> Dictionary:
	if not Global.Editor.has_method("SaveMap"):
		return _err("this build exposes no Editor.SaveMap")
	var previous = _current_map_file()
	Global.Editor.set_CurrentMapFile(path)

	var begins_before = _save_begins
	# Better Terrain Tool flushes its masks only from Dungeondraft's own Save
	# button and menu; a bridge save straight after a change wrote old masks.
	var better_terrain = _better_terrain_ready()
	if better_terrain != null:
		better_terrain._flush_persist()
	Global.Editor.SaveMap(false, null)
	if _signals.has("OnSaveBegin") and _signals.has("OnSaveEnd"):

		if _save_begins == begins_before:
			if previous != "" and previous != path:
				Global.Editor.set_CurrentMapFile(previous)
			return _err(_save_not_started_message())
		return _ok({ "path": path, "via": how, "async": true, "started": true,
			"in_flight": _saving(),
			"note": "poll get_status until saving.in_flight is false, then " +
				"confirm saving.saves_seen rose: that is what proves the file " +
				"was written" })
	return _ok({ "path": path, "via": how, "async": true,
		"note": "Dungeondraft writes the file asynchronously; poll for it " +
			"rather than assuming it is on disk when this returns" })

func _open_map(req : Dictionary) -> Dictionary:
	var path = str(req.get("path", ""))
	if path == "":
		return _err("'path' is required — the .dungeondraft_map file to open")

	if not Global.Editor.has_method("ForceOpenMap"):
		return _err("this build exposes no Editor.ForceOpenMap")

	if not path.to_lower().ends_with(".dungeondraft_map"):
		return _err("open_map opens a .dungeondraft_map file; got " + path)
	var f = File.new()
	if not f.file_exists(path):
		return _err("no such map file: " + path)
	if _unsaved_edits > 0 and req.get("discard_unsaved", false) != true:
		var others = 0
		for session in _unsaved_sessions.keys():
			if str(session) != _current_session:
				others += 1
		return _err(("the open map has %d edit(s) made through the bridge since it " +
			"was last saved%s, and opening another map discards them. Call " +
			"save_map first, or pass discard_unsaved=true to open anyway.")
			% [_unsaved_edits, (", some by %d other session(s)" % others) if others > 0 else ""])
	Global.Editor.ForceOpenMap(path)
	return _ok({ "opening": path, "async": true,
		"note": "loading replaces the current map; unsaved work is lost" })

func _add_water(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var wm = level.get("WaterMesh")
	if wm == null: return _err("this map has no WaterMesh")
	if not wm.has_method("DrawPolygon"):
		return _err("WaterMesh exposes no DrawPolygon on this Dungeondraft build")

	var pts : PoolVector2Array
	if req.has("rect"):
		var r = req["rect"]
		if typeof(r) != TYPE_ARRAY or r.size() < 4:
			return _err("'rect' must be [x, y, w, h]")
		var x = float(r[0]); var y = float(r[1]); var w = float(r[2]); var h = float(r[3])
		if w <= 0.0 or h <= 0.0:
			return _err("'rect' width and height must be positive")
		pts = _points([[x, y], [x + w, y], [x + w, y + h], [x, y + h]])
	else:
		pts = _points(req.get("points", []))
	if pts.size() < 3:
		return _err("water needs a closed outline: 'rect':[x,y,w,h] or 'points' with >= 3 [x,y] pairs")

	var invert = bool(req.get("invert", false))
	var can_restyle = wm.has_method("Save") and wm.has_method("Load") and wm.has_method("UpdateMesh")
	var before := {}
	if can_restyle:
		before = _water_bodies(wm)
	wm.OnDrawingBegin(invert)
	wm.DrawPolygon(pts, invert)
	wm.OnDrawingEnd()
	if wm.has_method("UpdateMesh"):
		wm.UpdateMesh(false)
	elif wm.has_method("QueueUpdate"):
		wm.QueueUpdate()
	var out := { "added": true, "point_count": pts.size(), "inverted": invert }

	if can_restyle and not invert and before.size() > 0:
		var styles := {}
		for ref in before:
			styles[str(before[ref])] = before[ref]
		if styles.size() == 1:
			var style = styles.values()[0]
			if _recolour_water(wm, Color(style[0]), Color(style[1]),
					float(style[2]), {}) > 0:
				out["matched_level_style"] = true
	return _ok(out)

func _add_floor(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var shapes = level.get("FloorShapes")
	if shapes == null: return _err("this map has no FloorShapes")
	if not shapes.has_method("DrawRect"):
		return _err("FloorShapes exposes no DrawRect on this Dungeondraft build")

	var bad_floor_color = _bad_color(req, ["wall_color"])
	if bad_floor_color != null: return bad_floor_color

	var styling = (str(req.get("wall_asset", "")) != "" or str(req.get("wall_color", "")) != ""
		or req.has("smart_tile_id") or req.has("bevel"))
	if styling and Global.Editor.Tools.has("FloorShapeTool"):
		var floor_tool = Global.Editor.Tools["FloorShapeTool"]
		var floor_active := _enable_tool("FloorShapeTool", floor_tool)
		if req.has("smart_tile_id"):
			floor_tool.set("SmartTileId", int(req["smart_tile_id"]))
		if req.has("bevel"):
			floor_tool.set("Bevel", bool(req["bevel"]))
		if str(req.get("wall_asset", "")) != "":
			var wall_tex = _asset_tex("Walls", req["wall_asset"])
			if wall_tex == null:
				# Hand the tool back before bailing out, or the UI is left
				# holding a tool this handler enabled.
				_release_tool(floor_tool, floor_active)
				return _err("could not load wall asset: " + str(req.get("wall_asset")))
			floor_tool.set("WallTexture", wall_tex)
		if str(req.get("wall_color", "")) != "" and floor_tool.has_method("SetWallColor"):

			floor_tool.SetWallColor(_color(req["wall_color"], Color(1, 1, 1)))
		_release_tool(floor_tool, floor_active)

	var invert = bool(req.get("invert", false))
	var drew = ""
	if req.has("rect"):
		var r = req["rect"]
		if typeof(r) != TYPE_ARRAY or r.size() < 4:
			return _err("'rect' must be [x, y, w, h]")
		var w = float(r[2]); var h = float(r[3])
		if w <= 0.0 or h <= 0.0:
			return _err("'rect' width and height must be positive")
		shapes.DrawRect(Rect2(float(r[0]), float(r[1]), w, h), invert)
		drew = "rect"
	else:
		var pts = _points(req.get("points", []))
		if pts.size() < 3:
			return _err("a floor needs 'rect':[x,y,w,h] or 'points' with >= 3 [x,y] pairs")
		shapes.DrawPolygon(pts, invert)
		drew = "polygon"

	# Outlines are what give a floor its border edge; without this the shape is
	# there but reads as a flat fill.
	if shapes.has_method("FinalizeOutlines"):
		shapes.FinalizeOutlines()
	return _ok({ "added": true, "shape": drew, "inverted": invert })

# Read actual cave rasters. Counts are bounded by the native map raster size.
func _get_cave(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var cave = level.get("CaveMesh")
	if cave == null: return _err("cave mesh unavailable")
	var bm = cave.get_Bitmap()
	var entrances = cave.get("entranceBitmap")
	if not (bm is BitMap) or not (entrances is BitMap): return _err("cave bitmaps unavailable")
	var size = bm.get_size()
	if size != entrances.get_size(): return _err("cave bitmap sizes do not match")
	if size.x * size.y > 4000000: return _err("cave raster exceeds inspection budget")
	var floor_cells = 0
	var entrance_cells = 0
	for y in range(int(size.y)):
		for x in range(int(size.x)):
			var cell = Vector2(x, y)
			if bm.get_bit(cell): floor_cells += 1
			if entrances.get_bit(cell): entrance_cells += 1
	return _ok({ "level_id": level.ID, "bitmap_size": [int(size.x), int(size.y)],
		"cell_size_woxels": cave.get_CellSize(), "floor_cells": floor_cells,
		"entrance_cells": entrance_cells, "ground_color": "#" + _html(cave.get_GroundColor(), false),
		"wall_color": "#" + _html(cave.get_WallColor(), false) })

# A bounded circular blast mask removes cave border art without carving floor.
func _set_cave_entrance(req : Dictionary) -> Dictionary:
	for key in ["x", "y", "radius"]:
		var value = req.get(key, 256.0 if key == "radius" else null)
		if not (typeof(value) in [TYPE_INT, TYPE_REAL]): return _err(key + " must be a finite number")
		if is_nan(float(value)) or is_inf(float(value)): return _err(key + " must be finite")
	var radius = float(req.get("radius", 256.0))
	if radius <= 0 or radius > 2048: return _err("radius must be greater than 0 and at most 2048 woxels")
	if typeof(req.get("open", true)) != TYPE_BOOL: return _err("open must be a boolean")
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var dims = Global.World.WoxelDimensions
	var pos = Vector2(float(req["x"]), float(req["y"]))
	if pos.x < 0 or pos.y < 0 or pos.x > dims.x or pos.y > dims.y:
		return _err("entrance centre must be inside the map")
	var cave = _cave_mesh()
	if cave == null: return _err("cave mesh unavailable")
	var bm = cave.get_Bitmap()
	var entrances = cave.get("entranceBitmap")
	if not (bm is BitMap) or not (entrances is BitMap) or bm.get_size() != entrances.get_size():
		_release_tool_named("CaveBrush")
		return _err("cave bitmaps unavailable or sizes do not match")
	var size = bm.get_size()
	var cell_size = cave.get_CellSize()
	if cell_size <= 0:
		_release_tool_named("CaveBrush")
		return _err("invalid cave cell size")
	var rad = max(int(round(radius / cell_size)), 1)
	if rad > 128:
		_release_tool_named("CaveBrush")
		return _err("entrance exceeds raster edit budget")
	var edited = entrances.duplicate(true)
	var centre = _cave_cell(cave, pos)
	var changed = 0
	for y in range(max(int(centre.y) - rad, 0), min(int(centre.y) + rad + 1, int(size.y))):
		for x in range(max(int(centre.x) - rad, 0), min(int(centre.x) + rad + 1, int(size.x))):
			var cell = Vector2(x, y)
			if cell.distance_to(centre) <= rad and edited.get_bit(cell) != req.get("open", true):
				edited.set_bit(cell, req.get("open", true))
				changed += 1
	if changed > 0:
		cave.SetEntranceBitmap(edited)
		cave.FinalizeMeshAndBorders()
		cave.UpdateMesh()
	_release_tool_named("CaveBrush")
	return _ok({ "open": req.get("open", true), "changed_cells": changed,
		"radius_cells": rad, "bitmap_size": [int(size.x), int(size.y)] })

func _dig_cave(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	# Everything is checked before the brush is borrowed or the cave changes.
	var radius = req.get("radius", 256.0)
	if not (typeof(radius) in [TYPE_INT, TYPE_REAL]) or is_nan(float(radius)) \
			or float(radius) <= 0 or float(radius) > 2048:
		return _err("radius must be greater than 0 and at most 2048 woxels")
	var tex = null
	if str(req.get("texture", "")) != "":
		tex = _asset_tex("Caves", req["texture"])
		if tex == null:
			return _err(("'%s' is not a Caves asset; take one from " +
				"list_assets(category='Caves'). Nothing was dug.") % str(req["texture"]))
	var raw_points = req.get("points", null)
	if raw_points != null:
		if typeof(raw_points) != TYPE_ARRAY or raw_points.empty():
			return _err("provide 'points':[[x,y]...] or x/y")
		if raw_points.size() > MAX_STROKE_POINTS:
			return _err("'points' is capped at %d per stroke; split a longer tunnel" % MAX_STROKE_POINTS)
		if _points(raw_points).size() != raw_points.size():
			return _err("every entry of 'points' must be an [x, y] pair")

	var cave = _cave_mesh()
	if cave == null: return _err("cave brush/mesh unavailable")
	var out = _dig_cave_with(req, cave, tex, raw_points, float(radius))
	# _cave_mesh enabled the brush to reach the mesh; release it on every path.
	_release_tool_named("CaveBrush")
	return out

func _dig_cave_with(req : Dictionary, cave, tex, raw_points, radius : float) -> Dictionary:
	var bad_cave_color = _bad_color(req, ["ground_color", "wall_color"])
	if bad_cave_color != null: return bad_cave_color
	if not cave.has_method("get_Bitmap") or not cave.has_method("SetBitmap"):
		return _err("cave mesh missing BitMap API")
	var bm = cave.call("get_Bitmap")
	if bm == null:
		return _err("cave bitmap is null")
	var size = bm.call("get_size")
	var cs = cave.call("get_CellSize")
	if cs <= 0:
		return _err("invalid cave cell size")
	var rad_cells = max(int(round(radius / cs)), 1)

	# Path -> cell-space points.
	var pts := []
	if raw_points != null:
		for p in raw_points:
			pts.append(_cave_cell(cave, Vector2(float(p[0]), float(p[1]))))
	else:
		pts.append(_cave_cell(cave, _xy(req, Global.World.WoxelDimensions * 0.5)))

	# A dab per point plus each segment's capsule. Stamping a full disc at
	# every cell step was (2r+1)^2 x length, unbounded in r.
	var spans := []
	var work := 0
	for cell in pts:
		spans.append(_capsule_rows(cell, cell, rad_cells, 0.0, size))
	for i in range(pts.size() - 1):
		spans.append(_capsule_rows(pts[i], pts[i + 1], rad_cells, 0.0, size))
	for rows in spans:
		for row in rows:
			work += row[2] - row[1] + 1
	if work > STROKE_WORK_BUDGET:
		return _err(("this stroke would test %d cave cells, over the %d one call " +
			"may spend on the editor thread. Use a smaller radius or fewer, " +
			"shorter segments, or split it into several dig_cave calls. Nothing " +
			"was dug.") % [work, STROKE_WORK_BUDGET])

	# Optional cave tints / floor texture (apply before the mesh rebuild).
	if str(req.get("ground_color", "")) != "" and cave.has_method("SetGroundColor"):
		cave.call("SetGroundColor", _color(req["ground_color"], Color(0.5, 0.5, 0.45)))
	if str(req.get("wall_color", "")) != "" and cave.has_method("SetWallColor"):
		cave.call("SetWallColor", _color(req["wall_color"], Color(0.5, 0.5, 0.45)))
	if tex != null and cave.has_method("SetFloorTexture"):
		cave.call("SetFloorTexture", tex)

	var value = bool(req.get("value", req.get("dig", true)))
	var n := 0
	var np = pts.size()
	for i in range(spans.size()):
		# The first np spans are the dabs at each point, then the segments.
		var a = pts[i] if i < np else pts[i - np]
		var b = a if i < np else pts[i - np + 1]
		for row in spans[i]:
			for ix in range(row[1], row[2] + 1):
				var cell = Vector2(ix, row[0])
				if _dist_point_segment(cell, a, b) <= rad_cells:
					bm.call("set_bit", cell, value)
					if i < np:
						n += 1

	cave.call("SetBitmap", bm)
	if cave.has_method("FinalizeMeshAndBorders"):
		cave.call("FinalizeMeshAndBorders")
	cave.call("UpdateMesh")
	return _ok({
		"dug": value, "cells_painted": n, "radius_cells": rad_cells,
		"points": pts.size(), "bitmap_size": [int(size.x), int(size.y)],
	})

func _clear_caves(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var cave = _cave_mesh()
	if cave == null: return _err("cave brush/mesh unavailable")
	var method = ""
	if cave.has_method("Clear"):
		cave.call("Clear")
		method = "Clear"
	elif cave.has_method("get_Bitmap") and cave.has_method("SetBitmap"):
		var bm = cave.call("get_Bitmap")
		if bm != null:
			var size = bm.call("get_size")
			for iy in range(int(size.y)):
				for ix in range(int(size.x)):
					bm.call("set_bit", Vector2(ix, iy), false)
			cave.call("SetBitmap", bm)
			method = "zero_bitmap"
	else:
		return _err("cave mesh missing Clear/BitMap API")
	if cave.has_method("FinalizeMeshAndBorders"):
		cave.call("FinalizeMeshAndBorders")
	cave.call("UpdateMesh")
	return _ok({ "cleared": true, "method": method })

func _list_elements(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null:
		return _err("no map open")
	var kind = req.get("kind", "objects")
	if not COLLECTIONS.has(kind):
		return _err("unknown kind '%s' (one of: %s)" % [kind, COLLECTIONS.keys()])
	var limit = int(req.get("limit", 200))
	var offset = int(req.get("offset", 0))
	if offset < 0:
		offset = 0
	var out := []

	var total := 0

	if kind == "portals":
		for wall in level.Walls.get_children():
			var wp = wall.get("Portals")
			if wp == null:
				continue
			for portal in wp:
				total += 1
				if total > offset and out.size() < limit:
					out.append(_describe_wall_portal(portal, wall))
	# Points are off unless asked for: this map has 844 paths, and returning
	# every polyline would bury the listing in tens of thousands of coordinates.
	var want_points = bool(req.get("include_points", false))
	var want_opaque = bool(req.get("include_bounds", false))
	for node in _real_children(level, kind):
		total += 1
		if total > offset and out.size() < limit:
			out.append(_describe(node, want_points, want_opaque))
	return _ok({ "kind": kind, "count": out.size(), "total": total,
		"offset": offset, "truncated": (offset + out.size()) < total,
		"elements": out })

func _get_composition_snapshot() -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null:
		return _err("no map open")
	var size = Global.World.WoxelDimensions
	var aggregate = _new_spatial_summary()
	var by_kind := {}
	for kind in COLLECTIONS:
		var summary = _new_spatial_summary()
		if kind == "portals":

			for wall in level.Walls.get_children():
				var wall_portals = wall.get("Portals")
				if wall_portals == null:
					continue
				for portal in wall_portals:
					_snapshot_add_node(summary, aggregate, portal, size)
		for node in _real_children(level, kind):
			_snapshot_add_node(summary, aggregate, node, size)
		by_kind[kind] = _finish_spatial_summary(summary)
	return _ok({
		"level_id": level.ID,
		"map_size_woxels": _vec(size),
		"grid": {
			"columns": 3, "rows": 3,
			"occupied_cells": _occupied_cells(aggregate["occupied_cells"]),
		},
		"by_kind": by_kind,
	})

func _new_spatial_summary() -> Dictionary:
	return { "count": 0, "bounds": null, "occupied_cells": {} }

func _snapshot_add_node(summary : Dictionary, aggregate : Dictionary, node, size : Vector2) -> void:
	summary["count"] += 1
	var points = node.get("Points")
	if points != null and points.size() > 0:
		for point in points:
			if point is Vector2:
				var world_point = node.to_global(point) if node is Node2D else point
				_snapshot_add_point(summary, aggregate, world_point, size)
		return
	var position = node.get("position")
	if node is Control:
		position = node.rect_position
	if position is Vector2:
		_snapshot_add_point(summary, aggregate, position, size)

func _snapshot_add_point(summary : Dictionary, aggregate : Dictionary, point : Vector2, size : Vector2) -> void:
	_extend_spatial_bounds(summary, point)
	_extend_spatial_bounds(aggregate, point)
	var cell = _composition_cell(point, size)
	if cell != "":
		summary["occupied_cells"][cell] = true
		aggregate["occupied_cells"][cell] = true

func _extend_spatial_bounds(summary : Dictionary, point : Vector2) -> void:
	var bounds = summary["bounds"]
	if bounds == null:
		summary["bounds"] = [point.x, point.y, point.x, point.y]
		return
	bounds[0] = min(float(bounds[0]), point.x)
	bounds[1] = min(float(bounds[1]), point.y)
	bounds[2] = max(float(bounds[2]), point.x)
	bounds[3] = max(float(bounds[3]), point.y)
	summary["bounds"] = bounds

func _composition_cell(point : Vector2, size : Vector2) -> String:
	if size.x <= 0.0 or size.y <= 0.0 or point.x < 0.0 or point.y < 0.0 \
			or point.x >= size.x or point.y >= size.y:
		return ""
	var column = min(2, int(point.x / (size.x / 3.0)))
	var row = min(2, int(point.y / (size.y / 3.0)))
	return "r%dc%d" % [row + 1, column + 1]

func _occupied_cells(cells : Dictionary) -> Array:
	var out := []
	for row in range(1, 4):
		for column in range(1, 4):
			var cell = "r%dc%d" % [row, column]
			if cells.has(cell):
				out.append(cell)
	return out

func _finish_spatial_summary(summary : Dictionary) -> Dictionary:
	return {
		"count": summary["count"],
		"bounds": summary["bounds"],
		"occupied_cells": _occupied_cells(summary["occupied_cells"]),
	}

func _describe_wall_portal(portal, wall) -> Dictionary:
	var pos = portal.get("position")
	if pos == null or not (pos is Vector2):
		pos = Vector2()
	var tangent = portal.get("Direction")
	if tangent == null or not (tangent is Vector2) or tangent.length() < 0.001:
		tangent = Vector2(1, 0)
	else:
		tangent = tangent.normalized()
	# Outward normal = tangent rotated 90 degrees, flipped to face away from the
	# wall's centroid (which is inside the enclosed room for a building loop).
	var normal = Vector2(-tangent.y, tangent.x)
	var centroid = _wall_centroid(wall)
	if centroid != null and (pos - centroid).dot(normal) < 0.0:
		normal = -normal
	var d := {
		"id": _id(portal), "kind": "wall_portal", "wall_id": _id(wall),
		"position": _vec(pos), "normal": _vec(normal),
		"facing": rad2deg(normal.angle()),
		# The portal's own direction along the wall, flip included. A Universal
		# VTT export's `rotation` is this angle (48 of 48 on a real map); the
		# outward normal above is derived and loses which way the door hangs.
		"direction": _vec(tangent),
		"closed": bool(portal.get("Closed")),
	}
	var r = portal.get("Radius")
	if r != null:
		d["radius"] = float(r)
	var tex = portal.get("Texture")
	if tex != null and tex is Texture:
		d["asset"] = tex.resource_path
	return d

# Mean of a wall's points — used to orient a portal's normal outward. Returns
# null for a wall with no usable points.
func _wall_centroid(wall):
	var pts = wall.get("Points")
	if pts == null or pts.size() == 0:
		return null
	var sum = Vector2()
	for p in pts:
		sum += p
	return sum / pts.size()

func _get_element(req : Dictionary) -> Dictionary:
	var node = _resolve(req)
	if node == null:
		return _err("no element with id " + str(req.get("id")))
	var out = _describe(node, true, true)
	var effects = _patch_node_effects(node)
	if not effects.empty():
		out["unofficial_patch_effects"] = effects
	if _soft_shadows_info().loaded:
		var shadow = _soft_shadow_saved(node)
		if shadow != null:
			out["soft_shadow"] = shadow
	var door = _animated_door_saved(node)
	if door != null:
		out["animated_door"] = _animated_door_public(door)
	return _ok(out)

func _list_levels() -> Dictionary:
	var out := []
	var levels = Global.World.levels
	for i in range(levels.size()):
		var lv = levels[i]
		out.append({ "index": i, "id": lv.ID, "label": lv.Label })

	var current = Global.World.GetCurrentLevel()
	if current == null:
		return _err("no current level")
	var current_id = current.ID
	var current_index = -1
	for i in range(out.size()):
		if out[i]["id"] == current_id:
			current_index = i
			break
	if current_index == -1:
		return _err("current level id %d matches no level in %s" % [current_id, str(out)])
	return _ok({ "current_level_id": current_id, "current_index": current_index,
		"levels": out })

func _delete_level(req : Dictionary) -> Dictionary:
	if not req.has("id"):
		return _err("'id' is required — a level id from list_levels")
	var id = int(req["id"])
	# A map with no levels has nothing to draw on and no UI path back, so this
	# refuses rather than leaving the editor in a state the user cannot undo.
	if Global.World.levels.size() <= 1:
		return _err("refusing to delete the only level — a map must keep at least one")
	var lv = _level_by_id(id)
	if lv == null:
		return _err("no level with id %d" % id)
	var label = str(lv.Label)
	# A selection must not outlive the nodes it holds; see _detach_node.
	_clear_selection()
	Global.World.DeleteLevel(lv)
	_rearm_active_tool()
	# History may point into the freed level; undoing into it registered ids
	# for elements on no level.
	return _ok({ "deleted_id": id, "label": label,
		"level_count": Global.World.levels.size(),
		"history_cleared": _forget_history(),
		"note": "not undoable through this bridge; undo history was cleared" })

const IMPORT_STAGING_KEEP := 100
const PNG_MAX_BYTES := 33554432
const PNG_MAX_SIDE := 8192
const PNG_MAX_PIXELS := 16000000

func _import_image(req : Dictionary) -> Dictionary:
	var bad_sort = _bad_sorting(req)
	if bad_sort != null: return bad_sort
	var bad_layer = _bad_layer(req)
	if bad_layer != null: return bad_layer
	for key in ["x", "y", "width", "rotation", "height"]:
		if key == "height" and not req.has(key): continue
		var value = req.get(key, 0.0)
		if not (typeof(value) in [TYPE_INT, TYPE_REAL]) or is_nan(float(value)) or is_inf(float(value)):
			return _err(key + " must be finite")
		if key in ["width", "height"] and float(value) <= 0:
			return _err(key + " must be positive")
	var path = str(req.get("path", ""))
	if not path.is_abs_path() or path.begins_with("res://") or path.begins_with("user://") or path.get_extension().to_lower() != "png":
		return _err("path must be an absolute local PNG path")
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var object_tool = Global.Editor.Tools.get("ObjectTool")
	if object_tool == null or not object_tool.has_method("EmbedObject"):
		return _err("this Dungeondraft version has no native EmbedObject")
	if not ClassDB.can_instance("HashingContext"):
		return _err("this build cannot hash the image")
	var f = File.new()
	if f.open(path, File.READ) != OK: return _err("cannot read PNG")
	var length = f.get_len()
	if length < 24 or length > PNG_MAX_BYTES:
		f.close()
		return _err("PNG must be between 24 bytes and 32 MiB")
	var bytes = f.get_buffer(length)
	f.close()
	# Read the size from IHDR before decoding, so an oversized image is
	# refused before anything is allocated for it.
	if bytes.subarray(0, 7).hex_encode() != "89504e470d0a1a0a" or bytes.subarray(12, 15).get_string_from_ascii() != "IHDR":
		return _err("invalid PNG header")
	var pw = 0
	var ph = 0
	for i in range(4):
		pw = pw * 256 + int(bytes[16 + i])
		ph = ph * 256 + int(bytes[20 + i])
	if pw < 1 or ph < 1 or pw > PNG_MAX_SIDE or ph > PNG_MAX_SIDE or pw * ph > PNG_MAX_PIXELS:
		return _err("PNG exceeds 8192 pixels per side or 16 million pixels")
	var img = Image.new()
	if img.load_png_from_buffer(bytes) != OK or img.is_empty(): return _err("invalid PNG image")
	var digest = ClassDB.instance("HashingContext")
	digest.start(HASH_SHA256)
	digest.update(bytes)
	var folder = _state_directory().plus_file("imported_images")
	var directory = Directory.new()
	if directory.make_dir_recursive(folder) != OK: return _err("cannot create import staging directory")
	var hashed = digest.finish().hex_encode()

	var held = Engine.get_meta(META_EMBEDDED) if Engine.has_meta(META_EMBEDDED) else {}
	var stem = "%s-p%d" % [hashed, OS.get_process_id()]
	var staged = ""
	for n in range(1000):
		var candidate = folder.plus_file(stem + ("" if n == 0 else "-%d" % n) + ".png")
		if _imported_here.has(candidate) or not held.has(candidate):
			staged = candidate
			break
	if staged == "": return _err("no free name to stage the PNG under; restart Dungeondraft")
	var staging_error = _stage_png(staged, bytes)
	if staging_error != "": return _err(staging_error)
	var prop = _embed_png(level, object_tool, staged)
	if prop == null: return _err("native image import created no object")
	if not str(prop.Texture.resource_path).begins_with("embedded://"):
		level.Objects.RemoveFromSearchTable(prop)
		prop.queue_free()
		return _err("Dungeondraft could not name the imported texture, so the map would not save its image; no object was imported")
	_imported_here[staged] = true
	held[staged] = true
	Engine.set_meta(META_EMBEDDED, held)
	_mark_saveable(prop)
	level.Objects.RemoveFromSearchTable(prop)
	prop.z_index = int(req.get("layer", DEFAULT_OBJECT_LAYER))
	var under = int(req.get("sorting", 0)) == 1
	if under: level.Objects.move_child(prop, 0)
	level.Objects.AddToSearchTable(prop, under)
	prop.position = Vector2(float(req.get("x", 0)), float(req.get("y", 0)))
	var width = float(req.get("width", 256))
	var height = float(req.get("height", width * ph / pw))
	prop.scale = Vector2(width / pw, height / ph)
	prop.rotation = deg2rad(float(req.get("rotation", 0)))
	_apply_block_light(prop, bool(req.get("block_light", false)))
	_prune_import_staging(folder, staged)
	return _ok({ "id": _id(prop), "position": _vec(prop.position), "layer": prop.z_index,
		"size": [width, height], "texture_size": [pw, ph], "embedded": true,
		"asset": prop.Texture.resource_path })

# Staged paths this bridge instance has imported. The bridge is loaded again
# for every map, so this is "imported into the map that is open now".
var _imported_here := {}

func _stage_png(path : String, bytes : PoolByteArray) -> String:
	var f = File.new()
	if f.open(path, File.WRITE) != OK: return "cannot stage PNG"
	f.store_buffer(bytes)
	f.flush()
	var write_error = f.get_error()
	f.close()
	return "" if write_error == OK else "could not finish staging PNG; no object was imported"

# The object EmbedObject added, found by what was not there before.
func _embed_png(level, object_tool, staged : String):
	var before = {}
	for child in level.Objects.get_children():
		before[child.get_instance_id()] = true
	object_tool.EmbedObject(staged)
	for child in level.Objects.get_children():
		if not before.has(child.get_instance_id()): return child
	return null

func _prune_import_staging(folder : String, keep : String) -> void:
	var directory = Directory.new()
	if directory.open(folder) != OK: return
	var paths = []
	var times = []
	var f = File.new()
	directory.list_dir_begin(true, true)
	var name = directory.get_next()
	while name != "":
		var full = folder.plus_file(name)
		if not directory.current_is_dir() and name.get_extension() == "png" and full != keep:
			paths.append(full)
			times.append(f.get_modified_time(full))
		name = directory.get_next()
	directory.list_dir_end()

	while paths.size() >= IMPORT_STAGING_KEEP:
		var oldest = 0
		for i in range(1, times.size()):
			if times[i] < times[oldest]: oldest = i
		directory.remove(paths[oldest])
		paths.remove(oldest)
		times.remove(oldest)

func _place_object(req : Dictionary) -> Dictionary:
	var light_spec = req.get("light", null)
	if light_spec == null:
		return _place_one_object(req)
	var bad_light = _bad_light_spec(light_spec)
	if bad_light != "":
		return _err("light: " + bad_light)
	var res = _place_one_object(req)
	if not res.get("ok", false):
		return res
	var light_req = light_spec.duplicate()
	var pos = res["result"]["position"]
	light_req["x"] = pos[0]
	light_req["y"] = pos[1]
	var lit = _add_light(light_req)
	if not lit.get("ok", false):
		var removed = _rollback_created(int(res["result"]["id"]))
		return _err(("the light could not be made (%s); the object %s") % [str(lit.get("error")),
			"was removed again" if removed else ("(id %d) is still on the map" % int(res["result"]["id"]))])
	res["result"]["light_id"] = lit["result"]["id"]
	return res

# Why a light entry cannot be made, or "". Checked before anything is created.
func _bad_light_spec(spec) -> String:
	if typeof(spec) != TYPE_DICTIONARY:
		return "must be an object like {color, energy, range}"
	var bad = _bad_color(spec, ["color"])
	if bad != null:
		return str(bad.get("error"))
	var asset = str(spec.get("asset", ""))
	if asset != "" and _asset_tex("Lights", asset) == null:
		return "'%s' is not a Lights asset; take one from list_assets(category='Lights')" % asset
	return ""

# The first read-only refusal an object request meets, or null. Both
# _place_one_object and the dry run use it, so they never disagree.
func _object_refusal(req : Dictionary):
	var refusal = _refuse_modulate(req)
	if refusal != null: return refusal
	refusal = _bad_sorting(req)
	if refusal != null: return refusal
	refusal = _bad_layer(req)
	if refusal != null: return refusal
	return _bad_color(req, ["color", "modulate"])

func _place_one_object(req : Dictionary) -> Dictionary:
	var refusal = _object_refusal(req)
	if refusal != null: return refusal
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var tex = _asset_tex("Objects", req.get("asset", ""))
	if tex == null: return _err("could not load object asset: " + str(req.get("asset")))

	var wants_color = req.has("color") and str(req.get("color", "")) != ""
	if wants_color:
		return _place_object_tinted(req, level, tex)

	var prop = _new_object(level, int(req.get("sorting", 0)),
		int(req.get("layer", DEFAULT_OBJECT_LAYER)))
	prop.SetTexture(tex)
	prop.position = _xy(req, Global.World.WoxelDimensions * 0.5)
	var s = float(req.get("scale", 1.0))
	prop.scale = Vector2(s, s)
	prop.rotation = deg2rad(float(req.get("rotation", 0.0)))
	var out = { "id": _id(prop), "position": _vec(prop.position) }

	out["layer"] = prop.z_index
	out["sorting"] = int(req.get("sorting", 0))
	if req.has("block_light"):
		# Same implementation as modify_object: placing with block_light FALSE
		# used to call UpdateOccluders anyway, which rebuilt the occluders and
		# re-enabled exactly what the caller had asked to turn off.
		_apply_block_light(prop, bool(req["block_light"]))
		out["block_light"] = bool(prop.get("BlockLight"))

	var mask = _mask_fraction(tex)
	if mask > 0.0:
		out["colorable"] = true
		out["mask_fraction"] = stepify(mask, 0.01)

		if mask >= MASK_DOMINANT:
			out["note"] = ("this asset has an unpainted colour mask and will render " +
				"flat RED. Colour is baked at placement, so re-place it with " +
				"color=\"#rrggbb\" — modify_object cannot repaint it. " +
				COLORABLE_DEFAULT_HINT)
		else:
			out["note"] = ("%d%% of this asset is a colour mask, which shows red " +
				"untinted. Look before replacing it: colour is baked at placement.") \
				% int(round(mask * 100.0))
	return _ok(out)

# Why one place_objects entry cannot be placed, or {} if it can. "error" is the
# text that follows "objects[i]"; "tail" is what place_objects adds to it.
# verdicts caches each asset's check across the batch.
func _object_entry_problem(item, verdicts : Dictionary) -> Dictionary:
	if typeof(item) != TYPE_DICTIONARY:
		return { "error": " must be an object with at least an 'asset'", "tail": "" }
	# The same read-only refusals _place_one_object makes, so a dry run never
	# says would_place for an entry the real batch refuses.
	var refusal = _object_refusal(item)
	if refusal != null:
		var tail = "" if _refuse_modulate(item) != null else ", so nothing was placed"
		return { "error": ": %s" % refusal["error"], "tail": tail }
	var asset = str(item.get("asset", ""))
	if asset == "":
		return { "error": " has no 'asset'", "tail": "" }
	if not verdicts.has(asset):
		verdicts[asset] = _objects_asset_problem(asset)
	if verdicts[asset] != "":
		return { "error": ": '%s' %s" % [asset, verdicts[asset]],
			"tail": ", so nothing was placed. Take paths from list_assets(category='Objects')." }
	if item.get("light", null) != null:
		var bad_light = _bad_light_spec(item["light"])
		if bad_light != "":
			return { "error": ".light: %s" % bad_light, "tail": ", so nothing was placed" }
	return {}

# place_objects(dry_run=True): every entry's problem and how many lie off the
# map, placing nothing. A command of its own, never a flag on place_objects, so
# that a bridge too old to know it refuses instead of placing the batch.
func _check_objects(req : Dictionary) -> Dictionary:
	var items = req.get("objects", [])
	if typeof(items) != TYPE_ARRAY or items.empty():
		return _err("'objects' must be a non-empty array of {asset, x, y, ...} entries")
	if items.size() > MAX_FILE_BATCH_ITEMS:
		return _err("'objects' is capped at %d per call" % MAX_FILE_BATCH_ITEMS)
	if Global.World.GetCurrentLevel() == null:
		return _err("no map open")

	var dims = Global.World.WoxelDimensions
	var verdicts := {}
	var problems := []
	var off_map := 0
	for i in range(items.size()):
		var bad = _object_entry_problem(items[i], verdicts)
		if not bad.empty():
			problems.append({ "index": i, "error": bad["error"] })
		var item = items[i]
		if typeof(item) == TYPE_DICTIONARY and item.has("x") and item.has("y") \
				and typeof(item["x"]) in [TYPE_INT, TYPE_REAL] \
				and typeof(item["y"]) in [TYPE_INT, TYPE_REAL]:
			var x = float(item["x"])
			var y = float(item["y"])
			if x < 0.0 or y < 0.0 or x > float(dims.x) or y > float(dims.y):
				off_map += 1
	return _ok({ "would_place": items.size() - problems.size(), "problems": problems,
		"out_of_bounds": off_map })

func _place_objects(req : Dictionary) -> Dictionary:
	var items = req.get("objects", [])
	if typeof(items) != TYPE_ARRAY or items.empty():
		return _err("'objects' must be a non-empty array of {asset, x, y, ...} entries")
	var compact = bool(req.get("compact", false))
	var cap = MAX_FILE_BATCH_ITEMS if compact else MAX_BATCH_ITEMS
	if items.size() > cap:
		return _err("'objects' is capped at %d per call" % cap)
	if Global.World.GetCurrentLevel() == null:
		return _err("no map open")

	var verdicts := {}
	for i in range(items.size()):
		var bad = _object_entry_problem(items[i], verdicts)
		if not bad.empty():
			return _err("objects[%d]%s%s" % [i, bad["error"], bad["tail"]])

	var placed := []
	for i in range(items.size()):
		var res = _place_object(items[i])
		if not res.get("ok", false):
			# Roll back, so the batch is all-or-nothing like scatter_objects.
			var stuck := []
			for made in placed:
				for made_id in [made["id"], made.get("light_id", null)]:
					if made_id != null and not _rollback_created(int(made_id)):
						stuck.append(int(made_id))
			if stuck.empty():
				return _err(("objects[%d] failed after %d placement(s), all of which were " +
					"removed — nothing remains on the map. Cause: %s")
					% [i, placed.size(), str(res.get("error"))])
			return _err(("objects[%d] failed after %d placement(s); %d could NOT be removed " +
				"(ids %s) and are still on the map — delete them before retrying. " +
				"Cause: %s") % [i, placed.size(), stuck.size(), str(stuck),
				str(res.get("error"))])
		var out = res["result"]
		var entry := { "id": int(out["id"]), "position": out["position"] }
		# Carry the per-item warnings that matter for the next decision: a
		# colourable asset placed without a colour is a flat red shape, and
		# colour cannot be added afterwards.
		if out.get("colorable", false):
			if float(out.get("mask_fraction", 1.0)) >= MASK_DOMINANT:
				entry["colorable"] = true
			else:
				entry["partly_masked"] = true
		if out.has("layer"):
			entry["layer"] = out["layer"]
		if out.has("light_id"):
			entry["light_id"] = out["light_id"]
		placed.append(entry)

	var colorable := []
	var partial := []
	for entry in placed:
		if entry.get("colorable", false):
			colorable.append(entry["id"])
		elif entry.get("partly_masked", false):
			partial.append(entry["id"])
			entry.erase("partly_masked")
	var out_note = ""
	if not colorable.empty():
		out_note = ("ids %s were placed from colourable assets with no color= and " +
			"render flat RED. Colour is baked at placement: delete them and place " +
			"again with color=\"#rrggbb\". %s") % [str(colorable), COLORABLE_DEFAULT_HINT]

	var partial_note = ""
	if not partial.empty():
		var shown_partial = partial.slice(0, 19) if partial.size() > 20 else partial
		partial_note = ("ids %s%s have a small colour mask that shows red without " +
			"color=. Look before replacing them.") \
			% [str(shown_partial), " ..." if partial.size() > 20 else ""]
	if compact:
		# Counts and id ranges, not an entry per object: echoing 600 entries
		# back is the token cost the file path exists to avoid.
		var shown = colorable.slice(0, 19) if colorable.size() > 20 else colorable
		if not colorable.empty():
			out_note = ("%d object(s) were placed from colourable assets with no " +
				"color= and render flat RED (ids %s%s). Colour is baked at " +
				"placement: delete them and place again with color=\"#rrggbb\". %s") \
				% [colorable.size(), str(shown), " ..." if colorable.size() > 20 else "",
					COLORABLE_DEFAULT_HINT]
		return _ok({ "placed": placed.size(), "id_ranges": _id_ranges(_ids_of(placed)),
			"colorable_without_color": colorable.size(), "undoable": true,
			"note": (out_note + " " + partial_note).strip_edges() })
	return _ok({ "placed": placed.size(), "objects": placed,
		"ids": _ids_of(placed), "undoable": true, "note": (out_note + " " + partial_note).strip_edges() })

# [[first, last], ...] for runs of consecutive ids, in placement order.
func _id_ranges(ids : Array) -> Array:
	var out := []
	for id in ids:
		if not out.empty() and int(out[-1][1]) + 1 == int(id):
			out[-1][1] = int(id)
		else:
			out.append([int(id), int(id)])
	return out

func _ids_of(entries : Array) -> Array:
	var out := []
	for entry in entries:
		out.append(entry["id"])
	return out

# Colour-bearing placement through ObjectTool. Kept separate so the common,
# uncoloured path stays direct and cheap.
func _place_object_tinted(req : Dictionary, level, tex) -> Dictionary:
	if not Global.Editor.Tools.has("ObjectTool"):
		return _err("colour requires ObjectTool, which this build does not expose")
	var otool = Global.Editor.Tools["ObjectTool"]
	if not (otool.has_method("Enable") and otool.has_method("set_Texture") and otool.has_method("get_Preview")):
		return _err("ObjectTool lacks Enable/set_Texture/get_Preview; cannot place a tinted object")

	var was_active := _enable_tool("ObjectTool", otool)
	otool.set_Texture(tex)
	var preview = otool.get_Preview()
	if preview == null:
		_release_tool(otool, was_active)
		return _err("ObjectTool exposed no Preview; cannot place a tinted object")
	if not preview.has_method("SetCustomColor"):
		_release_tool(otool, was_active)
		return _err("this asset's Preview exposes no SetCustomColor")

	# Set the whole transform on the Preview: Confirm commits a copy of it, so
	# this is what carries scale and rotation onto the placed object.
	var scl = float(req.get("scale", 1.0))
	preview.SetCustomColor(_color(req["color"], Color(1, 1, 1)))
	preview.position = _xy(req, Global.World.WoxelDimensions * 0.5)
	preview.scale = Vector2(scl, scl)
	preview.rotation = deg2rad(float(req.get("rotation", 0.0)))

	var known := {}
	for child in level.Objects.get_children():
		known[child.get_instance_id()] = true

	if otool.has_method("Confirm"):
		otool.Confirm()

	var preview_now = otool.get_Preview()
	var old_preview = null
	if is_instance_valid(preview):
		old_preview = preview
	var placed = null
	var kids = level.Objects.get_children()
	for i in range(kids.size() - 1, -1, -1):
		var child = kids[i]
		if preview_now != null and child == preview_now:
			continue
		if known.has(child.get_instance_id()) and child != old_preview:
			continue
		placed = child
		break
	if placed == null:
		_release_tool(otool, was_active)
		return _err("ObjectTool.Confirm did not place the object")

	# Re-apply the transform to the committed node. Confirm carrying it across
	# is what the Preview writes above rely on; doing it again here makes the
	# result independent of that, and is what the response reports.
	placed.position = _xy(req, Global.World.WoxelDimensions * 0.5)
	placed.scale = Vector2(scl, scl)
	placed.rotation = deg2rad(float(req.get("rotation", 0.0)))

	placed.z_index = int(req.get("layer", DEFAULT_OBJECT_LAYER))
	# ObjectTool always places "over"; the direct path passes sorting to
	# CreateObject. Move an "under" object as import_image does.
	var under = int(req.get("sorting", 0)) == 1
	if under:
		level.Objects.RemoveFromSearchTable(placed)
		level.Objects.move_child(placed, 0)
		level.Objects.AddToSearchTable(placed, true)

	var out = { "id": _id(placed), "position": _vec(placed.position), "placed_via": "ObjectTool" }
	out["layer"] = placed.z_index
	out["sorting"] = 1 if under else 0
	if req.has("block_light"):
		_apply_block_light(placed, bool(req["block_light"]))
		out["block_light"] = bool(placed.get("BlockLight"))
	_release_tool(otool, was_active)
	return _ok(out)

func _draw_wall(req : Dictionary) -> Dictionary:
	var bad_wall_color = _bad_color(req, ["color"])
	if bad_wall_color != null: return bad_wall_color
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var pts = _points(req.get("points", []))
	if pts.size() < 2: return _err("'points' needs >= 2 [x,y] pairs")
	var tex = _asset_tex("Walls", req.get("asset", ""))
	# An unlisted asset used to draw the default wall and report success.
	if tex == null and str(req.get("asset", "")) != "":
		return _err(("'%s' is not a Walls asset; take one from " +
			"list_assets(category='Walls'). No wall was drawn.") % str(req["asset"]))
	var wall = level.Walls.AddWall(
		pts, tex, _wall_color(req, tex),
		bool(req.get("loop", false)), bool(req.get("shadow", true)),
		int(req.get("type", 0)), int(req.get("joint", 1)), true)
	if wall == null: return _err("AddWall returned null (bad asset/points?)")
	return _ok({ "id": _id(wall), "point_count": pts.size() })

func _wall_color(req : Dictionary, tex) -> Color:
	if req.has("color") and str(req.get("color", "")) != "":
		return _color(req["color"], Color(1, 1, 1))
	if tex != null and Global.Editor.Tools.has("WallTool"):
		var wt = Global.Editor.Tools["WallTool"]
		if wt.has_method("GetWallColor"):
			var c = wt.GetWallColor(tex)
			if c != null and c is Color:
				return c
	return Color(1, 1, 1)

func _draw_path(req : Dictionary) -> Dictionary:
	var bad_draw_path = _bad_sorting(req)
	if bad_draw_path != null: return bad_draw_path
	var bad_path_layer = _bad_layer(req)
	if bad_path_layer != null: return bad_path_layer
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var pts = _points(req.get("points", []))
	if pts.size() < 2: return _err("'points' needs >= 2 [x,y] pairs")
	var tex = _asset_tex("Paths", req.get("asset", ""))
	if tex == null: return _err("could not load path asset: " + str(req.get("asset")))
	var path = level.Pathways.CreatePath(
		tex, int(req.get("layer", 0)), int(req.get("sorting", 0)),
		bool(req.get("fade_in", false)), bool(req.get("fade_out", false)),
		bool(req.get("grow", false)), bool(req.get("shrink", false)))
	_mark_saveable(path)
	path.SetEditPoints(pts)
	if req.has("smoothness"):
		path.Smoothness = float(req["smoothness"])
		path.Smooth()
	if req.has("width"):
		path.SetWidthScale(float(req["width"]))
	path.UpdateGradient()
	return _ok({ "id": _id(path), "point_count": pts.size() })

func _add_light(req : Dictionary) -> Dictionary:
	if req.has("lights"):
		return _add_lights(req["lights"])
	var bad_light_color = _bad_color(req, ["color"])
	if bad_light_color != null: return bad_light_color
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var bad_spec = _bad_light_spec(req)
	if bad_spec != "": return _err(bad_spec + ". No light was added.")
	var light = _new_light(level)
	light.position = _xy(req, Global.World.WoxelDimensions * 0.5)
	light.color = _color(req.get("color", ""), Color(1, 0.9, 0.7))
	light.energy = float(req.get("energy", 1.0))
	light.texture_scale = float(req.get("range", 1.0))
	light.shadow_enabled = bool(req.get("shadows", true))
	var tex = _asset_tex("Lights", req.get("asset", ""))
	if tex != null:
		light.texture = tex
	return _ok({ "id": _id(light), "position": _vec(light.position) })

func _add_lights(entries) -> Dictionary:
	if typeof(entries) != TYPE_ARRAY or entries.empty():
		return _err("'lights' must be a non-empty array of {x, y, ...} entries")
	if entries.size() > MAX_BATCH_ITEMS:
		return _err("'lights' is capped at %d per call" % MAX_BATCH_ITEMS)
	if Global.World.GetCurrentLevel() == null:
		return _err("no map open")
	for i in range(entries.size()):
		var bad = _bad_light_spec(entries[i])
		if bad != "":
			return _err("lights[%d]: %s, so no light was added" % [i, bad])
		if entries[i].has("lights"):
			return _err("lights[%d] cannot itself hold 'lights'" % i)
	var made := []
	for entry in entries:
		var res = _add_light(entry)
		if not res.get("ok", false):
			var stuck := []
			for made_id in made:
				if not _rollback_created(int(made_id)):
					stuck.append(int(made_id))
			return _err("a light failed after %d were added; %s. Cause: %s" % [made.size(),
				"all were removed" if stuck.empty() else ("ids %s are still on the map" % str(stuck)),
				str(res.get("error"))])
		made.append(res["result"]["id"])
	return _ok({ "added": made.size(), "ids": made, "undoable": true })

func _nearest_wall_segment(level, pos : Vector2):
	var best = null
	for wall in level.Walls.get_children():
		var pts = wall.get("Points")
		if pts == null or pts.size() < 2:
			continue
		var seg_count = pts.size() - 1
		if wall.get("Loop"):
			seg_count = pts.size()
		for i in range(seg_count):
			var a = pts[i]
			var b = pts[(i + 1) % pts.size()]
			var closest = _closest_point_on_segment(pos, a, b)
			var dist = pos.distance_to(closest)
			if best == null or dist < best.distance:
				var dir = (b - a)
				if dir.length() > 0.001:
					dir = dir.normalized()
				best = {
					"wall": wall, "point_index": i, "closest": closest,
					"direction": dir, "distance": dist,
				}
	return best

func _portal_at(wall, pos : Vector2, tol : float = 1.0):
	var portals = wall.get("Portals")
	if portals == null:
		return null
	for portal in portals:
		var ppos = portal.get("position")
		if ppos != null and ppos is Vector2 and ppos.distance_to(pos) <= tol:
			return portal
	return null

func _closest_point_on_segment(p : Vector2, a : Vector2, b : Vector2) -> Vector2:
	var ab = b - a
	var len2 = ab.dot(ab)
	if len2 < 0.0001:
		return a
	var t = clamp((p - a).dot(ab) / len2, 0.0, 1.0)
	return a + ab * t

func _add_portal(req : Dictionary) -> Dictionary:
	if not (str(req.get("mount", "wall")) in ["wall", "free"]):
		return _err("'mount' must be \"wall\" or \"free\", got: " + str(req.get("mount")))
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var tex = _asset_tex("Portals", req.get("asset", ""))
	if tex == null: return _err("could not load portal asset: " + str(req.get("asset")))
	var pos = _xy(req, Global.World.WoxelDimensions * 0.5)
	var closed = bool(req.get("closed", false))
	var radius = float(req.get("radius", 64.0))
	# mount: "wall" (default) snaps onto the nearest wall and cuts a gap;
	# "free" forces a freestanding portal. snap_max caps how far (woxels) a
	# wall may be and still capture the portal.
	var mount = str(req.get("mount", "wall"))
	var snap_max = float(req.get("snap_max", 256.0))
	if mount != "free":
		var seg = _nearest_wall_segment(level, pos)
		if seg != null and seg.distance <= snap_max:
			# Mount onto the wall: snap to the segment, face along it, and let
			# the wall remake its lines so the portal cuts a gap.
			var flip = bool(req.get("flip", false))
			var portal = seg.wall.AddPortal(
				tex, closed, seg.closest, seg.direction,
				seg.point_index, radius, flip)
			seg.wall.RemakeLines()
			if portal == null:

				var blocker = _portal_at(seg.wall, seg.closest)
				if blocker != null:
					return _err(("a portal is already mounted there: portal %d " +
						"sits at (%d, %d) on wall %d, %d woxel(s) from the " +
						"point asked for. Move along the wall, or delete that " +
						"portal first.") % [
						_id(blocker), int(blocker.position.x),
						int(blocker.position.y), _id(seg.wall),
						int(blocker.position.distance_to(seg.closest))])
				return _err(("could not mount a portal there: snapped to wall " +
					"%d segment %d at (%d, %d), %d woxel(s) from the point " +
					"asked for, radius %d. No portal is already at that point, " +
					"so this is a refusal the bridge cannot yet explain — try " +
					"another point along the same wall.") % [
					_id(seg.wall), seg.point_index, int(seg.closest.x),
					int(seg.closest.y), int(seg.distance), int(radius)])
			return _ok({
				"id": _id(portal), "kind": "wall_portal",
				"position": _vec(seg.closest), "wall_id": _id(seg.wall),
				"snapped": _vec(seg.closest), "snap_distance": seg.distance,
			})
		if mount == "wall" and not req.get("fallback_free", true):
			return _err("no wall within snap_max (%d) of portal position" % int(snap_max))
	# Freestanding fallback (no wall nearby, or mount == "free").
	level.CreateFreestandingPortal(
		tex, pos, closed, radius, deg2rad(float(req.get("rotation", 0.0))))
	# CreateFreestandingPortal returns void; the new portal is the last child.
	var kids = level.Portals.get_children()
	if kids.empty(): return _err("portal was not created")
	var freestanding = _mark_saveable(kids[kids.size() - 1])
	return _ok({ "id": _id(freestanding), "kind": "portal", "position": _vec(pos) })

func _add_roof(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var pts = _points(req.get("points", []))
	if pts.size() < 2: return _err("'points' needs >= 2 [x,y] ridge points")
	var tex = _asset_tex("Roofs", req.get("asset", ""))
	if tex == null: return _err("could not load roof asset: " + str(req.get("asset")))
	var roof = level.Roofs.CreateRoof(int(req.get("sorting", 0)))
	_mark_saveable(roof)
	roof.Set(pts, float(req.get("width", 256.0)), int(req.get("type", 0)))

	if req.has("sunlight") and roof.has_method("SetSunlight"):
		roof.SetSunlight(bool(req["sunlight"]), float(req.get("sun_angle", 315.0)),
			float(req.get("sun_contrast", 0.25)))
	roof.SetTileTexture(tex)
	return _ok({ "id": _id(roof), "ridge_points": pts.size() })

func _pattern_draw_layer(node) -> int:
	var draw_layer := 0
	var current = node
	while current != null:
		if current is Node2D:
			draw_layer += current.z_index
			if not current.z_as_relative:
				break
		current = current.get_parent()
	return draw_layer

func _place_pattern(req : Dictionary) -> Dictionary:
	var bad_pattern_color = _bad_color(req, ["color"])
	if bad_pattern_color != null: return bad_pattern_color
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	if not Global.Editor.Tools.has("PatternShapeTool"):
		return _err("PatternShapeTool not available")
	var category = str(req.get("category", "Patterns"))
	if category in SMART_TILE_CATEGORIES:
		return _err(("category '%s' cannot be drawn as a pattern: a smart tileset " +
			"is an atlas of edge/corner variants that only the tile layer can " +
			"select between, so a pattern fill renders SOLID BLACK. Use " +
			"'Simple Tiles' or 'Materials' instead.") % category)
	var tex = _asset_tex(category, req.get("asset", ""))
	if tex == null: return _err("could not load pattern asset: " + str(req.get("asset")))

	var want_layer = int(req.get("z", -100))
	if want_layer < LAYER_MIN or want_layer > LAYER_MAX or want_layer % LAYER_STEP != 0:
		return _err("'z' must be a persistent layer value: -500..900 in steps of 100")
	# Validate geometry before changing tool state.
	if req.has("rect"):
		if typeof(req["rect"]) != TYPE_ARRAY or req["rect"].size() < 4:
			return _err("'rect' must be [x, y, w, h]")
		if float(req["rect"][2]) <= 0 or float(req["rect"][3]) <= 0:
			return _err("'rect' width and height must be positive")
	elif req.has("points"):
		if _points(req["points"]).size() < 3:
			return _err("'points' needs >= 3 [x,y] pairs for a polygon")
	else:
		return _err("provide 'rect':[x,y,w,h] or 'points':[[x,y]...]")
	var prior_layer = _get_tool_layer({ "tool": "PatternShapeTool" })
	if not prior_layer.get("ok", false): return prior_layer
	var layer_change = _set_tool_layer({ "tool": "PatternShapeTool", "layer": want_layer })
	if not layer_change.get("ok", false): return layer_change
	if not layer_change["result"].get("applied", false):
		return _err("PatternShapeTool did not accept the requested persistent layer")
	var shapes = level.PatternShapes
	var tool = Global.Editor.Tools["PatternShapeTool"]
	tool.Texture = tex

	var color
	var used_default = false
	var greyscale = null
	var red_mask = null
	var texture_colour = null
	if req.has("color") and str(req.get("color", "")) != "":
		color = _color(req["color"], DEFAULT_PATTERN_TINT)
	else:
		texture_colour = _texture_colour_stats(tex)
		greyscale = _greyscale_from(texture_colour)
		red_mask = _red_mask_from(texture_colour)
		color = DEFAULT_PATTERN_TINT if greyscale or red_mask else Color(1, 1, 1)
		used_default = true
	if color.a < 0.05:
		color = Color(color.r, color.g, color.b, 1.0)
	tool.Color = color
	var rotation = float(req.get("rotation", 0.0))
	if tool.get("Rotation") != null:
		tool.Rotation.value = rotation

	var existing_shapes := {}
	for existing_shape in shapes.GetShapes():
		existing_shapes[existing_shape.get_instance_id()] = true
	var kind : String
	if req.has("rect"):
		var r = req["rect"]
		shapes.DrawRect(Rect2(float(r[0]), float(r[1]), float(r[2]), float(r[3])), false)
		kind = "rect"
	else:
		shapes.DrawPolygon(_points(req["points"]), false)
		kind = "polygon"

	var all = shapes.GetShapes()
	var result := { "shape": kind, "category": category, "shape_count": all.size() }
	if color is Color:
		result["color"] = "#" + _html(color, true)
	if used_default:
		# Signal we applied the neutral default (no per-texture tint exists for
		# patterns; pass an explicit `color` for an exact look).
		result["used_default_tint"] = true
		result["texture_greyscale"] = greyscale
		result["texture_red_mask"] = red_mask
		result["texture_colour"] = { "coloured_share": stepify(texture_colour["coloured_share"], 0.0001),
			"mean_spread": stepify(texture_colour["mean_spread"], 0.0001),
			"red_share": stepify(texture_colour["red_share"], 0.0001) }
	# Enumeration is grouped by layer; the new shape need not be last.
	for shape in all:
		if existing_shapes.has(shape.get_instance_id()):
			continue
		if shape.has_method("SetOptions"):
			shape.SetOptions(tex, color, rotation)
		shape.z_as_relative = true
		shape.z_index = 0
		result["id"] = _id(shape)
		result["z_index"] = _pattern_draw_layer(shape)
	var restored = _set_tool_layer({ "tool": "PatternShapeTool", "layer": prior_layer["result"]["layer"] })
	# A draw that added no shape used to answer ok with no id, and build_room
	# then reported floor_id: null as success.
	if not result.has("id"):
		return _err("the pattern draw created no new shape (a degenerate " +
			"outline?); nothing was placed")
	if not restored.get("ok", false) or not restored.get("result", {}).get("applied", false):
		result["warning"] = "Pattern created, but the previous tool layer could not be restored"
	return _ok(result)

func _scatter_objects(req : Dictionary) -> Dictionary:
	var bad_scatter_objects = _bad_sorting(req)
	if bad_scatter_objects != null: return bad_scatter_objects
	var bad_scatter_layer = _bad_layer(req)
	if bad_scatter_layer != null: return bad_scatter_layer
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")

	var assets = req.get("assets", [])
	if typeof(assets) != TYPE_ARRAY or assets.size() == 0:
		return _err("'assets' must be a non-empty array of Objects asset paths")

	for candidate in assets:
		var problem = _objects_asset_problem(str(candidate))
		if problem != "":
			return _err(("'%s' %s, so nothing was scattered. Every entry in " +
				"'assets' must come from list_assets(category='Objects').")
				% [str(candidate), problem])
	var r = req.get("rect", null)
	if typeof(r) != TYPE_ARRAY or r.size() < 4:
		return _err("'rect' must be [x, y, w, h] in woxels")
	var rx = float(r[0]); var ry = float(r[1]); var rw = float(r[2]); var rh = float(r[3])
	if rw <= 0.0 or rh <= 0.0:
		return _err("'rect' width and height must be positive")

	var count = int(req.get("count", 12))
	if count <= 0 or count > 500:
		return _err("'count' must be between 1 and 500")
	var smin = float(req.get("scale_min", 0.9))
	var smax = float(req.get("scale_max", 1.1))
	if smin <= 0.0 or smax < smin:
		return _err("need 0 < scale_min <= scale_max")
	var rmin = float(req.get("rotation_min", 0.0))
	var rmax = float(req.get("rotation_max", 360.0))
	var min_gap = float(req.get("min_gap", 0.0))
	var color = str(req.get("color", ""))
	var keep_out = _scatter_keep_out(req, level, assets, Rect2(rx, ry, rw, rh), smax)
	if keep_out.has("error"):
		return _err(keep_out["error"])

	var rng = RandomNumberGenerator.new()
	if req.has("seed"):
		rng.seed = int(req["seed"])
	else:
		rng.randomize()

	var placed := []
	var points := []
	var attempts = 0
	var kept_out = 0
	var max_attempts = count * 30
	while placed.size() < count and attempts < max_attempts:
		attempts += 1
		var px = rx + rng.randf() * rw
		var py = ry + rng.randf() * rh
		if min_gap > 0.0:
			var too_close = false
			for q in points:
				if Vector2(px, py).distance_to(q) < min_gap:
					too_close = true
					break
			if too_close:
				continue
		# Drawn in the order they always were, so a seed without keep-outs
		# still gives the arrangement it gave before they existed.
		var sub := {
			"asset": assets[rng.randi_range(0, assets.size() - 1)],
			"x": px, "y": py,
			"scale": smin + rng.randf() * (smax - smin),
			"rotation": rmin + rng.randf() * (rmax - rmin),
			"sorting": int(req.get("sorting", 0)),
			"layer": int(req.get("layer", DEFAULT_OBJECT_LAYER)),
		}
		if keep_out["active"] and _scatter_kept_out(keep_out, Vector2(px, py),
				float(keep_out["reach"][sub["asset"]]) * float(sub["scale"])):
			kept_out += 1
			continue
		if color != "":
			sub["color"] = color
		var res = _place_object(sub)
		if not res.get("ok", false):

			var stuck := []
			for made in placed:
				if not _rollback_created(int(made)):
					stuck.append(int(made))
			if stuck.empty():
				return _err(("scatter failed after %d placement(s), all of which were " +
					"removed — nothing remains on the map. Cause: %s")
					% [placed.size(), str(res.get("error"))])
			return _err(("scatter failed after %d placement(s); %d could NOT be removed " +
				"(ids %s) and are still on the map — delete them before retrying. " +
				"Cause: %s") % [placed.size(), stuck.size(), str(stuck),
				str(res.get("error"))])
		points.append(Vector2(px, py))
		placed.append(res["result"]["id"])

	var note = ""
	if placed.size() < count:
		note = "min_gap too large for this area; placed fewer than requested"
		if kept_out > 0:
			note = ("placed fewer than requested: %d attempt(s) reached a wall or an " +
				"avoid_rect. Shrink wall_margin, the scale range or min_gap, or widen " +
				"the rect") % kept_out
	var out := { "placed": placed.size(), "ids": placed, "attempts": attempts,
		"requested": count, "note": note }
	if keep_out["active"]:
		out["kept_out"] = kept_out
	return _ok(out)

func _scatter_keep_out(req : Dictionary, level, assets : Array, area : Rect2,
		smax : float) -> Dictionary:
	var out := { "active": false, "reach": {}, "grid": {}, "cell": 1.0, "rects": [],
		"wall_margin": -1.0 }
	var has_margin = req.has("wall_margin") and req["wall_margin"] != null
	var raw_rects = req.get("avoid_rects", [])
	if raw_rects == null:
		raw_rects = []
	if typeof(raw_rects) != TYPE_ARRAY:
		return { "error": "'avoid_rects' must be a list of [x, y, w, h] rects" }
	if not has_margin and raw_rects.empty():
		return out
	if raw_rects.size() > SCATTER_MAX_AVOID_RECTS:
		return { "error": "'avoid_rects' is capped at %d rects" % SCATTER_MAX_AVOID_RECTS }
	for i in range(raw_rects.size()):
		var ar = raw_rects[i]
		if typeof(ar) != TYPE_ARRAY or ar.size() != 4:
			return { "error": "avoid_rects[%d] must be [x, y, w, h]" % i }
		var rect = Rect2(float(ar[0]), float(ar[1]), float(ar[2]), float(ar[3]))
		if rect.size.x <= 0.0 or rect.size.y <= 0.0:
			return { "error": "avoid_rects[%d] needs a positive width and height" % i }
		out["rects"].append(rect)
	out["active"] = true
	var widest = 0.0
	for asset in assets:
		var reach = _object_reach(str(asset))
		out["reach"][asset] = reach
		widest = max(widest, reach)
	if has_margin:
		var margin = float(req["wall_margin"])
		if margin < 0.0:
			return { "error": "'wall_margin' must be 0 or more" }
		out["wall_margin"] = margin
		var cell = max(SCATTER_MIN_CELL, widest * smax + margin)
		out["cell"] = cell
		var grid = out["grid"]
		var near = area.grow(widest * smax + margin)
		for wall in level.Walls.get_children():
			var pts = wall.get("Points")
			if pts == null or pts.size() < 2:
				continue
			var seg_count = pts.size() if wall.get("Loop") else pts.size() - 1
			for i in range(seg_count):
				var a = pts[i]
				var b = pts[(i + 1) % pts.size()]
				# Grown so an axis-aligned segment's zero-area box still intersects.
				var bounds = Rect2(a, Vector2.ZERO).expand(b).grow(1.0)
				if not near.intersects(bounds):
					continue
				var lo = (bounds.position / cell).floor()
				var hi = (bounds.end / cell).floor()
				for ix in range(int(lo.x), int(hi.x) + 1):
					for iy in range(int(lo.y), int(hi.y) + 1):
						var key = Vector2(ix, iy)
						if not grid.has(key):
							grid[key] = []
						grid[key].append([a, b])
	return out

func _scatter_kept_out(keep_out : Dictionary, pos : Vector2, reach : float) -> bool:
	if keep_out["wall_margin"] >= 0.0:
		var limit = reach + float(keep_out["wall_margin"])
		var home = (pos / float(keep_out["cell"])).floor()
		var grid = keep_out["grid"]
		for dx in [-1, 0, 1]:
			for dy in [-1, 0, 1]:
				var key = home + Vector2(dx, dy)
				if not grid.has(key):
					continue
				for seg in grid[key]:
					if pos.distance_to(_closest_point_on_segment(pos, seg[0], seg[1])) < limit:
						return true
	for rect in keep_out["rects"]:
		var nearest = Vector2(clamp(pos.x, rect.position.x, rect.end.x),
			clamp(pos.y, rect.position.y, rect.end.y))
		if pos.distance_to(nearest) < reach:
			return true
	return false

# Woxels from an Objects asset's centre to the farthest corner of its drawn
# area at scale 1 (texture pixels are woxels for a prop at scale 1).
func _object_reach(asset : String) -> float:
	var tex = _asset_tex("Objects", asset)
	if tex == null:
		return 0.0
	var size = tex.get_size()
	var drawn = _opaque_rect(tex)
	var lo = Vector2.ZERO
	var hi = size
	if drawn.size() == 4 and drawn[2] > 0 and drawn[3] > 0:
		lo = Vector2(drawn[0], drawn[1])
		hi = lo + Vector2(drawn[2], drawn[3])
	var centre = size * 0.5
	return max(max(centre.distance_to(lo), centre.distance_to(hi)),
		max(centre.distance_to(Vector2(lo.x, hi.y)), centre.distance_to(Vector2(hi.x, lo.y))))

func _room_rollback(wall_ids : Array, floor_error) -> Dictionary:
	var left := []
	for wall_id in wall_ids:
		if wall_id == null or not _rollback_created(int(wall_id)):
			left.append(str(wall_id))
	if left.empty():
		return _err(("the room could not be completed (%s), so it was not " +
			"built and the walls drawn for it have been removed. Nothing remains on the map.")
			% str(floor_error))
	return _err(("the room could not be completed (%s), and the walls drawn for it " +
		"(ids %s) could NOT be removed. Delete them before retrying, or the retry " +
		"will leave two walls on top of each other.") % [str(floor_error), PoolStringArray(left).join(", ")])

func _build_room(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")

	# Normalize the boundary to a list of [x,y] points (rect -> 4 corners).
	var pts_raw := []
	if req.has("rect"):
		var r = req["rect"]
		if typeof(r) != TYPE_ARRAY or r.size() < 4:
			return _err("'rect' must be [x, y, w, h]")
		var x = float(r[0]); var y = float(r[1]); var w = float(r[2]); var h = float(r[3])
		pts_raw = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
	elif req.has("points"):
		if typeof(req["points"]) != TYPE_ARRAY or req["points"].size() < 3:
			return _err("'points' needs >= 3 [x,y] pairs")
		pts_raw = req["points"]
	else:
		return _err("provide 'rect':[x,y,w,h] or 'points':[[x,y]...]")

	var planned_floor = str(req.get("floor", "pattern"))
	# Only a floor asset that was actually NAMED is validated: build_room
	# without floor_asset is supported and lets the pattern handler choose.
	if planned_floor == "pattern" and str(req.get("floor_asset", "")) != "":
		var planned_cat = str(req.get("floor_category", "Simple Tiles"))
		if _asset_tex(planned_cat, req.get("floor_asset", "")) == null:
			return _err(("cannot build this room: floor asset '%s' is not in category " +
				"'%s', so NOTHING was created. Choose one from " +
				"list_assets(category='%s').")
				% [str(req.get("floor_asset", "")), planned_cat, planned_cat])
	if str(req.get("wall_asset", "")) != "" and _asset_tex("Walls", req["wall_asset"]) == null:
		return _err(("cannot build this room: wall asset '%s' is not a Walls asset; " +
			"take one from list_assets(category='Walls'). Nothing was built.")
			% str(req["wall_asset"]))
	if planned_floor == "terrain" and str(req.get("floor_asset", "")) != "":
		if _asset_tex("Terrain", req.get("floor_asset", "")) == null:
			return _err(("cannot build this room: floor asset '%s' is not a Terrain " +
				"asset, so NOTHING was created. Choose one from " +
				"list_assets(category='Terrain').") % str(req.get("floor_asset", "")))

	# wall_runs: the server found part of this boundary already walled (a
	# neighbouring room), so draw only the uncovered runs, each an open wall.
	# An empty list means the whole boundary is walled: draw the floor alone.
	var has_runs := req.has("wall_runs")
	var runs := []
	if has_runs:
		runs = req["wall_runs"]
		if typeof(runs) != TYPE_ARRAY:
			return _err("'wall_runs' must be a list of point lists")
		for run in runs:
			if typeof(run) != TYPE_ARRAY or run.size() < 2:
				return _err("each of 'wall_runs' needs >= 2 [x,y] pairs")

	var result := {}
	var drawn := []

	# 1) Walls along the boundary: one loop, or the given open runs.
	var paths := runs if has_runs else [pts_raw]
	for path in paths:
		var wall_res = _draw_wall({
			"points": path, "loop": not has_runs,
			"asset": req.get("wall_asset", ""),
			"type": req.get("wall_type", 0), "joint": req.get("wall_joint", 1),
			"shadow": req.get("wall_shadow", true),
		})
		if not wall_res.get("ok", false):
			if drawn.empty():
				return wall_res
			return _room_rollback(drawn, wall_res.get("error"))
		drawn.append(wall_res["result"].get("id"))
	if has_runs:
		result["wall_ids"] = drawn
	else:
		result["wall_id"] = drawn[0]

	# 2) Floor along the SAME boundary (no inset — the wall covers the seam).
	var floor_kind = str(req.get("floor", "pattern"))
	if floor_kind == "pattern":
		var fr := {
			"points": pts_raw,
			"asset": req.get("floor_asset", ""),
			"category": req.get("floor_category", "Simple Tiles"),
		}
		if req.has("floor_color"): fr["color"] = req["floor_color"]
		if req.has("floor_z"): fr["z"] = req["floor_z"]
		var fres = _place_pattern(fr)
		if fres.get("ok", false):
			result["floor_id"] = fres["result"].get("id")
		else:
			return _room_rollback(drawn, fres.get("error"))
	elif floor_kind == "terrain":
		var tr := {
			"points": pts_raw, "slot": int(req.get("floor_slot", 1)),
		}
		if req.has("floor_asset") and str(req.get("floor_asset", "")) != "":
			tr["asset"] = req["floor_asset"]
		var tres = _fill_region(tr)
		if tres.get("ok", false):
			result["floor_pixels"] = tres["result"].get("pixels")
		else:
			return _room_rollback(drawn, tres.get("error"))
	# floor_kind == "none" -> walls only

	result["points"] = pts_raw
	return _ok(result)

# A Dungeondraft Text extends Godot LineEdit: the string is the inherited
# `.text`, position is `rect_position`, and size/color must be applied through
# the TextTool (see below) because UpdateText repaints from the tool's settings.
func _add_text(req : Dictionary) -> Dictionary:
	var bad_text_color = _bad_color(req, ["color"])
	if bad_text_color != null: return bad_text_color
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var bad_text = _bad_text_fields(req, true)
	if bad_text != null: return bad_text
	var text = level.Texts.CreateText()
	_mark_saveable(text)
	# A Text extends LineEdit (a Control): place it via rect_position, not the
	# Node2D `.position` (which silently does nothing on a Control).
	text.rect_position = _xy(req, Global.World.WoxelDimensions * 0.5)
	text.text = str(req.get("text", ""))

	var size = int(req.get("size", 32))
	if size <= 0:
		size = 32
	var col = _color(req.get("color", ""), Color(0, 0, 0, 1))
	_paint_text(text, size, col, str(req.get("font", "")))
	return _ok({ "id": _id(text), "size": text.fontSize, "color": "#" + _html(text.fontColor, false) })

func _paint_text(text, size : int, col : Color, font_name : String) -> void:
	if Global.Editor.Tools.has("TextTool"):
		var tt = Global.Editor.Tools["TextTool"]
		var saved_size = tt.FontSize
		var saved_color = tt.FontColor
		var saved_focus = tt.focus
		tt.FontSize = size
		tt.FontColor = col
		tt.focus = text
		tt.UpdateText(text)
		tt.FontSize = saved_size
		tt.FontColor = saved_color
		tt.focus = saved_focus
		# "Null" is what a text never repainted reads; it is not a font.
		if font_name == "" or font_name == "Null": font_name = str(text.fontName)
		if font_name != "" and font_name != "Null": text.SetFont(font_name, size)
	else:
		# No tool available: best-effort direct set.
		text.fontSize = size
		text.fontColor = col
		if font_name != "" and font_name != "Null": text.SetFont(font_name, size)
		text.SetFontColor(col)

# A placed text's wording, size, colour and font. Undo restores all four from
# the snapshot (_snapshot's "text").
func _modify_text(req : Dictionary, node) -> Dictionary:
	var bad_text_color = _bad_color(req, ["color"])
	if bad_text_color != null: return bad_text_color
	var refused = _refuse_keys(req, ["scale", "rotation", "shadow", "layer", "block_light",
		"modulate", "energy", "range", "shadows"], "a text", "text, size, color and font")
	if refused != null: return refused
	var bad_text = _bad_text_fields(req, false)
	if bad_text != null: return bad_text
	if req.has("text"):
		node.text = str(req["text"])
	var size = int(req.get("size", node.fontSize))
	var col = node.fontColor
	if req.has("color") and str(req.get("color", "")) != "":
		col = _color(req["color"], node.fontColor)
	_paint_text(node, size, col, str(req.get("font", node.fontName)))
	return _ok(_describe(node))

# The text fields add_text and modify_object share. An empty string makes an
# invisible element that still occupies an id and still counts in get_status;
# the font is rebuilt at `size` on the editor thread, so that is bounded.
func _bad_text_fields(req : Dictionary, text_required : bool):
	if (text_required or req.has("text")) and str(req.get("text", "")).strip_edges() == "":
		return _err("'text' must not be empty — an empty label is invisible on the map")
	if req.has("size") and (not (typeof(req["size"]) in [TYPE_INT, TYPE_REAL])
			or int(req["size"]) < 1 or int(req["size"]) > MAX_TEXT_SIZE):
		return _err("'size' must be a font size from 1 to %d; got %s" % [MAX_TEXT_SIZE, str(req["size"])])
	if req.has("font") and (typeof(req["font"]) != TYPE_STRING or str(req["font"]) == ""):
		return _err("'font' must be a font name")
	return null

# Refuse modify_object keys that do not apply to an element's kind.
func _refuse_keys(req : Dictionary, keys : Array, kind : String, takes : String):
	for key in keys:
		if req.has(key):
			return _err(("'%s' does not apply to %s; %s takes %s. No changes were made.")
				% [key, kind, kind, takes])
	return null

# ---------------------------------------------------------------------------
# Terrain
# ---------------------------------------------------------------------------

func _bad_slot(req : Dictionary):
	if not req.has("slot"):
		return null
	var slot = int(req["slot"])
	if slot < 0 or slot > 7:
		return _err("'slot' must be 0-7 (four channels per splat image, two images), got %d" % slot)
	return null

func _bad_color(req : Dictionary, keys : Array):
	for key in keys:
		var name = str(key)
		if not req.has(name) or str(req[name]) == "":
			continue
		if _color_requested(req, name):
			continue
		return _err(("'%s' must be a hex colour like '#3366ff' or [r,g,b] " +
			"floats 0..1, got: %s") % [name, str(req[name])])
	return null

func _bad_sorting(req : Dictionary):
	if not req.has("sorting"):
		return null
	var s = int(req["sorting"])
	if s != 0 and s != 1:
		return _err("'sorting' must be 0 (over) or 1 (under), got %d" % s)
	return null

func _splat_unusable(level):
	if level.Terrain == null:
		return _err("this level has no Terrain")
	if not level.Terrain.has_method("CloneSplatImage"):
		return null
	var img = level.Terrain.CloneSplatImage()
	if img == null or img.get_width() <= 0 or img.get_height() <= 0:
		return _err("this level's terrain splat image is empty, so terrain " +
			"cannot be read or painted; writing to it crashes Dungeondraft. " +
			"A map resized by a bridge older than 1.0.3 saved its splat at " +
			"the wrong size, and Dungeondraft dropped it on load. The " +
			"painted terrain in that file cannot be recovered from here.")
	return null

const SPLAT_PX_PER_TILE := 4

func _blank_splat(px_w : int, px_h : int, base : Color):
	var img = Image.new()
	img.create(px_w, px_h, false, Image.FORMAT_RGBA8)
	img.fill(base)
	return img

func _rebuild_splat(level) -> Dictionary:
	var dims = Global.World.WoxelDimensions
	var px_w = int(dims.x) / WOXELS_PER_TILE * SPLAT_PX_PER_TILE
	var px_h = int(dims.y) / WOXELS_PER_TILE * SPLAT_PX_PER_TILE
	if px_w <= 0 or px_h <= 0:
		return _err("the map has no size, so no splat size can be derived")
	# Slot 0 is not a paintable channel — it is whatever slots 1-3 leave
	# unclaimed — so blank ground is [1, 0, 0, 0], the same thing get_terrain
	# reports for an untouched map.
	var img = _blank_splat(px_w, px_h, Color(1, 0, 0, 0))
	# Slots 4-7 live in a second image and start with nothing claimed at all.
	# Only an expanded level has one: RestoreSplat2 on a four-slot level
	# crashed Dungeondraft on Windows (access violation, 3 of 3).
	if _splat2_ok(level.Terrain):
		level.Terrain.RestoreSplat2(img, _blank_splat(px_w, px_h, Color(0, 0, 0, 0)))
	else:
		level.Terrain.RestoreSplat(img)
	level.Terrain.UpdateSplat()
	var after = level.Terrain.CloneSplatImage()
	if after == null or after.get_width() <= 0:
		return _err("rebuilt the splat but the engine still reports it empty")
	return _ok({ "splat_size": [after.get_width(), after.get_height()] })

func _repair_terrain(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	if level.Terrain == null: return _err("this level has no Terrain")
	var existing = level.Terrain.CloneSplatImage()
	var usable = existing != null and existing.get_width() > 0 and existing.get_height() > 0
	if usable and not bool(req.get("force", false)):
		return _ok({ "repaired": false,
			"splat_size": [existing.get_width(), existing.get_height()],
			"note": "the splat is already usable; pass force to blank it anyway" })
	var result = _rebuild_splat(level)
	if result.get("ok") == false:
		return result
	# On the reply, not on _ok's envelope, where the caller never saw them.
	result["result"]["repaired"] = true
	result["result"]["note"] = ("terrain was blanked, not recovered: the painted data was " +
		"already gone. Repaint it.")
	return result

func _set_terrain_slot(req : Dictionary) -> Dictionary:
	var bad = _bad_slot(req)
	if bad != null: return bad
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var bad_slot_splat = _splat_unusable(level)
	if bad_slot_splat != null: return bad_slot_splat
	var tex = _asset_tex("Terrain", req.get("asset", ""))
	if tex == null: return _err("could not load terrain asset: " + str(req.get("asset")))
	var slot = int(req.get("slot", 0))
	_expand_for_slot(level, slot)
	level.Terrain.SetTexture(tex, slot)
	level.Terrain.UpdateSplat()
	return _ok({ "slot": slot })

func _fill_terrain(req : Dictionary) -> Dictionary:
	var bad_fill_terrain = _bad_slot(req)
	if bad_fill_terrain != null: return bad_fill_terrain
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var bad_fill_splat = _splat_unusable(level)
	if bad_fill_splat != null: return bad_fill_splat
	var slot = int(req.get("slot", 0))
	if req.has("asset"):
		var tex = _asset_tex("Terrain", req["asset"])
		if tex == null: return _err("could not load terrain asset: " + str(req["asset"]))
		_expand_for_slot(level, slot)
		level.Terrain.SetTexture(tex, slot)
	else:
		# Fill on an unexpanded level reaches a missing image, and on an
		# expanded one it floods the map with an unbound slot.
		var unbound_fill = _slot_unbound(level, slot)
		if unbound_fill != null: return unbound_fill
	level.Terrain.Fill(slot)
	level.Terrain.UpdateSplat()
	return _ok({ "filled_slot": slot })

func _paint_terrain(req : Dictionary) -> Dictionary:
	var bad_paint_terrain = _bad_slot(req)
	if bad_paint_terrain != null: return bad_paint_terrain
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var slot = int(req.get("slot", 0))
	var radius = float(req.get("radius", 64.0))
	var rate = clamp(float(req.get("rate", 1.0)), 0.0, 1.0)
	var world = _xy(req, Global.World.WoxelDimensions * 0.5)
	# Convert the brush center and radius into texture space (radius scales by
	# the woxel->texture ratio along x).
	var center = level.Terrain.WorldToTexture(world)
	var tscale = float(level.Terrain.width) / max(Global.World.WoxelDimensions.x, 1.0)
	var trad = max(radius * tscale, 0.5)

	var sp = _paint_target(req, level, slot)
	if not sp.has("img"): return sp
	var img = sp.img
	var iw = img.get_width()
	var ih = img.get_height()
	var x0 = int(floor(center.x - trad))
	var y0 = int(floor(center.y - trad))
	var x1 = int(ceil(center.x + trad))
	var y1 = int(ceil(center.y + trad))
	var painted := 0
	_splat_lock(sp)
	for iy in range(max(y0, 0), min(y1 + 1, ih)):
		for ix in range(max(x0, 0), min(x1 + 1, iw)):
			var d = Vector2(ix + 0.5, iy + 0.5).distance_to(center)
			if d > trad:
				continue
			# Smooth falloff: full strength in the inner half, easing to 0 at the rim.
			var falloff = clamp(1.0 - (d / trad), 0.0, 1.0)
			falloff = falloff * falloff * (3.0 - 2.0 * falloff)
			var w = rate * falloff
			if w <= 0.0:
				continue
			_splat_paint(sp, ix, iy, w)
			painted += 1
	_splat_unlock(sp)
	_close_splat(level, sp)
	return _ok({ "painted_slot": slot, "pixels": painted })

func _paint_path(req : Dictionary) -> Dictionary:
	var bad_paint_path = _bad_slot(req)
	if bad_paint_path != null: return bad_paint_path
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var slot = int(req.get("slot", 0))
	var radius = float(req.get("radius", 96.0))
	var rate = clamp(float(req.get("rate", 1.0)), 0.0, 1.0)
	if not req.has("points"):
		return _err("provide 'points':[[x,y]...] (>= 2 points)")
	var pts = req["points"]
	if typeof(pts) != TYPE_ARRAY or pts.size() < 2:
		return _err("'points' needs >= 2 [x,y] pairs for a path")
	if pts.size() > MAX_STROKE_POINTS:
		return _err("'points' is capped at %d per stroke; split a longer path" % MAX_STROKE_POINTS)
	if _points(pts).size() != pts.size():
		return _err("every entry of 'points' must be an [x, y] pair")

	# Map the polyline into texture space; radius scales by the woxel->texture
	# ratio (same conversion paint_terrain uses for a single dab).
	var tscale = float(level.Terrain.width) / max(Global.World.WoxelDimensions.x, 1.0)
	var trad = max(radius * tscale, 0.5)
	var tpts := []
	for p in pts:
		tpts.append(level.Terrain.WorldToTexture(Vector2(float(p[0]), float(p[1]))))

	var tsize = (Global.World.WoxelDimensions * tscale).round()
	var spans := []
	var work := 0
	for i in range(tpts.size() - 1):
		var rows = _capsule_rows(tpts[i], tpts[i + 1], trad, 0.5, tsize)
		spans.append(rows)
		for row in rows:
			work += row[2] - row[1] + 1
	if work > STROKE_WORK_BUDGET:
		return _err(("this stroke would test %d pixels, over the %d one call may " +
			"spend on the editor thread. Use fewer or shorter segments, a smaller " +
			"radius, or split it into several paint_path calls. Nothing was painted.")
			% [work, STROKE_WORK_BUDGET])

	var sp = _paint_target(req, level, slot)
	if not sp.has("img"): return sp
	var iw = sp.img.get_width()
	var ih = sp.img.get_height()
	# Nearest distance per pixel over every segment that reaches it; the
	# falloff decreases with distance, so this paints what the old scan did.
	var nearest := {}
	for i in range(spans.size()):
		for row in spans[i]:
			var iy = row[0]
			if iy >= ih: continue
			for ix in range(row[1], min(row[2], iw - 1) + 1):
				var d = _dist_point_segment(Vector2(ix + 0.5, iy + 0.5), tpts[i], tpts[i + 1])
				if d > trad:
					continue
				var key = iy * iw + ix
				if not nearest.has(key) or d < nearest[key]:
					nearest[key] = d
	var painted := 0
	_splat_lock(sp)
	for key in nearest.keys():
		# Same smoothstep falloff as paint_terrain, applied once per pixel.
		var falloff = clamp(1.0 - (nearest[key] / trad), 0.0, 1.0)
		falloff = falloff * falloff * (3.0 - 2.0 * falloff)
		var w = rate * falloff
		if w <= 0.0:
			continue
		_splat_paint(sp, int(key) % iw, int(key) / iw, w)
		painted += 1
	_splat_unlock(sp)
	_close_splat(level, sp)
	return _ok({ "painted_slot": slot, "segments": tpts.size() - 1, "pixels": painted })

func _capsule_rows(a : Vector2, b : Vector2, r : float, off : float, size : Vector2) -> Array:
	var rows := []
	var dy = b.y - a.y
	var first = max(int(floor(min(a.y, b.y) - r - off)), 0)
	var last = min(int(ceil(max(a.y, b.y) + r - off)), int(size.y) - 1)
	for iy in range(first, last + 1):
		var y = iy + off
		var t0 = 0.0
		var t1 = 1.0
		if abs(dy) > 0.000001:
			t0 = clamp((y - r - a.y) / dy, 0.0, 1.0)
			t1 = clamp((y + r - a.y) / dy, 0.0, 1.0)
		elif abs(a.y - y) > r:
			continue
		var xa = a.x + (b.x - a.x) * t0
		var xb = a.x + (b.x - a.x) * t1
		var x0 = max(int(ceil(min(xa, xb) - r - off)), 0)
		var x1 = min(int(floor(max(xa, xb) + r - off)), int(size.x) - 1)
		if x0 <= x1:
			rows.append([iy, x0, x1])
	return rows

# Shortest distance from point p to segment a-b (all in texture space).
func _dist_point_segment(p : Vector2, a : Vector2, b : Vector2) -> float:
	var ab = b - a
	var len2 = ab.x * ab.x + ab.y * ab.y
	if len2 <= 0.0000001:
		return p.distance_to(a)
	var t = clamp((p - a).dot(ab) / len2, 0.0, 1.0)
	return p.distance_to(a + ab * t)

func _fill_region(req : Dictionary) -> Dictionary:
	var bad_fill_region = _bad_slot(req)
	if bad_fill_region != null: return bad_fill_region
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var slot = int(req.get("slot", 0))
	var rate = float(req.get("rate", 1.0))

	# Gather the shape's world-space polygon (rect -> 4 corners).
	var poly := []
	if req.has("rect"):
		var r = req["rect"]
		if typeof(r) != TYPE_ARRAY or r.size() < 4:
			return _err("'rect' must be [x, y, w, h]")
		var x = float(r[0]); var y = float(r[1]); var w = float(r[2]); var h = float(r[3])
		poly = [Vector2(x, y), Vector2(x + w, y), Vector2(x + w, y + h), Vector2(x, y + h)]
	elif req.has("points"):
		var raw = req["points"]
		if typeof(raw) != TYPE_ARRAY:
			return _err("'points' must be a list of [x, y] pairs")
		if raw.size() > MAX_FILL_POINTS:
			return _err(("'points' is capped at %d per polygon; split the region into " +
				"several fill_region calls whose polygons share edges (a shared edge " +
				"paints each pixel once). Nothing was painted.") % MAX_FILL_POINTS)
		poly = Array(_points(raw))
		if poly.size() != raw.size():
			return _err("every entry of 'points' must be an [x, y] pair")
		if poly.size() < 3:
			return _err("'points' needs >= 3 [x,y] pairs for a polygon")
	else:
		return _err("provide 'rect':[x,y,w,h] or 'points':[[x,y]...]")

	# Map the polygon into texture space and find its pixel bounding box.
	var tpoly := []
	var mn = Vector2(INF, INF)
	var mx = Vector2(-INF, -INF)
	for wp in poly:
		var tp = level.Terrain.WorldToTexture(wp)
		tpoly.append(tp)
		mn.x = min(mn.x, tp.x); mn.y = min(mn.y, tp.y)
		mx.x = max(mx.x, tp.x); mx.y = max(mx.y, tp.y)
	var origin = Vector2(floor(mn.x), floor(mn.y))
	var bw = int(ceil(mx.x - origin.x))
	var bh = int(ceil(mx.y - origin.y))
	if bw < 1 or bh < 1:
		return _err("region is too small in texture space")

	var local := []
	for tp in tpoly:
		local.append(tp - origin)
	rate = clamp(rate, 0.0, 1.0)
	var sp = _paint_target(req, level, slot)
	if not sp.has("img"): return sp
	var img = sp.img
	var iw = img.get_width()
	var ih = img.get_height()
	var painted := 0

	var ox = int(origin.x)
	var oy = int(origin.y)
	var y_from = int(max(0, oy))
	var y_to = int(min(ih, oy + bh))
	var x_from = int(max(0, ox))
	var x_to = int(min(iw, ox + bw))

	var n = local.size()
	_splat_lock(sp)
	for iy in range(y_from, y_to):
		var py = iy - oy + 0.5
		var xs := []
		var j = n - 1
		for i in range(n):
			var a = local[i]
			var b = local[j]
			if (a.y > py) != (b.y > py):
				xs.append((b.x - a.x) * (py - a.y) / (b.y - a.y) + a.x)
			j = i
		xs.sort()
		var k = 0
		while k + 1 < xs.size():
			var x0 = int(max(x_from, ceil(xs[k] + ox - 0.5)))
			var x1 = int(min(x_to, ceil(xs[k + 1] + ox - 0.5)))
			for ix in range(x0, x1):
				_splat_paint(sp, ix, iy, rate)
				painted += 1
			k += 2
	_splat_unlock(sp)
	_close_splat(level, sp)

	return _ok({
		"filled_slot": slot, "shape": ("rect" if req.has("rect") else "polygon"),
		"texture_bbox": [_vec(origin), [origin.x + bw, origin.y + bh]],
		"pixels": painted,
	})

func _paint_target(req : Dictionary, level, slot : int) -> Dictionary:
	var tex = null
	if req.has("asset"):
		tex = _asset_tex("Terrain", req["asset"])
		if tex == null: return _err("could not load terrain asset: " + str(req["asset"]))
	else:
		var unbound = _slot_unbound(level, slot)
		if unbound != null: return unbound
	var sp = _open_splat(level, slot)
	if sp == null: return _err("could not read splat image for slot " + str(slot))
	if tex != null:
		level.Terrain.SetTexture(tex, slot)
	return sp

func _open_splat(level, slot : int):
	if slot >= 4:
		_expand_for_slot(level, slot)
	var img = level.Terrain.CloneSplatImage()
	if not _usable_splat(img):
		return null
	var img2 = _clone_splat2(level)
	if slot >= 4 and not _usable_splat(img2):
		return null
	if img2 != null and img2.get_size() != img.get_size():
		return null
	return { "img": img, "img2": img2, "slot": slot }

func _usable_splat(img) -> bool:
	return img != null and img.get_width() > 0 and img.get_height() > 0

# Painting a slot 4-7 that has no texture changes weights nobody can see:
# expansion leaves texture_5..8 unbound until set_terrain_slot assigns one.
func _slot_unbound(level, slot : int):
	if slot < 4 or not level.Terrain.has_method("GetTexture"):
		return null
	# Unexpanded, slots 4-7 do not exist yet, and expanding leaves them empty.
	var expanded = not level.Terrain.has_method("get_ExpandedSlots") \
		or level.Terrain.get_ExpandedSlots()
	if expanded and level.Terrain.GetTexture(slot) != null:
		return null
	return _err(("terrain slot %d has no texture yet. Assign one with " +
		"set_terrain_slot(slot=%d, asset=...) or pass asset= with this call.") % [slot, slot])

func _expand_for_slot(level, slot : int) -> void:
	if slot < 4 or level == null or level.Terrain == null:
		return
	if level.Terrain.has_method("get_ExpandedSlots") and level.Terrain.get_ExpandedSlots():
		return
	if level.Terrain.has_method("ExpandSlots"):
		level.Terrain.ExpandSlots(true)

func _splat_lock(sp) -> void:
	sp.img.lock()
	if sp.img2 != null:
		sp.img2.lock()

func _splat_unlock(sp) -> void:
	sp.img.unlock()
	if sp.img2 != null:
		sp.img2.unlock()

func _splat_paint(sp, ix : int, iy : int, rate : float) -> void:
	if sp.img2 == null:
		sp.img.set_pixel(ix, iy, _splat_set_channel(sp.img.get_pixel(ix, iy), sp.slot, rate))
		return
	var a = sp.img.get_pixel(ix, iy)
	var b = sp.img2.get_pixel(ix, iy)
	var w = [a.r, a.g, a.b, a.a, b.r, b.g, b.b, b.a]
	var target = w[sp.slot] + (1.0 - w[sp.slot]) * rate
	var others = 0.0
	for i in range(8):
		if i != sp.slot:
			others += w[i]
	for i in range(8):
		if i == sp.slot:
			w[i] = target
		elif others > 0.0001:
			w[i] = w[i] / others * (1.0 - target)
		else:
			w[i] = 0.0
	sp.img.set_pixel(ix, iy, Color(w[0], w[1], w[2], w[3]))
	sp.img2.set_pixel(ix, iy, Color(w[4], w[5], w[6], w[7]))

func _close_splat(level, sp) -> void:
	if sp.img2 == null or not _splat2_ok(level.Terrain):
		level.Terrain.RestoreSplat(sp.img)
	else:

		level.Terrain.RestoreSplat2(sp.img, sp.img2)
	level.Terrain.UpdateSplat()

# Push channel `ch` (0=R,1=G,2=B,3=A) of an RGBA splat weight toward 1 by `rate`,
# scaling the remaining channels down so the four weights still sum to ~1.
func _splat_set_channel(c : Color, ch : int, rate : float) -> Color:
	var w = [c.r, c.g, c.b, c.a]
	var target = w[ch] + (1.0 - w[ch]) * rate
	var rest = 1.0 - target
	var others = (w[0] + w[1] + w[2] + w[3]) - w[ch]
	for i in range(4):
		if i == ch:
			w[i] = target
		elif others > 0.0001:
			w[i] = w[i] / others * rest
		else:
			w[i] = 0.0
	return Color(w[0], w[1], w[2], w[3])

func _move_element(req : Dictionary) -> Dictionary:
	var node = _resolve(req)
	if node == null: return _err("no element with id " + str(req.get("id")))
	# An element another request is moving into or out of the map this frame
	# has no parent yet; editing it then reads a stale tree.
	var pending = _tree_pending_error([node])
	if pending != "": return _err(pending)
	if _is_text(node):
		node.rect_position = _xy(req, node.rect_position)
		return _ok({ "id": req.get("id"), "position": _vec(node.rect_position) })
	if not (node is Node2D): return _err("element is not movable")
	if _is_mounted_portal(node):
		return _err("a wall-mounted portal moves with its wall: move the wall " +
			"(move_elements with both ids), or delete it and add_portal again. " +
			"No changes were made.")
	if _is_wall(node):
		# A wall saves its points, not its node transform, so moving the node
		# moved it on screen until the map was reopened. Bake the move
		# into the points as move_elements does; x/y name the wall's centre.
		var group = _movable_group([_id(node)])
		if not group["unsupported"].empty():
			return _err("cannot move this wall: " + str(group["unsupported"][0]["reason"]))
		var centre = _group_centre(group["nodes"])
		var target = _xy(req, centre)
		_transform_group(group, target - centre, 0.0, centre)
		return _ok({ "id": req.get("id"), "position": _vec(target), "anchor": "centre",
			"moved": group["moved"] })
	node.position = _xy(req, node.position)
	return _ok({ "id": req.get("id"), "position": _vec(node.position) })

func _is_wall(node) -> bool:
	return node.has_method("set_Points") and node.has_method("RemakeLines") \
		and node.get("Portals") != null

func _is_object(node) -> bool:
	return node is Node2D and _kind_name(node) == "object"

# Decided by the parent, not by comparing it with the CURRENT level's Portals:
# ids are world-wide, so a freestanding portal on another level was taken for
# a wall-mounted one. A mounted portal's parent is its wall.
func _is_free_portal(node) -> bool:
	if not is_instance_valid(node) or node.get("WallID") == null or node.get("Direction") == null:
		return false
	var parent = node.get_parent()
	return parent != null and not parent.has_method("InsertPortal")

# The kind get_element reports, for refusals that name it.
func _kind_name(node) -> String:
	return str(_describe(node, false).get("kind", "unknown"))

# A portal mounted in a wall: the wall saves where it sits (WallDistance), so
# its own node transform is not what reaches the file.
func _is_mounted_portal(node) -> bool:
	return node.get("WallID") != null and node.get("Direction") != null \
		and not _is_free_portal(node)

# Resolve once, deduplicate, and do not detach a mounted portal from its wall.
func _movable_group(ids) -> Dictionary:
	var nodes = []
	var moved_ids = []
	var missing = []
	var unsupported = []
	var attached = []
	var seen = {}
	for raw_id in ids:
		if not (typeof(raw_id) in [TYPE_INT, TYPE_REAL]) or float(raw_id) != floor(float(raw_id)):
			missing.append(raw_id)
			continue
		var id = int(raw_id)
		if seen.has(id): continue
		seen[id] = true
		var node = Global.World.GetNodeByID(id)
		if node == null:
			missing.append(id)
			continue
		var kind = "text" if _is_text(node) else KIND_NAMES.get(Global.Editor.Tools["SelectTool"].GetSelectableType(node), "unknown")
		# Native selectable type codes differ between free and mounted portals.
		# Ownership is authoritative; a free portal also carries a dummy WallID.
		if _is_free_portal(node):
			kind = "portal"
		elif node.get("WallID") != null and node.get("Direction") != null:
			kind = "wall_portal"
		if kind == "wall_portal":
			attached.append(node)
		elif kind == "wall" and int(node.Type) == 2:
			unsupported.append({ "id": id, "reason": "cave walls belong to the cave bitmap" })
		elif kind in ["wall", "path", "roof", "pattern", "object", "light", "portal", "text"]:
			nodes.append(node)
			moved_ids.append(id)
		else:
			unsupported.append({ "id": id, "reason": "unsupported element kind" })
	for portal in attached:
		if portal.get_parent() in nodes:
			moved_ids.append(_id(portal))
		else:
			unsupported.append({ "id": _id(portal), "reason": "include the mounted portal's wall in the group" })
	for node in nodes:
		if node.has_method("set_Points") and node.has_method("RemakeLines"):
			for portal in node.Portals:
				if not (_id(portal) in moved_ids): moved_ids.append(_id(portal))
	return { "nodes": nodes, "moved": moved_ids, "missing": missing, "unsupported": unsupported }

# Geometry bounds, not wall/roof origins (which are commonly [0, 0]).
func _group_centre(nodes) -> Vector2:
	var found = false
	var lo = Vector2()
	var hi = Vector2()
	for node in nodes:
		var description = _describe(node)
		var points = description.get("points", [])
		if points.empty(): points = [description.get("position", [0, 0])]
		for point in points:
			var pos = Vector2(point[0], point[1])
			if not found:
				lo = pos
				hi = pos
				found = true
			else:
				lo = Vector2(min(lo.x, pos.x), min(lo.y, pos.y))
				hi = Vector2(max(hi.x, pos.x), max(hi.y, pos.y))
	return (lo + hi) * 0.5

func _transform_group(group, offset : Vector2, angle : float, centre : Vector2) -> Array:
	for node in group["nodes"]:
		if node.has_method("set_Points") and node.has_method("RemakeLines"):

			var pts = PoolVector2Array()
			for point in node.Points:
				pts.append(centre + offset + (node.to_global(point) - centre).rotated(angle))
			var portals = []
			for portal in node.Portals:
				portals.append({ "node": portal,
					"position": centre + offset + (node.to_global(portal.position) - centre).rotated(angle),
					"direction": node.global_transform.basis_xform(portal.Direction).rotated(angle).normalized(),
					"rotation": portal.global_rotation + angle })
			node.position = Vector2()
			node.rotation = 0
			node.scale = Vector2(1, 1)
			_set_wall_geometry(node, pts, portals)
		elif _is_text(node):
			# Keep text labels upright while moving their anchors.
			node.rect_position = centre + offset + (node.rect_position - centre).rotated(angle)
		else:
			node.position = centre + offset + (node.position - centre).rotated(angle)
			node.rotation += angle
			if node.get("Direction") != null: node.Direction = node.Direction.rotated(angle)
	return group["moved"]

# Move and optionally rotate a mixed group in one undo step.
func _move_elements(req : Dictionary) -> Dictionary:
	var ids = req.get("ids", [])
	if typeof(ids) != TYPE_ARRAY or ids.empty(): return _err("'ids' must be a non-empty array of element ids")
	if ids.size() > 1000: return _err("'ids' is capped at 1000 per call")
	for key in ["dx", "dy", "rotation", "pivot_x", "pivot_y"]:
		if not req.has(key): continue
		var value = req[key]
		if not (typeof(value) in [TYPE_INT, TYPE_REAL]): return _err(key + " must be a finite number")
		if is_nan(float(value)) or is_inf(float(value)): return _err(key + " must be finite")
	if req.has("pivot_x") != req.has("pivot_y"): return _err("provide both pivot_x and pivot_y")
	var offset = Vector2(float(req.get("dx", 0.0)), float(req.get("dy", 0.0)))
	var group = _movable_group(ids)
	var pending = _tree_pending_error(group["nodes"])
	if pending != "": return _err(pending)
	var centre = _group_centre(group["nodes"])
	if req.has("pivot_x"): centre = Vector2(req["pivot_x"], req["pivot_y"])
	var angle = deg2rad(float(req.get("rotation", 0.0)))
	var moved = _transform_group(group, offset, angle, centre)
	return _ok({ "moved": moved, "missing": group["missing"], "unsupported": group["unsupported"],
		"offset": _vec(offset), "rotation": rad2deg(angle), "pivot": _vec(centre) })

func _modify_object(req : Dictionary) -> Dictionary:
	var tint_error = _refuse_modulate(req)
	if tint_error != null: return tint_error
	var bad_modify_color = _bad_color(req, ["modulate"])
	if bad_modify_color != null: return bad_modify_color
	var bad_modify_layer = _bad_layer(req)
	if bad_modify_layer != null: return bad_modify_layer
	var node = _resolve(req)
	if node == null: return _err("no element with id " + str(req.get("id")))
	# An element another request is moving into or out of the map this frame
	# has no parent yet; editing it then reads a stale tree.
	var pending = _tree_pending_error([node])
	if pending != "": return _err(pending)
	if _is_light(node):
		return _modify_light(req, node)
	if _is_text(node):
		return _modify_text(req, node)
	for key in ["text", "size", "font"]:
		if req.has(key):
			return _err(("'%s' applies to texts only; element %s is a %s. No changes " +
				"were made.") % [key, str(req.get("id")), _kind_name(node)])

	if req.has("color") and str(req.get("color", "")) != "":
		return _err("colour is baked at placement and cannot be changed after: " +
			"pass color to place_object when creating the object")
	# Only an object's and a free-standing portal's transform is saved. A wall
	# saves its points and a mounted portal its place in the wall, so a scale
	# or rotation there showed until the map was reopened.
	if (req.has("scale") or req.has("rotation")) \
			and not (_is_object(node) or _is_free_portal(node)):
		return _err(("scale and rotation apply to objects and free-standing portals; " +
			"element %s is a %s, whose saved shape would not keep them. Use " +
			"move_elements(rotation=...) to turn a wall. No changes were made.")
			% [str(req.get("id")), _kind_name(node)])

	if (req.has("scale") or req.has("rotation")) and _patch_is_sheared(node):
		if not _patch_verified():
			return _err("this object has an Unofficial Patch Free Transform (skew or " +
				"distort), and this version of the patch is not one the bridge has " +
				"checked, so it will not rotate or scale it: that would lose the " +
				"skew. Moving it is fine. No changes were made.")
		_patch_rotate_scale(node, req.get("rotation"), req.get("scale"))
	else:
		if req.has("scale"):
			var s = float(req["scale"]); node.scale = Vector2(s, s)
		if req.has("rotation"):
			node.rotation = deg2rad(float(req["rotation"]))
	if req.has("shadow"):
		node.set("HasShadow", bool(req["shadow"]))

	if req.has("block_light") and node.has_method("SetBlockLight"):

		_apply_block_light(node, bool(req["block_light"]))

	if req.has("layer") and node is Node2D:
		node.z_index = int(req["layer"])
	# Describe LAST, so the response reflects every change this call made.
	return _ok(_describe(node))

func _modify_light(req : Dictionary, node) -> Dictionary:
	var bad_light_color = _bad_color(req, ["color"])
	if bad_light_color != null: return bad_light_color
	var refused = _refuse_keys(req, ["scale", "rotation", "shadow", "layer", "block_light",
		"modulate", "text", "size", "font"], "a light", "color, energy, range and shadows")
	if refused != null: return refused
	if req.has("color") and str(req.get("color", "")) != "":
		node.color = _color(req["color"], node.color)
	if req.has("energy"):
		node.energy = float(req["energy"])
	if req.has("range"):
		node.texture_scale = float(req["range"])
	if req.has("shadows"):
		node.shadow_enabled = bool(req["shadows"])
	return _ok(_describe(node))

func _is_light(node) -> bool:
	return node.get("energy") != null and node.get("texture_scale") != null

func _duplicate_object(req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var src = _resolve(req)
	if src == null: return _err("no element with id " + str(req.get("id")))
	# An element another request is moving into or out of the map this frame
	# has no parent yet; editing it then reads a stale tree.
	var pending = _tree_pending_error([src])
	if pending != "": return _err(pending)
	if not _is_object(src) or _is_preview(src):
		return _err(("duplicate_object copies objects only; element %s is a %s. " +
			"No changes were made.") % [str(req.get("id")), _kind_name(src)])
	if src.get("Texture") == null: return _err("element has no Texture to duplicate")
	var source_tint = _read_node_modulate(src)
	if source_tint != null and source_tint != Color(1, 1, 1, 1):
		return _err("cannot duplicate an object with modulate: the tint does not survive saving and reopening. No changes were made.")
	var prop = _new_object(level, 0, src.z_index)
	prop.SetTexture(src.Texture)
	prop.position = src.position + Vector2(float(req.get("dx", 64.0)), float(req.get("dy", 0.0)))
	prop.scale = src.scale
	prop.rotation = src.rotation
	if _patch_is_sheared(src):
		prop.transform = Transform2D(src.transform.x, src.transform.y, prop.position)

	var src_mod = _read_node_modulate(src)
	if src_mod != null:
		_set_node_modulate(prop, src_mod)
	var src_shadow = src.get("HasShadow")
	if src_shadow != null:
		prop.set("HasShadow", src_shadow)
	var copied = ["scale", "rotation", "modulate", "shadow"]
	copied.append_array(_patch_copy_node_data(src, prop))
	copied.append_array(_soft_shadows_copy_node_data(src, prop))
	copied.append_array(_animated_doors_copy_node_data(src, prop))
	return _ok({ "id": _id(prop), "position": _vec(prop.position),
		"copied": copied,
		"note": "colour is baked at placement and cannot be copied" })

func _delete_elements(req : Dictionary) -> Dictionary:
	var ids = req.get("ids", [])
	if typeof(ids) != TYPE_ARRAY or ids.empty():
		return _err("'ids' must be a non-empty array of element ids")
	if ids.size() > MAX_BATCH_ITEMS:
		return _err("'ids' is capped at %d per call" % MAX_BATCH_ITEMS)
	var seen := {}
	var order := []
	var unknown := []
	for raw in ids:
		if not (typeof(raw) in [TYPE_INT, TYPE_REAL]):
			return _err("every id must be an integer, got: " + str(raw))
		var id = int(raw)
		if seen.has(id):
			continue
		var node = Global.World.GetNodeByID(id)
		if node == null:
			unknown.append(id)
			continue
		seen[id] = true
		order.append({ "id": id, "node": node, "parent": node.get_parent() })
	if not unknown.empty():
		return _err(("no element with id %s, so nothing was deleted. Read the ids " +
			"back with list_elements: an element deleted earlier is already gone, " +
			"and ids are not reused.") % str(unknown))
	for entry in order:
		# Before the prop check, which reads renderers a pending node lacks.
		var pending = _tree_pending_error([entry["node"]])
		if pending != "": return _err(pending)
		var blocked = _prop_detach_error(entry["node"])
		if blocked != "": return _err(blocked)
	for entry in order:
		_detach_node(entry["node"], int(entry["id"]))
	return _ok({ "deleted": order.size(), "ids": seen.keys(), "undoable": true,
		"note": "one undo() restores all of them" })

func _delete_element(req : Dictionary) -> Dictionary:
	var ident = req.get("id")
	if ident == null: return _err("missing 'id'")
	var id = int(ident)
	var node = Global.World.GetNodeByID(id)
	if node == null:
		return _err("no element with id %d" % id)
	var pending = _tree_pending_error([node])
	if pending != "": return _err(pending)
	var blocked = _prop_detach_error(node)
	if blocked != "": return _err(blocked)
	_detach_node(node, id)
	return _ok({ "deleted": true, "id": id, "undoable": true })

# ---------------------------------------------------------------------------
# Levels
# ---------------------------------------------------------------------------

func _add_level(req : Dictionary) -> Dictionary:
	var lv = Global.World.CreateLevel(str(req.get("label", "Level")))
	if lv == null:
		return _err("CreateLevel returned nothing")
	_rearm_active_tool()
	var current = Global.World.GetCurrentLevel()
	return _ok({ "id": lv.ID, "label": lv.Label,
		"level_count": Global.World.levels.size(),
		"current_level_id": current.ID if current != null else -1,
		"note": "the new level is NOT selected — call set_level(id) to draw on it" })

func _level_by_id(id : int):
	for lv in Global.World.levels:
		if int(lv.ID) == id:
			return lv
	return null

# The level a request's id names, or an error Dictionary.
func _requested_level(value):
	if not (typeof(value) in [TYPE_INT, TYPE_REAL]) or float(value) != float(int(value)):
		return _err("a level id from list_levels (not its index) is required")
	var lv = _level_by_id(int(value))
	if lv == null:
		return _err("no level with id %d" % int(value))
	return lv

func _bad_level_label(req : Dictionary):
	var label = req.get("label")
	if typeof(label) != TYPE_STRING or label.strip_edges() == "" or label.length() > 64:
		return _err("'label' must be a level name of 1 to 64 characters")
	return null

# Rebuild the editor's level menu after a level is renamed, cloned or moved,
# keeping the current level selected in it.
func _refresh_level_menu() -> void:
	if Global.Editor.has_method("UpdateLevelOptions"):
		Global.Editor.UpdateLevelOptions()
	var current = Global.World.GetCurrentLevel()
	if current != null and Global.Editor.has_method("SetLevelOptionsByID"):
		Global.Editor.SetLevelOptionsByID(int(current.ID))

func _rename_level(req : Dictionary) -> Dictionary:
	var lv = _requested_level(req.get("id"))
	if typeof(lv) == TYPE_DICTIONARY: return lv
	var bad_label = _bad_level_label(req)
	if bad_label != null: return bad_label
	var before = str(lv.Label)
	lv.Label = req["label"].strip_edges()
	_refresh_level_menu()
	return _ok({ "id": int(lv.ID), "label": str(lv.Label), "was": before })

func _clone_level(req : Dictionary) -> Dictionary:
	var lv = _requested_level(req.get("id"))
	if typeof(lv) == TYPE_DICTIONARY: return lv
	var bad_label = _bad_level_label(req)
	if bad_label != null: return bad_label
	# A detach or attach another request queued this frame would be cloned in
	# or out of the copy.
	if not _tree_pending.empty():
		return _err("another request moved an element into or out of the map a moment "
			+ "ago and that has not finished; nothing was changed. Try again.")
	var current = Global.World.GetCurrentLevel()
	_clear_selection()
	var copy = Global.World.CloneLevel(lv, req["label"].strip_edges())
	if copy == null:
		return _err("CloneLevel returned nothing")
	_rearm_active_tool()
	_refresh_level_menu()
	var now = Global.World.GetCurrentLevel()
	return _ok({ "id": int(copy.ID), "label": str(copy.Label), "source_id": int(lv.ID),
		"level_count": Global.World.levels.size(),
		"position": Global.World.levels.find(copy),
		"current_level_id": int(now.ID) if now != null else -1,
		"current_unchanged": now == current })

func _reorder_levels(req : Dictionary) -> Dictionary:
	var ids = req.get("ids")
	var levels = Global.World.levels
	if typeof(ids) != TYPE_ARRAY or ids.size() != levels.size():
		return _err("'ids' must list every level id once, in the new order (list_levels)")
	var order := []
	for value in ids:
		var lv = _requested_level(value)
		if typeof(lv) == TYPE_DICTIONARY: return lv
		if lv in order: return _err("level %d is listed twice" % int(lv.ID))
		order.append(lv)
	var current = Global.World.GetCurrentLevel()
	_clear_selection()
	Global.World.SetNewLevelOrder(order)
	var position = Global.World.levels.find(current)
	if position >= 0 and Global.World.GetCurrentLevel() != current:
		Global.World.SetLevel(position, false)
	_rearm_active_tool()
	_refresh_level_menu()
	var now := []
	for lv in Global.World.levels:
		now.append(int(lv.ID))
	var wanted := []
	for lv in order:
		wanted.append(int(lv.ID))
	var after = Global.World.GetCurrentLevel()
	var out = { "ids": now, "current_level_id": int(after.ID) if after != null else -1 }
	if now != wanted:
		# The map HAS changed, so this is not an error: an error would skip the
		# unsaved-edits count and the redo discard the dispatcher gives an ok.
		out["warning"] = "SetNewLevelOrder left the levels as %s, not %s" % [str(now), str(wanted)]
	return _ok(out)

func _set_level(req : Dictionary) -> Dictionary:
	if not req.has("id"):
		return _err("'id' is required — a level id from list_levels (not its index)")
	var id = int(req["id"])
	var known := []
	for lv in Global.World.levels:
		known.append(lv.ID)
	if not (id in known):
		return _err("no level with id %d; known ids: %s" % [id, str(known)])
	var index = -1
	for i in range(Global.World.levels.size()):
		if Global.World.levels[i].ID == id:
			index = i
			break
	if index == -1:
		return _err("no level with id %d" % id)
	_clear_selection()
	Global.World.SetLevel(index, false)
	_rearm_active_tool()

	var now = Global.World.GetCurrentLevel()
	if now == null:
		return _err("no current level after SetLevel(%d)" % index)
	if now.ID != id:
		return _err("SetLevel(%d) selected level %d (%s) instead of %d"
			% [index, now.ID, str(now.Label), id])
	return _ok({ "current_level_id": now.ID, "label": now.Label })

const MAP_SIZE_WINDOW := "ChangeMapSize"
const MAP_TILES_MIN := 8
const MAP_TILES_MAX := 128
const MAP_SIZE_HANDLERS := ["_on_ChangeMapSizeWindow_about_to_show",
	"_on_TopSpinBox_value_changed", "_on_BottomSpinBox_value_changed",
	"_on_LeftSpinBox_value_changed", "_on_RightSpinBox_value_changed",
	"_on_OkayButton_pressed"]

func _map_size_window():
	var windows = Global.Editor.get("Windows") if Global.Editor != null else null

	if typeof(windows) != TYPE_DICTIONARY or not windows.has(MAP_SIZE_WINDOW):
		return null
	var win = windows[MAP_SIZE_WINDOW]
	if win == null or not is_instance_valid(win):
		return null
	for m in MAP_SIZE_HANDLERS:
		if not win.has_method(m):
			return null
	for side in ["Top", "Bottom", "Left", "Right"]:
		if win.find_node(side + "SpinBox", true, false) == null:
			return null
	return win

func _map_size_side(win, side : String, value : int, own_handler := true) -> void:
	var spin = win.find_node(side + "SpinBox", true, false)

	spin.set_value(float(value))
	if own_handler:
		win.call("_on_%sSpinBox_value_changed" % side, float(value))

func _signal_reaches(source, signal_name : String, target, method : String) -> bool:
	for connection in source.get_signal_connection_list(signal_name):
		if connection.get("target") == target and str(connection.get("method")) == method:
			return true
	return false

func _trim_snapshot() -> Dictionary:
	var splats := []
	for lvl in Global.World.levels:
		if lvl == null or lvl.Terrain == null:
			continue
		splats.append({ "level": lvl, "splat": lvl.Terrain.CloneSplatImage(),
			"splat2": _clone_splat2(lvl) })
	var trace = Global.World.get("TraceImage")
	var trace_at = null
	if trace != null and is_instance_valid(trace) and trace.texture != null:
		trace_at = trace.position
	return { "splats": splats, "trace_at": trace_at }

func _trim_cut(img, left : int, top : int, size : Vector2):
	if not (img is Image):
		return null
	var out = Image.new()
	out.create(int(size.x), int(size.y), false, img.get_format())
	out.blit_rect(img, Rect2(-left * SPLAT_PX_PER_TILE, -top * SPLAT_PX_PER_TILE,
		size.x, size.y), Vector2.ZERO)
	return out

func _trim_repair(snap : Dictionary, left : int, top : int) -> void:
	for entry in snap["splats"]:
		var lvl = entry["level"]
		if not is_instance_valid(lvl) or lvl.Terrain == null:
			continue
		var now = lvl.Terrain.CloneSplatImage()
		if now == null:
			continue
		var img = _trim_cut(entry["splat"], left, top, now.get_size())
		var img2 = _trim_cut(entry["splat2"], left, top, now.get_size())
		if img == null:
			continue
		if img2 != null and _splat2_ok(lvl.Terrain):
			lvl.Terrain.RestoreSplat2(img, img2)
		else:
			lvl.Terrain.RestoreSplat(img)
		lvl.Terrain.UpdateSplat()
	for lvl in Global.World.levels:
		var cave = lvl.get("CaveMesh") if lvl != null else null
		if cave != null and cave.has_method("FinalizeMeshAndBorders"):
			cave.FinalizeMeshAndBorders()
	var trace = Global.World.get("TraceImage")
	if snap["trace_at"] != null and trace != null and is_instance_valid(trace) \
			and trace.position.distance_to(snap["trace_at"]) < 0.5:
		trace.position = snap["trace_at"] + Vector2(left, top) * WOXELS_PER_TILE

func _forget_history() -> bool:
	for op in _undo_stack:
		_release_op(op)
	_undo_stack = []
	_lost_serial = _op_serial
	_discard_redo()
	return true

func _set_grid(req : Dictionary) -> Dictionary:
	if not req.has("visible") or typeof(req["visible"]) != TYPE_BOOL:
		return _err("visible must be true or false")
	if Global.World == null or Global.World.GetCurrentLevel() == null:
		return _err("no map open")
	var grid_mesh = Global.World.get("GridMesh")
	if grid_mesh == null:
		return _err("this map has no grid mesh to show or hide")

	var toggle = Global.Editor.get("GridToggle")
	if toggle == null or not (toggle is BaseButton) or not Global.Editor.has_method("ToggleGrid"):
		return _err("this build exposes no Editor.GridToggle/ToggleGrid to drive")
	var want = bool(req["visible"])
	toggle.pressed = want
	# pressed emits toggled only on a change; if the grid already disagreed
	# with the checkbox, bring it into line through the editor too.
	if grid_mesh.visible != want:
		Global.Editor.ToggleGrid(want)
	if toggle.pressed != grid_mesh.visible:
		return _err("the grid shows %s but the View menu's checkbox says %s"
			% [str(grid_mesh.visible), str(toggle.pressed)])
	return _ok({ "grid_visible": grid_mesh.visible, "grid_toggle": toggle.pressed })

func _set_map_size(req : Dictionary) -> Dictionary:
	if not req.has("width") or not req.has("height"):
		return _err("'width' and 'height' are required, in tiles")
	var w = int(req["width"])
	var h = int(req["height"])

	var patch = _patch_loaded()
	var tiles_min = PATCH_MAP_TILES_MIN if patch else MAP_TILES_MIN
	var tiles_max = PATCH_MAP_TILES_MAX if patch else MAP_TILES_MAX
	if w < tiles_min or h < tiles_min or w > tiles_max or h > tiles_max:
		return _err("width and height must each be %d to %d tiles; %s allows no other size"
			% [tiles_min, tiles_max, "the Unofficial Patch's resize" if patch else "Dungeondraft's resize"])
	var win = _map_size_window()
	if win == null:
		# Never fall back to the property setters: that is the path that wrote
		# maps Dungeondraft could not reopen.
		return _err("this Dungeondraft build does not expose the Change Map " +
			"Size window, so the map cannot be resized safely. Create the map " +
			"at the size you need from Dungeondraft's New Map dialog instead")
	var old_w = int(Global.World.Width)
	var old_h = int(Global.World.Height)

	var left : int = int(req.get("left", 0))
	var top : int = int(req.get("top", 0))
	if left > 0 or top > 0:
		return _err("left and top may only trim (0 or negative): adding tiles " +
			"on the left or top is not supported")
	var right : int = w - old_w - left
	var bottom : int = h - old_h - top
	var shift = [left * WOXELS_PER_TILE, top * WOXELS_PER_TILE]
	var steps := 0

	var limit := 64
	var probe = win.find_node("RightSpinBox", true, false)
	if probe != null and probe.get("max_value") != null:
		limit = max(1, int(min(abs(probe.min_value), probe.max_value)))

	var ok_button = win.find_node("OkayButton", true, false)
	var rewired = ok_button != null and not _signal_reaches(ok_button, "pressed", win, "_on_OkayButton_pressed")
	if rewired:
		limit = 1000000
	var better_terrain = _better_terrain_ready()
	while (right != 0 or bottom != 0 or left != 0 or top != 0) and steps < 32:
		var dr = int(clamp(right, -limit, limit))
		var db = int(clamp(bottom, -limit, limit))
		var dl = int(clamp(left, -limit, limit))
		var dt = int(clamp(top, -limit, limit))

		if better_terrain != null and ((dl != 0 and dl + dr == 0) or (dt != 0 and dt + db == 0)):
			if int(Global.World.Width) + max(dr, 0) <= tiles_max \
					and int(Global.World.Height) + max(db, 0) <= tiles_max:
				dl = 0
				dt = 0
				dr = max(dr, 0)
				db = max(db, 0)
			else:
				dr = min(dr, 0)
				db = min(db, 0)
		# The patch repairs a Left/Top trim itself; vanilla needs the bridge to.
		var repair = null
		if not rewired and (dl != 0 or dt != 0):
			repair = _trim_snapshot()
		if rewired:
			win.emit_signal("about_to_show")
		else:
			win.call("_on_ChangeMapSizeWindow_about_to_show")
		_map_size_side(win, "Top", dt, not rewired)
		_map_size_side(win, "Left", dl, not rewired)
		_map_size_side(win, "Right", dr, not rewired)
		_map_size_side(win, "Bottom", db, not rewired)
		# Better Terrain Tool reads this step's Left/Top cells in its handler on
		# the OK button's `pressed`, which only the rewired path emits.
		if better_terrain != null and not rewired:
			better_terrain._on_resize_ok_pressed(win)
		if rewired:
			ok_button.emit_signal("pressed")
		else:
			win.call("_on_OkayButton_pressed")
		if repair != null:
			_trim_repair(repair, dl, dt)
		# It refits its masks once a frame when the size changes; refit per
		# step, so each step shifts by its own cells.
		if better_terrain != null:
			better_terrain._check_map_resize()
		right -= dr
		bottom -= db
		left -= dl
		top -= dt
		steps += 1
	# Read back rather than trusting the dialog: the size, and every level's
	# splat, which is what the saver writes and what broke before.
	var now_w = int(Global.World.Width)
	var now_h = int(Global.World.Height)
	if now_w != w or now_h != h:
		return _err("resize did not take: asked for %dx%d, the map is %dx%d"
			% [w, h, now_w, now_h])
	var stale := []
	var checked := 0
	for lvl in Global.World.levels:
		if lvl == null or lvl.Terrain == null or not lvl.Terrain.has_method("CloneSplatImage"):
			continue
		var img = lvl.Terrain.CloneSplatImage()
		checked += 1
		if img == null or img.get_width() != w * SPLAT_PX_PER_TILE \
				or img.get_height() != h * SPLAT_PX_PER_TILE:
			stale.append(lvl.ID)
	if stale.size() > 0:
		return _err("the map is %dx%d but the terrain of level(s) %s was not " % [w, h, str(stale)] +
			"resized with it; do not save this map. Reopen it and create the " +
			"map at size from Dungeondraft's New Map dialog")
	# Every element moved, so history would put things back where they were
	# before the shift. Forget it rather than undo into the wrong place.
	var history_cleared = shift != [0, 0] and _forget_history()
	var reply = { "width_tiles": w, "height_tiles": h,
		"previous_tiles": [old_w, old_h],
		"map_size_woxels": [Global.World.WoxelDimensions.x,
			Global.World.WoxelDimensions.y],
		"levels_resized": checked,
		"steps": steps,
		"content_shift_woxels": shift,
		"history_cleared": history_cleared,
		"note": ("the top-left origin is kept: the map grows or shrinks on the " +
			"right and bottom. Nothing placed is moved, and shrinking does not " +
			"delete what now lies outside the map" if shift == [0, 0] else
			"Dungeondraft moved the map's content by content_shift_woxels; " +
			"shrinking does not delete what now lies outside the map") }
	if better_terrain != null:
		reply["better_terrain_layers"] = "refit"
	elif shift != [0, 0] and _better_terrain_info().loaded:
		reply["better_terrain_warning"] = ("Better Terrain Tool %s has not been checked " +
			"with this bridge, so its layers may not have moved with the content") \
			% _better_terrain_info().version
	return _ok(reply)

# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------

# Everything the bridge writes lands in one directory the mod owns. Callers pass
# a bare filename, never a path: anything containing a separator is refused, so
# there is no traversal to validate and no caller-supplied directory to honour.
const OUTPUT_SUBDIR := "mcp_output"

func _output_path(raw) -> String:
	var name = str(raw)
	# Reject rather than normalize. A caller that sent a path has a bug, and
	# silently rewriting it to a different location hides that from them — they
	# would look for the file where they asked for it and not find it.
	if name.find("/") != -1 or name.find("\\") != -1:
		return ""
	if name == "" or name.begins_with("."):
		return ""

	if name.find(":") != -1:
		return ""
	# Filesystems cap a single component around 255 bytes, and a name at that
	# edge fails at save time with an error that says nothing useful. 128 is
	# well clear of it and far longer than any real output name.
	if name.length() > 128:
		return ""

	for i in range(name.length()):
		var code = name.ord_at(i)
		if code < 0x20 or code == 0x7F:
			return ""

	var allowed = [".png", ".jpg", ".jpeg", ".webp", ".json", ".vtt", ".dd2vtt"]
	var has_ext = false
	for e in allowed:
		if name.to_lower().ends_with(e):
			has_ext = true
			break
	if not has_ext:
		name += ".png"
	var base = OS.get_environment("BATTLEMAP_MCP_CAPTURE_DIR")
	if base == "": base = _state_directory().plus_file(OUTPUT_SUBDIR)
	if not base.is_abs_path(): return ""
	var dir = Directory.new()
	if not dir.dir_exists(base):
		if dir.make_dir_recursive(base) != OK:
			return ""
	return base + "/" + name

# Grab the current window (what's on screen) to a PNG. Synchronous: the texture
# holds the last drawn frame, so no yield is needed inside update().
func _screenshot(req : Dictionary) -> Dictionary:
	var path = _output_path(req.get("name", "screenshot.png"))
	if path == "": return _err("invalid 'name': pass a bare filename, not a path")
	var img = Global.World.get_viewport().get_texture().get_data()
	if img == null: return _err("viewport capture returned null")
	img.flip_y()
	var err = img.save_png(path)
	if err != OK: return _err("save_png failed (err %d): %s" % [err, path])
	return _ok({ "path": path, "width": img.get_width(), "height": img.get_height() })

const EXPORT_MAX_PIXELS := 16384
# Longest seen before the first chunk: well under a second. Generous on purpose.
const EXPORT_START_GRACE_MS := 20000
# After the camera returns, the file lands in the same frame. Seconds of margin.
const EXPORT_RETURN_GRACE_MS := 5000
const EXPORT_OVERDUE_MS := 600000
const OPERATION_HISTORY := 16

var _export_job = null
const EXPORT_DEFAULT_QUALITY := 90
var _operations := []
var _operation_serial := 0

func _export_running() -> bool:
	_tick_export_job()
	return _export_job != null

func _export_pixels(ppi : int) -> Array:
	var dims = Global.World.WoxelDimensions
	return [int(ceil(dims.x / 256.0 * ppi)), int(ceil(dims.y / 256.0 * ppi))]

func _camera_key() -> Array:
	var cam = _camera()
	if cam == null: return []
	return [cam.global_position.x, cam.global_position.y, cam.zoom.x, cam.zoom.y]

func _operation_view(job : Dictionary) -> Dictionary:
	var end_ms = job["finished_ms"] if job["finished_ms"] >= 0 else OS.get_ticks_msec()
	var view := { "operation_id": job["operation_id"], "kind": job["kind"],
		"state": job["state"], "path": job["path"], "format": job["format"],
		"ppi": job["ppi"], "pixels": job["pixels"],
		"chunks_rendered": job["chunks_rendered"],
		"elapsed_ms": end_ms - job["started_ms"] }
	if job["error"] != "": view["error"] = job["error"]
	if job.get("grid") != null: view["grid"] = job["grid"]
	if job["overdue"]:
		view["overdue"] = true
		view["recovery"] = ("rendering for over %d s with the camera away from where " +
			"it started, so the exporter cannot be confirmed stopped and edits stay " +
			"refused. The lock releases by itself if the export finishes. If it " +
			"does not, restart Dungeondraft, saving from its File menu first if the " +
			"map has unsaved work.") % [EXPORT_OVERDUE_MS / 1000]
	return view

const EDITOR_ONLY_OVERLAYS := ["SketchLayerRoot"]

func _hide_editor_overlays() -> Array:
	var hidden := []
	if Global.World == null:
		return hidden
	for child in Global.World.get_children():
		if not (child is CanvasItem) or not child.visible:
			continue
		for name in EDITOR_ONLY_OVERLAYS:
			if str(child.name).find(name) != -1:
				child.visible = false
				hidden.append(child)
				break
	return hidden

func _settle_export(state : String, error : String) -> void:
	var job = _export_job
	# Give back the quality the user's Export window chose. The unset 0 is not
	# worth restoring: it is what produced the broken JPGs.
	var before = int(job.get("quality_before", -1))
	if before >= 1 and before <= 100 and Global.Exporter.has_method("set_Quality"):
		Global.Exporter.set_Quality(before)
	var grid_mesh = Global.World.get("GridMesh") if Global.World != null else null
	if job.get("grid_before") != null and grid_mesh != null:
		grid_mesh.visible = bool(job["grid_before"])
	for overlay in job.get("overlays_hidden", []):
		if is_instance_valid(overlay):
			overlay.visible = true
	job["overlays_hidden"] = []
	# A Universal VTT export staged its level; clear it if the exporter did not.
	if job.get("format") == "dd2vtt" and Global.World != null and Global.World.get_SourceLevel() != null:
		Global.World.RestoreLevelsPostExport()
	job["state"] = state
	job["error"] = error
	job["finished_ms"] = OS.get_ticks_msec()
	_operations.append(job)
	while _operations.size() > OPERATION_HISTORY:
		_operations.pop_front()
	_export_job = null
	print("[mcp-bridge] export %s %s after %d ms, %d chunks%s" % [job["operation_id"],
		state, job["finished_ms"] - job["started_ms"], job["chunks_rendered"],
		(": " + error) if error != "" else ""])

func _tick_export_job() -> void:
	if _export_job == null:
		return
	var job = _export_job
	var now = OS.get_ticks_msec()
	var key = _camera_key()
	var moved = key != job["camera_before"]
	if moved:
		var k = str(key)
		if not job["seen"].has(k):
			job["seen"][k] = true
			job["chunks_rendered"] = job["seen"].size()
		job["last_move_ms"] = now
	if File.new().file_exists(job["path"]):
		_settle_export("completed", "")
	elif job["chunks_rendered"] == 0 and now - job["started_ms"] > EXPORT_START_GRACE_MS:
		_settle_export("failed", ("the exporter never started: the camera did not " +
			"move in %d s and no file was written. Dungeondraft abandons an export " +
			"silently when it cannot render it.") % [EXPORT_START_GRACE_MS / 1000])
	elif job["chunks_rendered"] > 0 and not moved \
			and now - job["last_move_ms"] > EXPORT_RETURN_GRACE_MS:
		_settle_export("failed", ("the exporter rendered %d chunks and restored the " +
			"camera without writing %s") % [job["chunks_rendered"], job["path"]])
	elif not job["overdue"] and now - job["started_ms"] > EXPORT_OVERDUE_MS:
		# Flag it, and keep the lock: see the note above EXPORT_MAX_PIXELS.
		job["overdue"] = true
		print("[mcp-bridge] export %s overdue after %d ms, %d chunks; still locked"
			% [job["operation_id"], now - job["started_ms"], job["chunks_rendered"]])

func _vtt_object_outlines(_req : Dictionary) -> Dictionary:
	var level = Global.World.GetCurrentLevel()
	if level == null:
		return _err("no current level")
	var position = Global.World.levels.find(level)
	if position < 0:
		return _err("the current level is not in the world's level list")
	if Global.World.get_SourceLevel() != null:
		return _err("an export has a level staged; wait for it to finish")
	Global.World.SetSourceLevel(position)
	var outlines = Global.Exporter.ExportObjectsLOS()
	Global.World.RestoreLevelsPostExport()
	if typeof(outlines) != TYPE_ARRAY:
		return _err("Dungeondraft returned no object outlines")
	return _ok({ "level_id": level.ID, "outlines": outlines })

func _export_map(req : Dictionary) -> Dictionary:
	_operation_serial += 1
	var name = str(req.get("name", ""))
	if name == "":
		name = "export-%d-%d.png" % [OS.get_unix_time(), _operation_serial]
	var path = _output_path(name)
	if path == "": return _err("invalid 'name': pass a bare filename, not a path")
	# Completion is the file appearing, so a file that already exists would
	# settle the operation before a single chunk rendered.
	if File.new().file_exists(path):
		return _err("%s already exists; export to a new filename" % name)
	var ppi = int(req.get("ppi", 40))
	if ppi < 1:
		return _err("ppi must be at least 1")

	var fmt = str(req.get("format", "png")).to_lower()
	var mode = 0
	if fmt == "png": mode = 0
	elif fmt == "jpg" or fmt == "jpeg": mode = 1
	elif fmt == "webp": mode = 2
	elif fmt == "dd2vtt": mode = 3
	else: return _err("unknown format '" + fmt + "'; use png, jpg, webp or dd2vtt.")

	if mode == 3:
		if _saving():
			return _saving_refusal("a dd2vtt export stages a level that a save must not see")
		if Global.World.levels.find(Global.World.GetCurrentLevel()) < 0:
			return _err("the current level is not in the world's level list")
	var pixels = _export_pixels(ppi)
	if pixels[0] > EXPORT_MAX_PIXELS or pixels[1] > EXPORT_MAX_PIXELS:
		var tiles = max(Global.World.WoxelDimensions.x, Global.World.WoxelDimensions.y) / 256.0
		return _err(("%d ppi renders %dx%d px, and Dungeondraft silently abandons " +
			"exports over %d px on a side. The most this map allows is %d ppi.")
			% [ppi, pixels[0], pixels[1], EXPORT_MAX_PIXELS,
			int(floor(EXPORT_MAX_PIXELS / tiles))])

	var quality = int(req.get("quality", EXPORT_DEFAULT_QUALITY))
	if quality < 1 or quality > 100:
		return _err("quality must be 1 to 100")
	if _camera() == null:
		return _err("no editor camera; the exporter renders through it")

	var grid_before = null
	if req.has("grid"):
		if typeof(req["grid"]) != TYPE_BOOL:
			return _err("grid must be true or false")
		var grid_mesh = Global.World.get("GridMesh")
		if grid_mesh == null:
			return _err("this map has no grid mesh to show or hide")
		grid_before = grid_mesh.visible
	var quality_before = -1
	if Global.Exporter.has_method("get_Quality") and Global.Exporter.has_method("set_Quality"):
		quality_before = int(Global.Exporter.get_Quality())
		Global.Exporter.set_Quality(quality)
	if grid_before != null:
		Global.World.get("GridMesh").visible = bool(req["grid"])
	var overlays_hidden = _hide_editor_overlays()
	_export_job = { "operation_id": "export-%d-%d" % [OS.get_unix_time(), _operation_serial],
		"kind": "export", "state": "rendering", "path": path, "format": fmt,
		"ppi": ppi, "pixels": pixels, "chunks_rendered": 0, "seen": {},
		"camera_before": _camera_key(), "started_ms": OS.get_ticks_msec(),
		"last_move_ms": -1, "finished_ms": -1, "error": "", "overdue": false,
		"quality": quality, "quality_before": quality_before,
		"grid": req.get("grid"), "grid_before": grid_before,
		"overlays_hidden": overlays_hidden }

	if mode == 3:
		Global.World.SetSourceLevel(Global.World.levels.find(Global.World.GetCurrentLevel()))
	Global.Exporter.Start(mode, ppi, path)
	return _ok(_operation_view(_export_job))

# Status of an export: the one rendering, or one of the last OPERATION_HISTORY
# settled. Without an id, lists them all.
func _get_operation(req : Dictionary) -> Dictionary:
	_tick_export_job()
	var wanted = str(req.get("operation_id", ""))
	if wanted == "":
		var recent := []
		for job in _operations:
			recent.append(_operation_view(job))
		return _ok({ "current": _operation_view(_export_job) if _export_job != null else null,
			"recent": recent })
	if _export_job != null and _export_job["operation_id"] == wanted:
		return _ok(_operation_view(_export_job))
	for job in _operations:
		if job["operation_id"] == wanted:
			return _ok(_operation_view(job))
	return _err(("unknown operation %s: the bridge keeps the last %d, and forgets " +
		"all of them when a map is opened or Dungeondraft restarts")
		% [wanted, OPERATION_HISTORY])

func _camera():
	return Global.get("Camera")

func _viewport_size() -> Vector2:
	return Global.World.get_viewport().get_visible_rect().size

# `fit` picks the closest level that still shows at least raw zoom `z`, so a
# framed box stays whole; otherwise the nearest level (by ratio) is used.
func _apply_zoom(cam, z : float, fit := false) -> void:
	z = max(0.01, z)
	var options = Global.Editor.get("ZoomOptions")
	var levels = Global.Editor.get("ZoomLevels")
	if options == null or not is_instance_valid(options) or levels == null \
			or levels.size() == 0 or options.get_item_count() != levels.size() \
			or not cam.has_method("SetZoom"):
		cam.zoom = Vector2(z, z)
		return
	# The raw zoom of the 100% level, measured rather than assumed.
	cam.SetZoom(1.0)
	var unit = cam.zoom.x
	if unit <= 0.0:
		unit = ZOOM_UNIT_FALLBACK
	_zoom_unit = unit
	var best := -1
	var best_cost := INF
	var widest := 0
	for i in range(levels.size()):
		var level = float(levels[i])
		if level <= 0.0:
			continue
		if level < float(levels[widest]):
			widest = i
		var raw = unit / level
		var cost
		if fit:
			if raw < z * 0.999:
				continue
			cost = raw - z
		else:
			cost = abs(log(raw / z))
		if cost < best_cost:
			best = i
			best_cost = cost
	if best == -1:
		best = widest
	# Choosing an entry is how a user zooms. It is also the Unofficial Patch's
	# own exit from its pinned extended zoom, which re-applied that zoom every
	# frame and silently undid a bridge zoom.
	options.select(best)
	options.emit_signal("item_selected", best)
	var want = unit / float(levels[best])
	if abs(cam.zoom.x - want) > 0.001 and Global.Editor.has_method("_on_ZoomOptions_item_selected"):
		Global.Editor._on_ZoomOptions_item_selected(best)

func _camera_state(cam) -> Dictionary:
	var state = {
		"position": _vec(cam.global_position),
		"zoom": cam.zoom.x,
		"viewport_size": _vec(_viewport_size()),
	}

	var options = Global.Editor.get("ZoomOptions")
	if options == null or not is_instance_valid(options) or not options.has_method("get_item_text"):
		return state
	var index = int(options.selected)
	if index < 0 or index >= options.get_item_count():
		return state
	var shown = options.get_item_text(index)
	state["zoom_label"] = shown
	var levels = Global.Editor.get("ZoomLevels")
	if levels == null or index >= levels.size() or float(levels[index]) <= 0.0 or cam.zoom.x <= 0.0:
		return state
	var unit = _zoom_unit if _zoom_unit > 0.0 else ZOOM_UNIT_FALLBACK
	var menu_raw = unit / float(levels[index])
	if abs(cam.zoom.x - menu_raw) > 0.001 * cam.zoom.x:
		state["zoom_label"] = str(int(round(100.0 * unit / cam.zoom.x))) + "%"
		state["zoom_menu"] = shown
	return state

func _get_camera() -> Dictionary:
	var cam = _camera()
	if cam == null: return _err("camera not available")
	return _ok(_camera_state(cam))

func _set_camera(req : Dictionary) -> Dictionary:
	var cam = _camera()
	if cam == null: return _err("camera not available")
	if req.has("x") or req.has("y"):
		cam.global_position = _xy(req, cam.global_position)
	if req.has("zoom"):
		_apply_zoom(cam, float(req["zoom"]))
	return _ok(_camera_state(cam))

# Center the camera on a single element (any kind, incl. text). Optional zoom.
func _focus_element(req : Dictionary) -> Dictionary:
	var cam = _camera()
	if cam == null: return _err("camera not available")
	var node = _resolve(req)
	if node == null: return _err("no element with id " + str(req.get("id")))
	var pos = _element_position(node)
	if pos == null: return _err("element has no position to focus")
	cam.global_position = pos
	if req.has("zoom"):
		_apply_zoom(cam, float(req["zoom"]))
	return _ok({ "id": req.get("id"), "focused": _vec(pos), "camera": _camera_state(cam) })

func _fit_elements(req : Dictionary) -> Dictionary:
	var cam = _camera()
	if cam == null: return _err("camera not available")
	# With no ids, frame the whole map. Calling fit_elements() to see what you
	# have just built is the obvious thing to do, and it used to fail with
	# "no elements with bounds to fit" on a map holding 569 objects.
	var ids = req.get("ids", [])
	if ids.size() == 0:
		var cam0 = _camera()
		var dims = Global.World.WoxelDimensions
		cam0.global_position = Vector2(dims.x * 0.5, dims.y * 0.5)
		var vp = cam0.get_viewport().size
		var pad0 = 1.0 + float(req.get("pad", 0.05))
		_apply_zoom(cam0, max(dims.x / vp.x, dims.y / vp.y) * pad0, true)
		# Same response shape as the id path below, so a caller can parse one
		# thing. These used to differ — {fitted, position, zoom} here versus
		# {fit, missing, center, bounds, camera} there — for the same tool.
		return _ok({ "fit": "whole map", "missing": [],
			"center": _vec(cam0.global_position),
			"bounds": [[0, 0], [dims.x, dims.y]],
			"camera": _camera_state(cam0) })

	var mn = Vector2(INF, INF)
	var mx = Vector2(-INF, -INF)
	var used := 0
	var missing := []
	for ident in ids:
		var node = Global.World.GetNodeByID(int(ident))
		var rect = null
		if node != null:
			rect = _element_rect(node)
		if rect == null:
			missing.append(ident)
			continue
		mn.x = min(mn.x, rect.position.x); mn.y = min(mn.y, rect.position.y)
		mx.x = max(mx.x, rect.end.x); mx.y = max(mx.y, rect.end.y)
		used += 1
	if used == 0:
		return _err("no elements with bounds to fit")
	var center = (mn + mx) * 0.5
	cam.global_position = center
	# Zoom so the box fits: zoom (Camera2D) = world_span / viewport_span.
	var pad = 1.0 + float(req.get("pad", 0.15))
	var raw = mx - mn
	var vp = _viewport_size()
	var z
	if raw.length() < 1.0:
		# Degenerate box (one point, no derivable bounds): use a sane close zoom
		# instead of slamming to the minimum and burying the camera in a pixel.
		z = 1.0
	else:
		var span = raw * pad
		z = max(span.x / max(vp.x, 1.0), span.y / max(vp.y, 1.0))
	_apply_zoom(cam, z, raw.length() >= 1.0)
	return _ok({
		"fit": used, "missing": missing,
		"center": _vec(center), "bounds": [_vec(mn), _vec(mx)],
		"camera": _camera_state(cam),
	})

# A representative world point for any element kind: the center of its bounding
# rect (so walls/large props focus on their middle, not their anchor).
func _element_position(node):
	var rect = _element_rect(node)
	if rect != null:
		return rect.position + rect.size * 0.5
	return null

func _element_rect(node):
	if _is_text(node):
		return node.get_global_rect()

	if node.get("WallID") != null and node.get("Direction") != null:
		var ppos = node.get("position")
		if ppos != null and ppos is Vector2:
			var pradius = node.get("Radius")
			var half = float(pradius) if pradius != null else 64.0
			return Rect2(ppos - Vector2(half, half), Vector2(half * 2.0, half * 2.0))
	var grect = node.get("GlobalRect")
	if grect != null and grect is Rect2 and grect.size.length() > 0.0:
		return grect
	var prect = node.get("Rect")
	if prect != null and prect is Rect2 and prect.size.length() > 0.0:
		return prect
	# A prop's Rect can be empty until DD computes it; derive bounds from the
	# Sprite's texture size * node scale, centered on the node position.
	if node is Node2D:
		var spr = node.get("Sprite")
		if spr != null and spr.has_method("get_texture") and spr.get_texture() != null:
			var tsize = spr.get_texture().get_size() * node.scale
			if tsize.length() > 0.0:
				return Rect2(node.position - tsize * 0.5, tsize)
	var pts = node.get("Points")
	if pts != null and pts is PoolVector2Array and pts.size() > 0:
		var mn = Vector2(INF, INF)
		var mx = Vector2(-INF, -INF)
		for p in pts:
			mn.x = min(mn.x, p.x); mn.y = min(mn.y, p.y)
			mx.x = max(mx.x, p.x); mx.y = max(mx.y, p.y)
		return Rect2(mn, mx - mn)
	if node is Node2D:
		return Rect2(node.position, Vector2())
	return null

# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------

func _select_elements(req : Dictionary) -> Dictionary:
	var stool = Global.Editor.Tools["SelectTool"]
	# An element another request is moving into or out of the map this frame
	# has no parent yet; selecting it then reads a stale tree. Refuse before
	# the tool is touched, so a refusal has no side effect.
	var wanted := []
	for ident in req.get("ids", []):
		var wanted_node = Global.World.GetNodeByID(int(ident))
		if wanted_node != null:
			wanted.append(wanted_node)
	var pending = _tree_pending_error(wanted)
	if pending != "": return _err(pending)

	stool.Enable()
	_select_tool_enabled = true
	stool.DeselectAll()
	var n := 0
	for ident in req.get("ids", []):
		var node = Global.World.GetNodeByID(int(ident))
		if node != null:
			stool.SelectThing(node, true)
			n += 1
	stool.EnableTransformBox(true)
	# Report what could NOT be selected. Asking for 5 ids and getting 2 is a
	# fact the caller needs; "selected: 2" alone does not say which vanished.
	var missing := []
	for ident in req.get("ids", []):
		if Global.World.GetNodeByID(int(ident)) == null:
			missing.append(int(ident))
	return _ok({ "selected": n, "missing": missing })

func _clear_selection() -> Dictionary:
	# Safe only once the tool has been enabled; see _select_elements.
	if not _select_tool_enabled:
		return _ok({ "cleared": false,
			"reason": "nothing selected through this bridge yet" })
	Global.Editor.Tools["SelectTool"].DeselectAll()
	return _ok({ "cleared": true })

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

func _collection(level, kind : String) -> Node:
	return level.get(COLLECTIONS[kind])

func _is_preview(node) -> bool:
	return node.has_meta("preview") and bool(node.get_meta("preview"))

func _wall_mounted_portals(level) -> Array:
	var out := []
	for wall in level.Walls.get_children():
		var wall_portals = wall.get("Portals")
		if wall_portals == null:
			continue
		for portal in wall_portals:
			out.append(portal)
	return out

# Real children of a collection: everything a caller placed, and none of the
# tool previews sharing the node with them.
func _real_children(level, kind : String) -> Array:
	var out := []
	for node in _collection(level, kind).get_children():
		if not _is_preview(node):
			out.append(node)
	return out

func _new_object(level, sorting : int, layer : int = DEFAULT_OBJECT_LAYER):
	var prop = level.Objects.CreateObject(sorting)
	if prop == null:
		return null
	prop.set_meta("preview", false)

	prop.z_index = layer
	return prop

func _mark_saveable(node):
	if node != null and is_instance_valid(node):
		node.set_meta("preview", false)
	return node

func _new_light(level):
	var light = level.Lights.CreateLight(false)
	if light != null:
		light.set_meta("preview", false)
	return light

func _id(node) -> int:
	if node.has_meta("node_id"):
		return int(node.get_meta("node_id"))
	var nid = Global.World.AssignNodeID(node)
	if nid != null:
		return int(nid)
	if node.has_meta("node_id"):
		return int(node.get_meta("node_id"))
	return -1

func _resolve(req : Dictionary):
	if not req.has("id"):
		return null
	return Global.World.GetNodeByID(int(req["id"]))

# A DD Text node extends LineEdit (a Control), so GetSelectableType doesn't
# classify it and it has no Node2D `.position` — special-case it up front.
func _is_text(node) -> bool:
	return (node is Control) and node.has_method("SetFontSize")

var _opaque_rects := {}

func _opaque_rect(tex) -> Array:
	var key = str(tex.resource_path)
	if key != "" and _opaque_rects.has(key):
		return _opaque_rects[key]
	var out := []
	var img = tex.get_data()
	if img != null and not img.is_empty():
		if img.is_compressed():
			img.decompress()
		if not img.is_compressed():
			var used = img.get_used_rect()
			out = [used.position.x, used.position.y, used.size.x, used.size.y]
	if key != "":
		_opaque_rects[key] = out
	return out

func _describe(node, want_points : bool = true, want_opaque : bool = false) -> Dictionary:
	# A wall-mounted portal carries a WallID script var and lives under its wall;
	# describe it richly (position + outward normal) like list_elements does.
	if _is_mounted_portal(node):
		var parent = node.get_parent()
		if parent != null:
			return _describe_wall_portal(node, parent)
	if _is_text(node):
		# DD Text extends LineEdit (Control): position is rect_position, the
		# string is the inherited `.text`, and size/color are the `fontSize` /
		# `fontColor` members. LineEdit has no rotation, so none is reported.
		var td := {
			"id": _id(node), "kind": "text",
			"position": _vec(node.rect_position),
			"text": node.text,
		}
		var fsize = node.get("fontSize")
		if fsize != null:
			td["size"] = int(fsize)
		var fcolor = node.get("fontColor")
		if fcolor != null and fcolor is Color:
			td["color"] = "#" + _html(fcolor, false)
		var fname = node.get("fontName")
		if fname != null and str(fname) != "":
			td["font"] = str(fname)
		return td
	var stool = Global.Editor.Tools["SelectTool"]
	var t = stool.GetSelectableType(node)
	var d := { "id": _id(node), "kind": KIND_NAMES.get(t, "unknown") }
	if _is_free_portal(node): d["kind"] = "portal"
	if node is Node2D:
		d["position"] = _vec(node.position)
		d["rotation"] = rad2deg(node.rotation)
		d["scale"] = node.scale.x

		d["layer"] = _pattern_draw_layer(node) if d.get("kind") == "pattern" else node.z_index
	var tex = _texture_of(node, t)
	if tex != null:
		d["asset"] = tex.resource_path

		var tex_size = tex.get_size()
		if tex_size.x > 0 and tex_size.y > 0:
			d["texture_size"] = _vec(tex_size)
			if want_opaque:
				var opaque = _opaque_rect(tex)
				if opaque.size() == 4:
					d["opaque_rect"] = opaque
	var col = _read_node_color(node)
	if col != null:
		d["color"] = "#" + _html(col, false)

	var shadow = node.get("HasShadow")
	if shadow != null:
		d["shadow"] = shadow
	var blocks_light = node.get("BlockLight")
	if blocks_light != null:
		d["block_light"] = bool(blocks_light)

	if d.get("kind") == "object" and node is Node2D:
		d["layer"] = node.z_index

	if d.get("kind") == "roof":
		var ridge = node.get("points")
		if ridge != null:
			var ridge_out := []
			for ridge_point in ridge:
				if ridge_point is Vector2:
					ridge_out.append(_vec(node.to_global(ridge_point) if node is Node2D
						else ridge_point))
			d["points"] = ridge_out
		var roof_width = node.get("width")
		if roof_width != null:
			d["width"] = float(roof_width)
		var roof_type = node.get("type")
		if roof_type != null:
			d["roof_type"] = int(roof_type)
		var shaded = node.get("shade")
		if shaded != null:
			d["sunlight"] = bool(shaded)
		var contrast = node.get("shadeContrast")
		if contrast != null:
			d["sun_contrast"] = float(contrast)

	# Lights are Light2D: everything add_light writes should read back, or the
	# model cannot check its own lighting without a screenshot. These were all
	# settable and none was readable.
	var energy = node.get("energy")
	if energy != null:
		d["energy"] = float(energy)
		var lc = node.get("color")
		if lc != null and lc is Color:
			d["color"] = "#" + _html(lc, false)
		var reach = node.get("texture_scale")
		if reach != null:
			d["range"] = float(reach)
		var sh = node.get("shadow_enabled")
		if sh != null:
			d["shadows"] = bool(sh)
	var mod_tint = _read_node_modulate(node)
	if mod_tint != null:

		d["modulate"] = "#" + _html(mod_tint, false)

	var loop = node.get("Loop")
	if loop != null:
		d["loop"] = bool(loop)
	# 0=auto, 1=manual, 2=cave: build_room shares a wall only with its own type.
	if d.get("kind") == "wall":
		var wall_type = node.get("Type")
		if wall_type != null:
			d["wall_type"] = int(wall_type)

	if want_points:
		var pts = node.get("Points")
		if node is Polygon2D: pts = node.polygon
		if pts != null and pts.size() > 0:
			var out := []

			for pt in pts:
				if node is Node2D:
					out.append(_vec(node.to_global(pt)))
				else:
					out.append(_vec(pt))
			d["points"] = out
	return d

# The Texture behind a node, or null. Where the texture lives depends on the
# kind: most engine types expose a `Texture` member, paths and lights answer
# get_texture(), and a roof keeps its own under TilesTexture.
func _texture_of(node, kind : int):
	var tex = null
	if kind in [1, 2, 3, 4]:
		tex = node.get("Texture")
	elif kind in [5, 6]:
		if node.has_method("get_texture"):
			tex = node.get_texture()
	elif kind == 8:
		tex = node.get("TilesTexture")
	if tex != null and tex is Texture:
		return tex
	return null

func _texture_path(node, kind : int) -> String:
	var tex = _texture_of(node, kind)
	if tex != null:
		return tex.resource_path
	return ""

# Cache of category -> { asset_path: true }, built lazily on first use.
var _asset_index := {}
var _asset_index_packs := ""

var _mask_fractions := {}

func _mask_fraction(tex) -> float:
	var key = str(tex.resource_path) if tex != null else ""
	if key != "" and _mask_fractions.has(key):
		return _mask_fractions[key]
	var fraction = _measure_mask_fraction(tex)
	if key != "":
		_mask_fractions[key] = fraction
	return fraction

func _measure_mask_fraction(tex) -> float:
	if tex == null or not tex.has_method("get_data"):
		return -1.0
	var img = tex.get_data()
	if img == null:
		return -1.0
	var tw = img.get_width()
	var th = img.get_height()
	if tw < 2 or th < 2:
		return -1.0
	var rule = _pack_mask_rule(str(tex.resource_path))
	img.lock()
	var steps := 24
	var opaque := 0
	var masked := 0
	for j in range(steps):
		for i in range(steps):
			var px = int(float(i) / float(steps - 1) * float(tw - 1))
			var py = int(float(j) / float(steps - 1) * float(th - 1))
			var col = img.get_pixel(px, py)
			if col.a < 0.5:
				continue
			opaque += 1

			if col.g <= 0.004 and col.b <= 0.004 and col.r >= MASK_VISIBLE_RED \
					and (rule.empty() or _passes_mask_rule(col, rule)):
				masked += 1
	img.unlock()
	if opaque == 0:
		return 0.0
	return float(masked) / float(opaque)

func _passes_mask_rule(col : Color, rule : Dictionary) -> bool:
	if abs(col.g - col.b) > rule["red_tolerance"]:
		return false
	if 1.0 - (col.g + col.b) * 0.5 < rule["min_saturation"]:
		return false
	return col.r - (col.g + col.b) * 0.5 > rule["min_redness"]

# The overriding mask rule of the pack a texture comes from, or {} when the
# texture is not from a pack or the pack keeps Dungeondraft's defaults.
func _pack_mask_rule(path : String) -> Dictionary:
	if not path.begins_with(PACKS_DIR + "/"):
		return {}
	var pack_id = path.substr(PACKS_DIR.length() + 1).split("/")[0]
	if _pack_mask_rules.has(pack_id):
		return _pack_mask_rules[pack_id]
	var rule := {}
	var overrides = _read_pack_manifest(pack_id).get("custom_color_overrides")
	if typeof(overrides) == TYPE_DICTIONARY and bool(overrides.get("enabled", false)):
		rule = {
			"min_redness": float(overrides.get("min_redness", 0.1)),
			"red_tolerance": float(overrides.get("red_tolerance", 0.04)),
			"min_saturation": float(overrides.get("min_saturation", 0.0)),
		}
	_pack_mask_rules[pack_id] = rule
	return rule

func _asset_tex(category : String, asset):
	if not _asset_listed(category, asset):
		return null
	var tex = Script.GetAssetTexture(category, asset)
	if tex == null:

		tex = Script.GetAssetTexture(category, asset)
	return tex

func _unincluded_pack_texture(asset : String):
	var pack_id = _pack_id_of(asset)
	if pack_id == "" or asset.find("..") >= 0 or _included_pack_ids().has(pack_id):
		return null
	var opt_in = _read_pack_manifest(pack_id).get("allow_3rd_party_mapping_software_to_read")
	if typeof(opt_in) == TYPE_BOOL and not opt_in:
		return null
	var ext = asset.get_extension().to_lower()
	if not (ext in ["png", "webp", "jpg", "jpeg"]):
		return null
	var f = File.new()
	if not f.file_exists(asset) or f.open(asset, File.READ) != OK:
		return null
	var bytes = f.get_buffer(f.get_len())
	f.close()
	var img = Image.new()
	var err = ERR_FILE_UNRECOGNIZED
	if ext == "webp":
		err = img.load_webp_from_buffer(bytes)
	elif ext == "png":
		err = img.load_png_from_buffer(bytes)
	else:
		err = img.load_jpg_from_buffer(bytes)
	if err != OK or img.is_empty():
		return null
	var tex = ImageTexture.new()
	tex.create_from_image(img, 0)
	return tex

func _objects_asset_problem(asset : String) -> String:
	if not _asset_listed("Objects", asset):
		return "is not an Objects asset"
	if _asset_tex("Objects", asset) == null:
		return ("is listed as an Objects asset, but Dungeondraft returned no " +
			"texture for it (twice)")
	return ""

func _asset_listed(category : String, asset) -> bool:
	if typeof(asset) != TYPE_STRING or asset == "":
		return false
	# GetAssetList is cached per category, but opening a map re-scopes the
	# library while the packs themselves stay mounted. Without this, the cache
	# keeps offering assets the newly opened map cannot keep.
	var signature = _manifest_signature()
	if signature != _asset_index_packs:
		_asset_index = {}
		_asset_index_packs = signature
	if not _asset_index.has(category):

		if not (category in ASSET_CATEGORIES):
			return false
		var known := {}
		var all = Script.GetAssetList(category)
		if all != null:
			for path in all:
				known[str(path)] = true
		_asset_index[category] = known
	return _asset_index[category].has(asset)

# Each axis on its own: set_camera(x=4000) used to keep both, report success
# and move nothing.
func _xy(req : Dictionary, fallback : Vector2) -> Vector2:
	return Vector2(float(req.get("x", fallback.x)), float(req.get("y", fallback.y)))

func _vec(v : Vector2) -> Array:
	return [v.x, v.y]

func _points(raw) -> PoolVector2Array:
	var pts := PoolVector2Array()
	if typeof(raw) != TYPE_ARRAY:
		return pts
	for p in raw:
		if typeof(p) == TYPE_ARRAY and p.size() >= 2:
			pts.append(Vector2(float(p[0]), float(p[1])))
	return pts

func _is_hex_color(t : String) -> bool:
	var h = t
	if h.begins_with("#"):
		h = h.substr(1)
	if not (h.length() in [3, 4, 6, 8]):
		return false
	for i in range(h.length()):
		var ch = h.substr(i, 1).to_lower()
		if "0123456789abcdef".find(ch) == -1:
			return false
	return true

func _color(v, fallback : Color) -> Color:
	if typeof(v) == TYPE_STRING and v != "":
		if not _is_hex_color(v):
			return fallback
		return Color(v)
	if typeof(v) == TYPE_ARRAY and v.size() >= 3:
		var a = 1.0
		if v.size() >= 4:
			a = float(v[3])
		return Color(float(v[0]), float(v[1]), float(v[2]), a)
	return fallback

func _html(c : Color, alpha : bool) -> String:
	var out = ""
	for v in ([c.a, c.r, c.g, c.b] if alpha else [c.r, c.g, c.b]):

		var x = Color(float(v) * 255.0, 0, 0).r
		var n = floor(x)
		var frac = x - n
		if frac > 0.5 or (frac == 0.5 and int(n) % 2 == 1):
			n += 1
		out += "%02x" % int(clamp(n, 0, 255))
	return out

func _set_node_color(node, color : Color) -> String:
	if node.has_method("SetColor"):
		node.SetColor(color)
		return "SetColor"
	if node.has_method("SetCustomColor"):
		node.SetCustomColor(color)
		return "SetCustomColor"
	return ""

# A node tint is not saved by Dungeondraft, so every request for one is refused
# before anything changes.
func _refuse_modulate(req : Dictionary):
	if req.has("modulate") and str(req.get("modulate", "")) != "":
		return _err("modulate is unavailable because Dungeondraft does not preserve it when saving and reopening. No changes were made.")
	return null

# Is req[key] a colour this bridge can actually use? _color() falls back to a
# default rather than failing, so every caller that cares must ask first.
func _color_requested(req : Dictionary, key : String) -> bool:
	if not req.has(key):
		return false
	var v = req[key]
	if typeof(v) == TYPE_STRING:
		return v != "" and _is_hex_color(v)
	return typeof(v) == TYPE_ARRAY and v.size() >= 3

func _set_node_modulate(node, color : Color) -> bool:
	if node.has_method("set_modulate"):
		node.set_modulate(color)
		return true
	return false

func _read_node_color(node):
	if node.has_method("get_Color"):
		var c = node.get_Color()
		if c is Color:
			return c
	if node.has_method("HasCustomColor") and node.has_method("GetCustomColor"):
		if node.HasCustomColor():
			var cc = node.GetCustomColor()
			if cc is Color:
				return cc

	var prop_color = node.get("Color")
	if prop_color is Color:
		return prop_color
	return null

# Reports a node's multiplicative tint only when it has actually been changed
# from the identity, so an untinted object does not carry noise in every read.
func _read_node_modulate(node):
	if node.has_method("get_modulate"):
		var m = node.get_modulate()
		if m is Color and not (m.r == 1.0 and m.g == 1.0 and m.b == 1.0 and m.a == 1.0):
			return m
	return null

func _connect_one(source, signal_name : String, method : String) -> void:
	if source == null or not source.has_signal(signal_name):
		return
	if source.is_connected(signal_name, self, method):
		_signals[signal_name] = true
		return
	if source.connect(signal_name, self, method) == OK:
		_signals[signal_name] = true

func _connect_signals() -> void:
	_signals = {}
	_connect_one(Global.Editor, "OnSaveBegin", "_on_save_begin")
	_connect_one(Global.Editor, "OnSaveEnd", "_on_save_end")
	_connect_one(Global.World, "OnAssignNode", "_on_assign_node")
	_connect_one(Global.World, "tree_exiting", "_on_world_exiting")

func _on_world_exiting() -> void:
	_forget_history()

func _on_save_begin(path, is_backing_up) -> void:
	# A save that begins while another never ended means the earlier one died.
	if _save_in_flight and _save_path != "" and _save_path != str(path):
		_save_failed_path = _save_path
	# A new attempt at the failed file; if it dies too, it is recorded again.
	if str(path) == _save_failed_path:
		_save_failed_path = ""
	_save_in_flight = true
	_save_begins += 1
	_save_stale_path = ""
	_save_path = str(path)
	_save_is_backup = bool(is_backing_up)
	_save_started_ms = OS.get_ticks_msec()
	if _verbose:
		print("[mcp-bridge] save begin: %s (backup: %s)" % [_save_path, str(_save_is_backup)])

func _on_save_end() -> void:
	# A backup writes a copy elsewhere; the map's own file is no newer for it.
	if not _save_is_backup:
		_unsaved_edits = 0
		_unsaved_sessions = {}
	_save_in_flight = false
	_save_stale_path = ""
	_saves_seen += 1
	if _save_path != "":
		_last_save_path = _save_path
	if _save_path == _save_failed_path:
		_save_failed_path = ""
	if _verbose:
		print("[mcp-bridge] save end: %s" % _last_save_path)

func _on_assign_node(node) -> void:
	_assign_seq += 1
	_assigned.append({ "seq": _assign_seq, "ref": weakref(node) })
	while _assigned.size() > ASSIGN_LOG_MAX:
		_assigned.pop_front()

# True while Dungeondraft is writing the map. Self-expiring: see SAVE_STALE_MS.
func _saving() -> bool:
	if not _save_in_flight:
		return false
	if OS.get_ticks_msec() - _save_started_ms > SAVE_STALE_MS:
		_save_in_flight = false
		_save_stale_path = _save_path
		_save_failed_path = _save_path
		print("[mcp-bridge] save of %s never reported an end; clearing the guard" % _save_path)
		return false
	return true

func _save_state() -> Dictionary:
	# Call _saving() first: expiring the guard is what records staleness.
	var in_flight = _saving()
	var state := {
		"in_flight": in_flight,
		"path": _save_path,
		"is_backup": _save_is_backup,
		"last_saved": _last_save_path,
		"saves_seen": _saves_seen,
		"unsaved_edits": _unsaved_edits,
		"tracked": _signals.has("OnSaveBegin") and _signals.has("OnSaveEnd"),
	}
	if _save_failed_path != "":
		state["last_failed"] = _save_failed_path
	if _save_stale_path != "":
		state["last_result"] = "stale"
		state["stale_path"] = _save_stale_path

		state["note"] = ("a save of %s started but Dungeondraft never " +
			"reported finishing it, which almost always means its serializer " +
			"threw — look in the Dungeondraft log for an exception under " +
			"World.Save. The file was probably NOT written. Call save_map once: " +
			"if it reports that no save started, Dungeondraft's saving is " +
			"wedged and only a restart recovers, losing unsaved work.") \
			% _save_stale_path
	return state

# Node ids Dungeondraft has assigned since `since`. The id is resolved here
# rather than at signal time because OnAssignNode can fire before the node_id
# metadata is written; entries whose node is gone are reported as freed.
func _get_recent_nodes(req : Dictionary) -> Dictionary:
	if not _signals.has("OnAssignNode"):
		return _err("this build does not emit World.OnAssignNode; " +
			"node ids can only be discovered by placing things yourself")
	var since = int(req.get("since", 0))
	var limit = int(req.get("limit", 200))
	if limit < 1: limit = 1
	if limit > ASSIGN_LOG_MAX: limit = ASSIGN_LOG_MAX

	var nodes := []
	var dropped := false
	if _assigned.size() > 0 and int(_assigned[0]["seq"]) > since + 1:
		dropped = true
	for entry in _assigned:
		if int(entry["seq"]) <= since:
			continue
		if nodes.size() >= limit:
			break
		var node = entry["ref"].get_ref()
		var row := { "seq": int(entry["seq"]) }
		if node == null:
			row["freed"] = true
		else:
			row["id"] = _node_id_or(node, -1)
			row["class"] = node.get_class()
			if node.get("name") != null:
				row["name"] = str(node.name)
		nodes.append(row)
	return _ok({ "nodes": nodes, "next_since": _assign_seq, "dropped_older": dropped,
		"log_capacity": ASSIGN_LOG_MAX })

func _node_id_or(node, fallback : int) -> int:
	if node != null and node.has_meta("node_id"):
		return int(node.get_meta("node_id"))
	return fallback

# Mark the current point in the assignment log, so a handler can report exactly
# which nodes ITS call caused Dungeondraft to create.
func _assign_mark() -> int:
	return _assign_seq

func _assigned_since(mark : int, limit : int = 500) -> Array:
	var ids := []
	var seen := {}
	for entry in _assigned:
		if int(entry["seq"]) <= mark:
			continue
		var node = entry["ref"].get_ref()
		if node == null:
			continue
		var nid = _node_id_or(node, -1)
		if nid >= 0 and not seen.has(nid):
			seen[nid] = true
			ids.append(nid)
		if ids.size() >= limit:
			break
	return ids

func _checkpoint_key(session : String, label : String) -> String:
	return session + "\n" + label

func _checkpoint(req : Dictionary) -> Dictionary:
	var label = str(req.get("label", "")).strip_edges()
	if label == "" or label.length() > 64:
		return _err("'label' is required, up to 64 characters")
	var key = _checkpoint_key(_current_session, label)
	if not _checkpoints.has(key) and _checkpoints.size() >= MAX_CHECKPOINTS:
		return _err("%d checkpoints are open; roll back or reuse a label" % MAX_CHECKPOINTS)
	# The newest APPLIED step: undone steps waiting for redo are above it.
	var after = _lost_serial
	if not _undo_stack.empty():
		after = int(max(after, int(_undo_stack.back().get("serial", 0))))
	_checkpoints[key] = { "label": label, "session": _current_session,
		"after": after, "unrecorded": [], "opened": _clock() }
	return _ok({ "label": label, "history_limit": MAX_UNDO_OPS,
		"note": "rollback_checkpoint(label) undoes this session's edits from here, " +
			"in one call, while history still reaches back this far" })

func _checkpoint_lost(cp : Dictionary) -> bool:
	return _lost_serial > int(cp["after"]) or cp.get("lost", false)

func _steps_since(cp : Dictionary) -> Array:
	var out := []
	for op in _undo_stack:
		if int(op.get("serial", 0)) > int(cp["after"]):
			out.append(op)
	return out

func _checkpoint_view(cp : Dictionary) -> Dictionary:
	var steps = _steps_since(cp)
	var foreign := 0
	for op in steps:
		if str(op.get("session", "")) != str(cp["session"]):
			foreign += 1
	return { "label": cp["label"], "mine": str(cp["session"]) == _current_session,
		"opened": cp["opened"], "steps_since": steps.size(),
		"other_sessions_steps": foreign,
		"reachable": not _checkpoint_lost(cp),
		"not_reversible": cp["unrecorded"] }

func _list_checkpoints(req : Dictionary) -> Dictionary:
	var out := []
	for key in _checkpoints:
		out.append(_checkpoint_view(_checkpoints[key]))
	return _ok({ "checkpoints": out })

func _rollback_checkpoint(req : Dictionary) -> Dictionary:
	var label = str(req.get("label", "")).strip_edges()
	var key = _checkpoint_key(_current_session, label)
	if not _checkpoints.has(key):
		var mine := []
		for other in _checkpoints.values():
			if str(other["session"]) == _current_session:
				mine.append(other["label"])
		return _err("no checkpoint '%s' in this session; open ones: %s" % [label, str(mine)])
	var cp = _checkpoints[key]
	if _checkpoint_lost(cp):
		return _err(("history no longer reaches checkpoint '%s': a step made after it " +
			"was dropped (history keeps %d steps, and %d MB of terrain and cave " +
			"snapshots). Nothing was changed. Undo step by step what remains, or " +
			"restore the last saved map.")
			% [label, MAX_UNDO_OPS, SNAPSHOT_BUDGET_BYTES / (1024 * 1024)])
	var steps = _steps_since(cp)
	var foreign := {}
	for op in steps:
		if str(op.get("session", "")) != str(cp["session"]):
			var who = str(op.get("session", ""))
			foreign[who] = int(foreign.get(who, 0)) + 1
	if not foreign.empty():
		var count := 0
		for who in foreign: count += int(foreign[who])
		return _err(("another session made %d of the %d edits since checkpoint '%s' " +
			"(another assistant, or a second chat). Rolling back would undo their " +
			"work, so nothing was changed.") % [count, steps.size(), label])
	var undone := []
	var skipped := []
	var stopped = ""
	var more := false

	while not _undo_stack.empty() and int(_undo_stack.back().get("serial", 0)) > int(cp["after"]):
		var top = _undo_stack.back()
		if _tree_pending_error(_op_nodes(top)) != "":
			more = true
			break
		var result = _do_undo()
		if not result.get("ok", false):
			stopped = str(result.get("error", ""))
			break
		if result["result"].has("skipped"):
			skipped.append(result["result"]["skipped"])
			continue
		if not result["result"].get("undone", false):
			break
		undone.append(result["result"]["kind"])
	# Steps the checkpoint's map had and an undo since took away come back.
	var redone := []
	while not more and stopped == "" and not _redo_stack.empty() \
			and int(_redo_stack.back().get("serial", 0)) <= int(cp["after"]):
		if _tree_pending_error(_op_nodes(_redo_stack.back())) != "":
			more = true
			break
		var again = _do_redo()
		if not again.get("ok", false):
			stopped = str(again.get("error", ""))
			break
		if again["result"].has("skipped"):
			skipped.append(again["result"]["skipped"])
			continue
		redone.append(again["result"]["kind"])
	var out = { "label": label, "rolled_back": undone.size(), "kinds": undone,
		"continue": more, "not_reversible": cp["unrecorded"], "skipped": skipped,
		"redone": redone,
		"undo_depth": _undo_stack.size(), "redo_depth": _redo_stack.size() }
	if stopped != "":
		out["stopped"] = ("stopped after %d of %d steps: %s. The rest are still on " +
			"the map; undo them step by step.") % [undone.size(), steps.size(), stopped]
	if not more and not cp["unrecorded"].empty():
		out["note"] = ("these changes since the checkpoint are not in history and " +
			"were not reversed: %s") % str(cp["unrecorded"])
	if not more:
		cp["unrecorded"] = []
	return _ok(out)

# The nodes an op attaches or detaches, for rollback's same-frame check.
func _op_nodes(op) -> Array:
	var kind = str(op.get("kind", ""))
	if kind in ["create", "delete"] and op.has("node"):
		return [op["node"]]
	if kind in ["group", "delete_many"]:
		var nodes := []
		for entry in op.get("entries", []):
			nodes.append(entry.get("node"))
		return nodes
	if kind == "wall_merge":
		var nodes := [op.get("survivor"), op.get("absorbed")]
		for entry in op.get("portals", []):
			nodes.append(entry.get("node"))
		return nodes
	return []

func _note_unrecorded(cmd : String) -> void:
	for cp in _checkpoints.values():
		if str(cp["session"]) == _current_session and not (cmd in cp["unrecorded"]):
			cp["unrecorded"].append(cmd)

# Warn in an edit's reply while an open checkpoint of this session is about to
# lose its oldest step: history drops the oldest step past MAX_UNDO_OPS.
func _checkpoint_warning(result) -> void:
	if typeof(result) != TYPE_DICTIONARY or typeof(result.get("result")) != TYPE_DICTIONARY:
		return
	for cp in _checkpoints.values():
		if str(cp["session"]) != _current_session:
			continue
		if _checkpoint_lost(cp):
			result["result"]["checkpoint_warning"] = ("checkpoint '%s' can no longer be " +
				"rolled back: history has dropped a step made after it") % cp["label"]
			return
		var first := -1
		for i in range(_undo_stack.size()):
			if int(_undo_stack[i].get("serial", 0)) > int(cp["after"]):
				first = i
				break
		if first < 0:
			continue
		var left = MAX_UNDO_OPS - _undo_stack.size() + first
		if left <= CHECKPOINT_WARN_STEPS:
			result["result"]["checkpoint_warning"] = ("checkpoint '%s' loses its oldest " +
				"step after %d more edit(s); save_map now, or a rollback will not reach " +
				"it") % [cp["label"], left]
			return

const SNAP_MOD_TOOL := "snappy_mod"
const SNAP_MOD_FIELDS := ["custom_snap_enabled", "active_geometry", "snap_interval",
	"snap_offset", "radial_mode_to_corner"]

func _snap_mod_instance():
	if Global.Editor == null or not Global.Editor.Tools.has(SNAP_MOD_TOOL):
		return null
	var wrapper = Global.Editor.Tools[SNAP_MOD_TOOL]
	if wrapper == null or not wrapper.has_method("get_ScriptInstance"):
		return null
	var instance = wrapper.get_ScriptInstance()
	if instance == null or typeof(instance) != TYPE_OBJECT:
		return null
	return instance

func _snap_value(value):
	if typeof(value) == TYPE_VECTOR2:
		return [value.x, value.y]
	return value

func _get_snap_settings(req : Dictionary) -> Dictionary:
	var out := { "vanilla_snapping": null, "mod_loaded": false }
	if Global.Editor != null and Global.Editor.has_method("get_IsSnapping"):
		out["vanilla_snapping"] = bool(Global.Editor.get_IsSnapping())
	var mod = _snap_mod_instance()
	if mod == null:
		return _ok(out)
	out["mod_loaded"] = true
	var settings := {}
	for field in SNAP_MOD_FIELDS:
		var value = mod.get(field)
		if value == null:
			# A different version of the mod: report what could not be read
			# rather than a grid built from half of it.
			out["unreadable"] = field
			return _ok(out)
		settings[field] = _snap_value(value)
	out["settings"] = settings
	var presets = mod.get("preset_options")
	var chosen = mod.get("preset_menu_setting")
	if typeof(presets) == TYPE_ARRAY and typeof(chosen) == TYPE_INT \
			and chosen >= 0 and chosen < presets.size() \
			and typeof(presets[chosen]) == TYPE_DICTIONARY:
		out["preset"] = str(presets[chosen].get("preset_name", ""))

	var points = req.get("points", [])
	if typeof(points) == TYPE_ARRAY and not points.empty():
		if points.size() > 200:
			return _err("'points' is capped at 200")
		if not mod.has_method("get_snapped_position"):
			out["mod_snapped"] = null
			return _ok(out)
		var snapped := []
		for point in _points(points):
			snapped.append(_snap_value(mod.get_snapped_position(point)))
		out["mod_snapped"] = snapped
	return _ok(out)

const PATCH_ID := "Moulk.BugFixes"
const PATCH_VERIFIED := ["1.7"]
const PATCH_ABOVE_LIGHTS_LAYER := 1100
const PATCH_MAP_TILES_MIN := 1
# The patch's resize allows 500 but warns above 200 ("can cause unexpected
# behavior"); the bridge stays inside the range it calls safe.
const PATCH_MAP_TILES_MAX := 200
# Commands that write Dungeondraft's two terrain splats.
const TERRAIN_PAINT_CMDS := ["paint_terrain", "fill_terrain", "fill_region", "repair_terrain"]

func _moulk_version(unique_id : String, root := ""):
	if Engine.has_meta("_moulk_upd_registry"):
		var registry = Engine.get_meta("_moulk_upd_registry")
		if typeof(registry) == TYPE_DICTIONARY and registry.has(unique_id) \
				and typeof(registry[unique_id]) == TYPE_DICTIONARY:
			return str(registry[unique_id].get("local", ""))
	if root != "":
		return _ddmod_version(root)
	return null

var _ddmod_version_cache := {}

func _ddmod_version(root : String) -> String:
	if not _ddmod_version_cache.has(root):
		var version = ""
		var f = File.new()
		if root != "" and f.open(root.plus_file("mod.ddmod"), File.READ) == OK:

			var parsed = _parse_peer_json(f.get_as_text())
			f.close()
			if typeof(parsed) == TYPE_DICTIONARY:
				version = str(parsed.get("version", ""))
		_ddmod_version_cache[root] = version
	return _ddmod_version_cache[root]

func _mod_info(version, verified : Array) -> Dictionary:
	if version == null:
		return { "loaded": false }
	var parts = str(version).split(".")
	var minor = "%s.%s" % [parts[0], parts[1]] if parts.size() >= 2 else ""
	return { "loaded": true, "version": str(version), "verified": minor in verified }

func _patch_info() -> Dictionary:
	var version = _moulk_version(PATCH_ID)

	if version == null and Engine.has_meta("terrain_slots_extended_singleton"):
		version = ""
	return _mod_info(version, PATCH_VERIFIED)

const THEME_SEARCH_ID := "Moulk.ThemeSearch"
const THEME_SEARCH_VERIFIED := ["1.0"]
const THEME_TERMS_MAX := 8
const THEME_MAX_CHARS := 64

# A mod's live instance, published as Engine meta `key`, or null.
func _mod_impl(key : String):
	if not Engine.has_meta(key):
		return null
	var impl = Engine.get_meta(key)
	if typeof(impl) != TYPE_OBJECT or not is_instance_valid(impl):
		return null
	return impl

func _mod_call_ok(obj, name : String, _count : int) -> bool:
	return typeof(obj) == TYPE_OBJECT and is_instance_valid(obj) and obj.has_method(name)

func _theme_search_info() -> Dictionary:
	var impl = _mod_impl("theme_search_impl")
	if impl == null:
		return { "loaded": false }
	var g = impl.get("_g")
	var root = str(g.get("Root", "")) if typeof(g) == TYPE_DICTIONARY else ""
	return _mod_info(_moulk_version(THEME_SEARCH_ID, root), THEME_SEARCH_VERIFIED)

# The words a theme stands for, as Theme Search resolves it, limited to words
# Dungeondraft's object index holds. Read-only: the server searches them.
func _theme_terms(req : Dictionary) -> Dictionary:
	var theme = str(req.get("theme", "")).strip_edges()
	if theme == "":
		return _err("theme is required")
	if theme.length() > THEME_MAX_CHARS:
		return _err("theme must be at most %d characters" % THEME_MAX_CHARS)
	var info = _theme_search_info()
	if not info.loaded:
		return _err("Theme Search is not loaded in this Dungeondraft; search " +
			"with `searches` instead")
	if not info.verified:
		return _err("Theme Search %s has not been checked with this bridge; only %s are used. Search with `searches` instead"
			% [info.version, str(THEME_SEARCH_VERIFIED)])
	var impl = _mod_impl("theme_search_impl")
	if not _mod_call_ok(impl, "_terms_for", 1) or impl.get("ThemeSearchData") == null:
		return _err("Theme Search has not finished loading its themes")
	var panel = Global.Editor.get("ObjectLibraryPanel")
	var index = panel.get("searchEngine") if panel != null and is_instance_valid(panel) else null
	if typeof(index) != TYPE_DICTIONARY or index.size() == 0:
		return _err("Dungeondraft's object index is not ready yet")
	var terms = impl._terms_for(theme)
	if typeof(terms) != TYPE_ARRAY:
		return _err("Theme Search returned no terms for %s" % theme)
	var related = impl.get("_related_themes")
	var used := []
	var in_index := 0
	for term in terms:
		var word = str(term).to_lower()
		if word == "" or used.has(word) or not index.has(word):
			continue
		var textures = index[word]
		if (typeof(textures) == TYPE_ARRAY or typeof(textures) == TYPE_DICTIONARY) and textures.empty():
			continue
		in_index += 1
		if used.size() < THEME_TERMS_MAX:
			used.append(word)
	return _ok({ "theme": theme,
		# _terms_for answers an unknown word with only that word.
		"found": not (terms.size() == 1 and str(terms[0]) == theme.to_lower()),
		"terms": used, "words_in_index": in_index,
		"related_themes": related if typeof(related) == TYPE_ARRAY else [] })

const BETTER_TERRAIN_ID := "Moulk.BetterTerrainTool"
const BETTER_TERRAIN_VERIFIED := ["1.1"]

const BETTER_TERRAIN_METHODS := { "_on_resize_ok_pressed": 1, "_check_map_resize": 0,
	"_flush_persist": 0 }

func _better_terrain_info(impl = null) -> Dictionary:
	if impl == null:
		impl = _mod_impl("BetterTerrainTool.instance")
	if impl == null:
		return { "loaded": false }
	return _mod_info(_moulk_version(BETTER_TERRAIN_ID, str(impl.get("_root"))), BETTER_TERRAIN_VERIFIED)

# The mod's instance when the bridge may drive it, else null.
func _better_terrain_ready():
	var impl = _mod_impl("BetterTerrainTool.instance")
	if impl == null or not _better_terrain_info(impl).verified:
		return null
	for method in BETTER_TERRAIN_METHODS:
		if not _mod_call_ok(impl, method, BETTER_TERRAIN_METHODS[method]):
			return null
	return impl

const SOFT_SHADOWS_ID := "Moulk.SoftShadows"
const SOFT_SHADOWS_VERIFIED := ["1.7"]

func _soft_shadows_info() -> Dictionary:
	var version = _moulk_version(SOFT_SHADOWS_ID)
	if version == null and Engine.has_meta("dropshadow_objects_singleton"):
		version = ""
	return _mod_info(version, SOFT_SHADOWS_VERIFIED)

func _soft_shadows_module(ref : String):
	var refs = Global.ModMapData.get("_dropshadow_refs")
	if typeof(refs) != TYPE_DICTIONARY or not refs.has(ref):
		return null
	var module = refs[ref]
	if typeof(module) != TYPE_OBJECT or not is_instance_valid(module):
		return null
	return module

func _soft_shadows_copy_node_data(src, dst) -> Array:
	var copied := []
	var info = _soft_shadows_info()
	if not info.loaded or not info.verified:
		return copied
	if dst == null or not is_instance_valid(dst) or not src.has_meta("node_id"):
		return copied
	_id(dst)
	if not dst.has_meta("node_id"):
		return copied
	var from = str(src.get_meta("node_id"))
	for row in [["objects", "DropShadow", "soft shadow"], ["overlay_objects", "OverlayShadow", "soft shadow overlay"]]:
		var store = Global.ModMapData.get(row[1])
		if typeof(store) != TYPE_DICTIONARY or not store.has(from) \
				or typeof(store[from]) != TYPE_DICTIONARY:
			continue
		var module = _soft_shadows_module(row[0])
		if module == null:
			continue
		var cfg = store[from].duplicate(true)
		if row[0] == "objects":
			if not _mod_call_ok(module, "save_shadow_data", 2) \
					or not _mod_call_ok(module, "_deferred_create_shadow", 2):
				continue
			if cfg.has("shadow_color") and typeof(cfg["shadow_color"]) == TYPE_STRING:
				cfg["shadow_color"] = Color(cfg["shadow_color"])
			module.save_shadow_data(dst, cfg)
			if cfg.get("enabled", false):
				module._deferred_create_shadow(dst, cfg)
		else:
			if not _mod_call_ok(module, "_apply_clone_config", 2):
				continue
			module._apply_clone_config(dst, cfg)
		copied.append(row[2])
	return copied

# set_soft_shadow: SelectTool's selectable type -> the Soft Shadows module that
# draws that kind's shadow. Every kind keeps its config in ModMapData's
# "DropShadow", and every module has the same create/remove/save trio.
const SOFT_SHADOW_REFS := { 4: "objects", 1: "walls", 5: "paths" }
const SOFT_SHADOW_MAX_IDS := 100
var _soft_shadow_op = null

func _soft_shadow_saved(node):
	var store = Global.ModMapData.get("DropShadow")
	if not node.has_meta("node_id") or typeof(store) != TYPE_DICTIONARY:
		return null
	var key = str(node.get_meta("node_id"))
	if not store.has(key) or typeof(store[key]) != TYPE_DICTIONARY:
		return null
	return store[key].duplicate(true)

# The config as the map file holds it: colour as an html string.
func _soft_shadow_saved_form(cfg : Dictionary) -> Dictionary:
	var out = cfg.duplicate(true)
	if out.has("shadow_color") and typeof(out["shadow_color"]) == TYPE_COLOR:
		out["shadow_color"] = out["shadow_color"].to_html(true)
	return out

# Put one element's shadow into a saved-form config, or remove it (null), the
# way the mod's own Apply does: remove, create when enabled, save.
func _soft_shadow_apply(node, module, entry) -> void:
	module.remove_shadow(node)
	if entry == null:
		var store = Global.ModMapData.get("DropShadow")
		if typeof(store) == TYPE_DICTIONARY and node.has_meta("node_id"):
			store.erase(str(node.get_meta("node_id")))
		return
	var live = entry.duplicate(true)
	if live.has("shadow_color") and typeof(live["shadow_color"]) == TYPE_STRING:
		live["shadow_color"] = Color(live["shadow_color"])
	if live.get("enabled", false):
		module.create_shadow(node, live)
	module.save_shadow_data(node, live)

func _set_soft_shadow(req : Dictionary) -> Dictionary:
	_soft_shadow_op = null
	var info = _soft_shadows_info()
	if not info.loaded:
		return _err("Soft Shadows is not loaded in this Dungeondraft")
	if not info.verified:
		return _err("Soft Shadows %s has not been checked with this bridge; only %s are driven" % [info.version, str(SOFT_SHADOWS_VERIFIED)])
	var bad_colour = _bad_color(req, ["color"])
	if bad_colour != null: return bad_colour
	var ids = req.get("ids", [])
	if typeof(ids) != TYPE_ARRAY or ids.empty() or ids.size() > SOFT_SHADOW_MAX_IDS:
		return _err("'ids' must list 1 to %d element ids" % SOFT_SHADOW_MAX_IDS)
	var settings = req.get("settings", {})
	if typeof(settings) != TYPE_DICTIONARY:
		return _err("'settings' must be an object of shadow keys")
	if req.has("opacity"):
		var o = req["opacity"]
		if not (typeof(o) in [TYPE_INT, TYPE_REAL]) or is_nan(float(o)) or float(o) < 0.0 or float(o) > 2.0:
			return _err("'opacity' must be a number from 0 to 2")
	if req.has("offset"):
		var off = req["offset"]
		if typeof(off) != TYPE_ARRAY or off.size() != 2 \
				or not (typeof(off[0]) in [TYPE_INT, TYPE_REAL]) or not (typeof(off[1]) in [TYPE_INT, TYPE_REAL]) \
				or is_nan(float(off[0])) or is_nan(float(off[1])) or is_inf(float(off[0])) or is_inf(float(off[1])):
			return _err("'offset' must be [x, y] in woxels")
	var stool = Global.Editor.Tools["SelectTool"]
	var plan := []
	# Validate every element before changing any, so a bad id changes nothing.
	for raw in ids:
		var node = Global.World.GetNodeByID(int(raw))
		if node == null:
			return _err("no element with id %s; nothing was changed" % str(raw))
		# Mid tree change the element has no parent yet; see _move_element.
		var pending = _tree_pending_error([node])
		if pending != "": return _err(pending)
		var t = stool.GetSelectableType(node)
		if not SOFT_SHADOW_REFS.has(t):
			return _err("element %s is a %s; soft shadows are set on objects, walls and paths. Nothing was changed" % [str(raw), KIND_NAMES.get(t, "unknown")])
		var ref = SOFT_SHADOW_REFS[t]
		var module = _soft_shadows_module(ref)
		if module == null or not _mod_call_ok(module, "create_shadow", 2) \
				or not _mod_call_ok(module, "remove_shadow", 1) \
				or not _mod_call_ok(module, "save_shadow_data", 2):
			return _err("Soft Shadows' %s module is not available; nothing was changed" % ref)
		_id(node)
		var before = _soft_shadow_saved(node)
		var base = before
		if base == null:
			var defaults = module.get("DEFAULT_SHADOW_CONFIG")
			if typeof(defaults) != TYPE_DICTIONARY:
				return _err("Soft Shadows has no default %s shadow to start from; nothing was changed" % ref)
			base = _soft_shadow_saved_form(defaults)
		var after = base.duplicate(true)
		for key in settings.keys():
			var k = str(key)
			if k in ["enabled", "shadow_color"]:
				return _err("set '%s' with its own parameter, not in settings" % k)
			if not base.has(k):
				return _err("'%s' is not a shadow setting for %s; get_element lists them. Nothing was changed" % [k, ref])
			var value = settings[key]
			var want = typeof(base[k])
			var number = typeof(value) in [TYPE_INT, TYPE_REAL]
			if want in [TYPE_INT, TYPE_REAL]:
				if not number or is_nan(float(value)) or is_inf(float(value)):
					return _err("'%s' must be a number; nothing was changed" % k)
				after[k] = float(value) if want == TYPE_REAL else int(value)
			elif typeof(value) != want:
				return _err("'%s' must be the same type as its current value (%s); nothing was changed" % [k, str(base[k])])
			else:
				after[k] = value
		if req.has("enabled"):
			after["enabled"] = bool(req["enabled"])
		if req.has("opacity"):
			after["opacity"] = float(req["opacity"])
		if req.has("offset"):
			var off = req["offset"]
			after["offset_x"] = float(off[0])
			after["offset_y"] = float(off[1])
		if _color_requested(req, "color"):
			var colour = _color(req["color"], Color(0, 0, 0, 1))
			colour.a = 1.0
			after["shadow_color"] = colour.to_html(true)
		plan.append({ "node": node, "module": module, "ref": ref, "before": before, "after": after })
	var entries := []
	for step in plan:
		_soft_shadow_apply(step["node"], step["module"], step["after"])
		entries.append({ "id": _id(step["node"]), "ref": step["ref"],
			"before": step["before"], "after": step["after"] })
	_soft_shadow_op = { "kind": "soft_shadow", "entries": entries }
	var first = entries[0]["after"]
	return _ok({ "updated": entries.size(), "ids": ids,
		"enabled": first.get("enabled", false), "opacity": first.get("opacity"),
		"offset": [first.get("offset_x"), first.get("offset_y")],
		"color": first.get("shadow_color") })

const ANIMATED_DOORS_VERIFIED := ["1.0"]
const ANIMATED_DOOR_MAX_IDS := 100
const ANIMATED_DOOR_TYPES := { "door": 1, "secret": 2, "window": -1 }
const ANIMATED_DOOR_ANIMATIONS := ["swing", "slide", "swivel", "ascend", "descend"]
var _animated_door_op = null

func _animated_doors_controller():
	if not Engine.has_meta("AnimatedDoors.controller"):
		return null
	var c = Engine.get_meta("AnimatedDoors.controller")
	if typeof(c) != TYPE_OBJECT or not is_instance_valid(c):
		return null
	if c.get("stopped") != false or c.get("doors") == null or c.get("adapter") == null:
		return null
	return c

func _animated_doors_info() -> Dictionary:
	var c = _animated_doors_controller()
	if c == null:
		return { "loaded": false }
	return _mod_info(_ddmod_version(str(c.get("mod_root"))), ANIMATED_DOORS_VERIFIED)

const ANIMATED_DOORS_CALLS := [["doors", "has_component", 1], ["doors", "get_component", 1],
	["adapter", "exporting", 0], ["adapter", "list_assets", 0], ["", "_edit_ids", 2],
	["", "apply_history", 3], ["", "_refresh", 0]]

func _animated_doors_ready():
	var info = _animated_doors_info()
	if not info.loaded:
		return "Animated Doors is not loaded in this Dungeondraft"
	if not info.verified:
		return "Animated Doors %s has not been checked with this bridge; only %s are driven" % [info.version, str(ANIMATED_DOORS_VERIFIED)]
	var c = _animated_doors_controller()
	for row in ANIMATED_DOORS_CALLS:
		var target = c if row[0] == "" else c.get(row[0])
		if not _mod_call_ok(target, row[1], row[2]):
			return ("Animated Doors %s no longer offers %s with %d argument(s); " +
				"nothing was changed") % [info.version, row[1], row[2]]
	return null

# A node's door settings when it is a declared door, else null.
func _animated_door_saved(node):
	if _animated_doors_ready() != null or node == null or not node.has_meta("node_id"):
		return null
	var doors = _animated_doors_controller().doors
	if not doors.has_component(node):
		return null
	var component = doors.get_component(node)
	if component.read_only or typeof(component.data) != TYPE_DICTIONARY \
			or not component.data.get("enabled", false):
		return null
	return component.data.duplicate(true)

# The mod's settings in the words set_animated_door takes.
func _animated_door_public(data : Dictionary) -> Dictionary:
	var door_type = "door"
	for type_name in ANIMATED_DOOR_TYPES:
		if ANIMATED_DOOR_TYPES[type_name] == data.get("door_type"):
			door_type = type_name
	return { "enabled": data.get("enabled", false),
		"hinge": "b" if data.get("hinge_endpoint") == "end" else "a",
		"swing": data.get("swing_direction"), "axis": data.get("axis"),
		"door_type": door_type, "animation": data.get("animation_type"),
		"state": data.get("door_state"), "double_door": data.get("double_door"),
		"extension": data.get("swing_degrees"),
		"hinge_offset_a": data.get("hinge_offset_a"), "hinge_offset_b": data.get("hinge_offset_b") }

func _animated_door_number(req : Dictionary, key : String, low : float, high : float):
	var v = req[key]
	if not (typeof(v) in [TYPE_INT, TYPE_REAL]) or is_nan(float(v)) or is_inf(float(v)) \
			or float(v) < low or float(v) > high:
		return _err("'%s' must be a number from %s to %s" % [key, str(low), str(high)])
	return null

func _set_animated_door(req : Dictionary) -> Dictionary:
	_animated_door_op = null
	var not_ready = _animated_doors_ready()
	if not_ready != null:
		return _err(not_ready)
	var c = _animated_doors_controller()
	if c.transaction.state != "IDLE" or c.adapter.exporting():
		return _err("Animated Doors is exporting; try again when it finishes")
	var ids = req.get("ids", [])
	if typeof(ids) != TYPE_ARRAY or ids.empty() or ids.size() > ANIMATED_DOOR_MAX_IDS:
		return _err("'ids' must list 1 to %d element ids" % ANIMATED_DOOR_MAX_IDS)
	# The tool's words -> the mod's own field names and values.
	var fields := {}
	if req.has("enabled"):
		if typeof(req["enabled"]) != TYPE_BOOL:
			return _err("'enabled' must be true or false")
		fields["enabled"] = req["enabled"]
	var choices = [["hinge", "hinge_endpoint", { "a": "begin", "b": "end" }],
		["swing", "swing_direction", { "left": "left", "right": "right" }],
		["axis", "axis", { "width": "width", "height": "height" }],
		["door_type", "door_type", ANIMATED_DOOR_TYPES],
		["state", "door_state", { "closed": "closed", "open": "open", "locked": "locked" }]]
	for row in choices:
		if req.has(row[0]):
			var key = str(req[row[0]])
			if not row[2].has(key):
				return _err("'%s' must be one of %s" % [row[0], str(row[2].keys())])
			fields[row[1]] = row[2][key]
	if req.has("animation"):
		if not str(req["animation"]) in ANIMATED_DOOR_ANIMATIONS:
			return _err("'animation' must be one of %s" % str(ANIMATED_DOOR_ANIMATIONS))
		fields["animation_type"] = str(req["animation"])
	if req.has("double_door"):
		if typeof(req["double_door"]) != TYPE_BOOL:
			return _err("'double_door' must be true or false")
		fields["double_door"] = req["double_door"]
	if req.has("extension"):
		var bad = _animated_door_number(req, "extension", 0, 180)
		if bad != null: return bad
		if float(req["extension"]) != int(req["extension"]):
			return _err("'extension' must be a whole number from 0 to 180")
		fields["swing_degrees"] = int(req["extension"])
	for key in ["hinge_offset_a", "hinge_offset_b"]:
		if req.has(key):
			var bad = _animated_door_number(req, key, 0, 1.0e6)
			if bad != null: return bad
			fields[key] = float(req[key])
	if fields.empty():
		return _err("nothing to change: pass enabled or a door setting")
	if fields.get("enabled", true) == false and fields.size() > 1:
		return _err("enabled=false removes the door; it takes no other settings")
	var eligible = c.adapter.list_assets()
	var stool = Global.Editor.Tools["SelectTool"]
	var plan := []
	# Validate every element before changing any, so a bad id changes nothing.
	for raw in ids:
		if not (typeof(raw) in [TYPE_INT, TYPE_REAL]):
			return _err("element ids must be integers; nothing was changed")
		var node = Global.World.GetNodeByID(int(raw))
		if node == null:
			return _err("no element with id %s; nothing was changed" % str(raw))
		# Mid tree change the element has no parent yet; see _move_element.
		var pending = _tree_pending_error([node])
		if pending != "": return _err(pending)
		if not node in eligible:
			var kind = KIND_NAMES.get(stool.GetSelectableType(node), "unknown")
			if kind in ["wall_portal", "portal"] and node.get("IsFreestanding") == false:
				return _err("element %s is a door mounted on a wall; Animated Doors animates only objects and free-standing portals. Place one with add_portal(mount='free') in the wall's gap. Nothing was changed" % str(raw))
			return _err("element %s is a %s; Animated Doors animates objects and free-standing portals on the current level. Nothing was changed" % [str(raw), kind])
		var component = c.doors.get_component(node)
		if component.read_only:
			return _err("element %s has door settings Animated Doors cannot read (%s); nothing was changed" % [str(raw), component.issue])
		if not component.data.get("enabled", false) and not fields.get("enabled", false):
			if fields.has("enabled"):
				continue
			return _err("element %s is not an animated door yet; pass enabled=true to declare it. Nothing was changed" % str(raw))
		plan.append({ "node": node, "id": str(int(node.get_meta("node_id"))),
			"component": component, "before": component.data.duplicate(true) })
	if plan.empty():
		return _ok({ "updated": 0, "ids": ids, "note": "none of these were animated doors" })
	var mod_ids := []
	for step in plan:
		mod_ids.append(step["id"])
	c._edit_ids(fields, mod_ids)
	var entries := []
	var doors := {}
	for step in plan:
		var after = step["component"].data.duplicate(true)
		doors[step["id"]] = _animated_door_public(after)
		if after.hash() != step["before"].hash():
			entries.append({ "id": step["id"], "before": step["before"], "after": after })
	if entries.empty():
		# _edit_ids returns without recording when a crop leaves no artwork.
		for step in plan:
			for key in fields:
				if step["before"].get(key) != fields[key]:
					return _err("Animated Doors refused the change (a hinge offset may crop away the whole image); nothing was changed")
	if not entries.empty():
		_animated_door_op = { "kind": "animated_door", "generation": c.generation, "entries": entries }
	return _ok({ "updated": entries.size(), "ids": ids, "doors": doors })

func _animated_door_replay(op : Dictionary, undo : bool) -> void:
	var c = _animated_doors_controller()
	if c == null or c.generation != op["generation"] or _animated_doors_ready() != null:
		return
	var changes := []
	for entry in op["entries"]:
		changes.append({ "kind": "portal", "id": entry["id"],
			"before": entry["before"], "after": entry["after"] })
	c.apply_history(changes, "before" if undo else "after", c.generation)

func _animated_doors_copy_node_data(src, dst) -> Array:
	var data = _animated_door_saved(src)
	if data == null or dst == null or not is_instance_valid(dst):
		return []
	_id(dst)
	if not dst.has_meta("node_id"):
		return []
	var c = _animated_doors_controller()
	var target = c.doors.get_component(dst)
	if target.read_only:
		return []
	target.data = data
	if c.get("standalone") != null and _mod_call_ok(c.standalone, "flush", 0):
		c.standalone.flush()
	c._refresh()
	return ["animated door"]

func _patch_loaded() -> bool:
	return _patch_info().loaded

func _patch_verified() -> bool:
	var info = _patch_info()
	return info.loaded and info.verified

# The object behind one of the patch's Engine metadata entries: either the
# object itself or a listener node whose `handler` is the patch script.
func _patch_handler(meta : String):
	if not _patch_verified() or not Engine.has_meta(meta):
		return null
	var node = Engine.get_meta(meta)
	if node == null or typeof(node) != TYPE_OBJECT or not is_instance_valid(node):
		return null
	var handler = node.get("handler")
	if handler == null:
		return node
	if typeof(handler) != TYPE_OBJECT or not is_instance_valid(handler):
		return null
	return handler

func _layer_allowed(layer : int) -> bool:
	if layer >= LAYER_MIN and layer <= LAYER_MAX and layer % LAYER_STEP == 0:
		return true
	return layer == PATCH_ABOVE_LIGHTS_LAYER and _patch_loaded()

func _bad_layer(req : Dictionary):
	if not req.has("layer"):
		return null
	var value = req["layer"]
	if not (typeof(value) in [TYPE_INT, TYPE_REAL]) or not _layer_allowed(int(value)):
		return _err("'layer' must be %s; got %s" % [_layer_rule(), str(value)])
	return null

func _layer_rule() -> String:
	var rule = "a multiple of %d from %d to %d" % [LAYER_STEP, LAYER_MIN, LAYER_MAX]
	if _patch_loaded():
		rule += ", or %d (the Unofficial Patch's Above Lights layer)" % PATCH_ABOVE_LIGHTS_LAYER
	return rule

func _patch_adopt_text() -> void:
	var fix = _patch_handler("_TextToolFixListener")
	if fix == null or fix.get("_prev_text_count") == null:
		return
	var level = Global.World.GetCurrentLevel()
	if level == null or level.Texts == null:
		return
	fix.set("_prev_text_count", level.Texts.get_child_count())

func _patch_wall_ids() -> Dictionary:
	var ids := {}
	var level = Global.World.GetCurrentLevel()
	if level == null or level.Walls == null:
		return ids
	ids["level"] = level.get_instance_id()
	for wall in level.Walls.get_children():
		ids[wall.get_instance_id()] = true
	return ids

# Runs the frame after a bridge edit, once deferred attaches have landed.
func _patch_after_edit(walls_before : Dictionary, groups_touched := 0) -> void:
	if Global.World == null or not is_instance_valid(Global.World):
		return
	_patch_adopt_text()
	if groups_touched == 1 or (groups_touched == 2 and _patch_map_has_groups()):
		_patch_save_groups()
	var level = Global.World.GetCurrentLevel()
	if level == null or level.Walls == null:
		return
	# After a level switch every wall would look new, the user's included.
	if walls_before.get("level") != level.get_instance_id():
		return
	for wall in level.Walls.get_children():
		if not walls_before.has(wall.get_instance_id()):
			_patch_adopt_wall(wall)

const PATCH_GROUP_MIN_ID := 10000

func _patch_group_handler():
	if not _patch_verified() or Global.World == null:
		return null
	var listener = Global.World.get_node_or_null("GroupAssetsListener")
	if listener == null or not is_instance_valid(listener):
		return null
	var handler = listener.get("handler")
	if handler == null or not is_instance_valid(handler) or not handler.has_method("_save_groups"):
		return null
	return handler

func _patch_touches_group(req : Dictionary) -> bool:
	var ids := []
	if req.has("id"):
		ids.append(req["id"])
	if typeof(req.get("ids")) == TYPE_ARRAY:
		ids.append_array(req["ids"])
	for raw in ids:
		if not (typeof(raw) in [TYPE_INT, TYPE_REAL]):
			continue
		var node = Global.World.GetNodeByID(int(raw))
		if node != null and node.has_meta("prefab_id") \
				and int(node.get_meta("prefab_id")) >= PATCH_GROUP_MIN_ID:
			return true
	return false

func _patch_map_has_groups() -> bool:
	var handler = _patch_group_handler()
	if handler == null or not handler.has_method("_get_all_groupable_nodes"):
		return false
	for node in handler._get_all_groupable_nodes():
		if node != null and is_instance_valid(node) and node.has_meta("prefab_id") \
				and int(node.get_meta("prefab_id")) >= PATCH_GROUP_MIN_ID:
			return true
	return false

func _patch_save_groups() -> void:
	var handler = _patch_group_handler()
	if handler != null:
		handler._save_groups()

func _patch_adopt_wall(wall) -> void:
	if wall == null or not is_instance_valid(wall) or not Engine.has_meta("wal_timer"):
		return
	if not _patch_verified():
		return
	var timer = Engine.get_meta("wal_timer")
	if timer == null or typeof(timer) != TYPE_OBJECT or not is_instance_valid(timer):
		return
	for connection in timer.get_signal_connection_list("timeout"):
		var target = connection.get("target")
		if target != null and is_instance_valid(target) \
				and typeof(target.get("_known_wall_ids")) == TYPE_DICTIONARY:
			target._known_wall_ids[wall.get_instance_id()] = true

func _patch_terrain_extended() -> bool:
	var tse = _patch_handler("terrain_slots_extended_singleton")
	if tse == null or not tse.has_method("is_extended_active"):
		return false
	return tse.is_extended_active() == true

const PATCH_NODE_EFFECTS := {
	"_ft_transforms": "skew", "_ft_distort": "distort", "_ft_crop": "crop",
	"_ft_edgecrop": "edge_crop", "_ft_blur": "blur", "_ft_pattern_orig": "pattern_transform",
	"object_keep_lit": "keep_lit",
}
# What the patch's own paste copies to a pasted node; the position-bound
# pattern stores are rebuilt by the patch instead.
const PATCH_COPIED_STORES := ["_ft_transforms", "_ft_distort", "_ft_pattern_orig",
	"_ft_pattern_reset", "_ft_crop", "_ft_crop_soft", "_ft_crop_feather",
	"_ft_crop_opacity", "_ft_edgecrop", "_ft_blur", "object_keep_lit"]

func _patch_node_key(node) -> String:
	if node == null or not is_instance_valid(node) or not node.has_meta("node_id"):
		return ""
	return "node-id-%s" % str(node.get_meta("node_id"))

func _patch_store(store : String):
	var data = Global.get("ModMapData")
	if typeof(data) != TYPE_DICTIONARY or not data.has(store) \
			or typeof(data[store]) != TYPE_DICTIONARY:
		return null
	return data[store]

func _patch_node_effects(node) -> Array:
	var effects := []
	if not _patch_loaded():
		return effects
	var key = _patch_node_key(node)
	if key == "":
		return effects
	for store in PATCH_NODE_EFFECTS:
		var entries = _patch_store(store)
		if entries != null and entries.has(key):
			effects.append(PATCH_NODE_EFFECTS[store])
	var styles = _patch_store("TextStyleExtra")
	if styles != null and styles.has(str(node.get_meta("node_id"))):
		effects.append("text_style")
	return effects

func _patch_is_sheared(node) -> bool:
	var key = _patch_node_key(node)
	if key == "" or not _patch_loaded():
		return false
	for store in ["_ft_transforms", "_ft_distort"]:
		var entries = _patch_store(store)
		if entries != null and entries.has(key):
			return true
	return false

# Rotate and scale the whole transform, keeping the skew, and write the result
# where the patch keeps it (its own fold does the same when the user rotates).
func _patch_rotate_scale(node, rotation_deg, scale) -> void:
	var t : Transform2D = node.transform
	var basis = Transform2D(t.x, t.y, Vector2.ZERO)
	if rotation_deg != null:
		basis = Transform2D(deg2rad(float(rotation_deg)) - t.get_rotation(), Vector2.ZERO) * basis
	if scale != null and basis.x.length() > 0.0:
		var k = float(scale) / basis.x.length()
		basis = Transform2D(basis.x * k, basis.y * k, Vector2.ZERO)
	node.transform = Transform2D(basis.x, basis.y, t.origin)
	_patch_write_shear(node)

func _patch_write_shear(node) -> void:
	var entries = _patch_store("_ft_transforms")
	var key = _patch_node_key(node)
	if entries == null or key == "" or not entries.has(key):
		return
	var t : Transform2D = node.transform
	entries[key] = { "xx": t.x.x, "xy": t.x.y, "yx": t.y.x, "yy": t.y.y,
		"ox": t.origin.x, "oy": t.origin.y }
	_patch_persist_effects()

func _patch_persist_effects() -> void:
	if not _patch_verified():
		return
	var data = Global.get("ModMapData")
	if typeof(data) != TYPE_DICTIONARY or not data.has("_free_transform"):
		return
	var ft = data["_free_transform"]
	if ft != null and typeof(ft) == TYPE_OBJECT and is_instance_valid(ft) \
			and ft.has_method("_save_ft_data"):
		ft._save_ft_data()

# The patch's own paste copies these entries to the pasted node; a bridge
# duplicate does the same, or the copy loses them when the map reopens.
func _patch_copy_node_data(src, dst) -> Array:
	var copied := []
	# A fresh node has no node_id until one is assigned.
	if dst != null and is_instance_valid(dst):
		_id(dst)
	var from = _patch_node_key(src)
	var to = _patch_node_key(dst)
	if from == "" or to == "" or not _patch_verified():
		return copied
	var delta = dst.position - src.position
	for store in PATCH_COPIED_STORES:
		var entries = _patch_store(store)
		if entries == null or not entries.has(from):
			continue
		var value = entries[from]
		if typeof(value) == TYPE_DICTIONARY or typeof(value) == TYPE_ARRAY:
			value = value.duplicate(true)
		if store == "_ft_transforms" and typeof(value) == TYPE_DICTIONARY:
			value["ox"] = float(value.get("ox", 0.0)) + delta.x
			value["oy"] = float(value.get("oy", 0.0)) + delta.y
		entries[to] = value
		if PATCH_NODE_EFFECTS.has(store):
			copied.append(PATCH_NODE_EFFECTS[store])
	if not copied.empty():
		_patch_persist_effects()
	return copied

func _patch_terrain_refusal():
	if not _patch_terrain_extended():
		return null
	return _err("this level has the Unofficial Patch's 24 terrain slots turned on, " +
		"and the bridge paints only Dungeondraft's own 8. Painting here would leave " +
		"the patch's extra slots showing through, so nothing was changed. Paint this " +
		"level in Dungeondraft, or turn the extra slots off for it")

func _layer_tool(name : String):
	if name == "":
		return null
	if not Global.Editor.Tools.has(name):
		return null
	var candidate = Global.Editor.Tools[name]
	if not candidate.has_method("get_ActiveLayer"):
		return null
	return candidate

func _get_tool_layer(req : Dictionary) -> Dictionary:
	var name = str(req.get("tool", ""))
	var target = _layer_tool(name)
	if target == null:
		return _err("no tool '%s' with a layer on this build; layers exist on: %s"
			% [name, str(_layers_supported())])
	var out := { "tool": name, "layer": int(target.get_ActiveLayer()),
		"min": LAYER_MIN, "max": LAYER_MAX, "step": LAYER_STEP }
	if _patch_loaded():
		out["extra_layers"] = [PATCH_ABOVE_LIGHTS_LAYER]
	return _ok(out)

func _set_tool_layer(req : Dictionary) -> Dictionary:
	var name = str(req.get("tool", ""))
	var target = _layer_tool(name)
	if target == null:
		return _err("no tool '%s' with a layer on this build; layers exist on: %s"
			% [name, str(_layers_supported())])
	if not req.has("layer"):
		return _err("'layer' is required (an integer); call get_tool_layer to read the current one")
	var want = int(req["layer"])
	if not _layer_allowed(want):
		return _err("'layer' must be %s; got %d" % [_layer_rule(), want])
	if not target.has_method("SetLayer"):
		return _err("tool '%s' exposes no SetLayer" % name)

	var was_active = _enable_tool(name, target)
	var before = int(target.get_ActiveLayer())
	target.SetLayer(_layer_index(want))

	var raw = target.get_ActiveLayer()
	if typeof(raw) != TYPE_INT and typeof(raw) != TYPE_REAL:
		target.SetLayer(_layer_index(before))
		_release_tool(target, was_active)
		return _err(("setting layer %d left ActiveLayer unset even with '%s' " +
			"enabled, so this build does not lay the menu out as %d..%d by %d. " +
			"Restored %d.") % [want, name, LAYER_MIN, LAYER_MAX, LAYER_STEP, before])
	var after = int(raw)
	_release_tool(target, was_active)
	var out = { "tool": name, "layer": after, "was": before, "requested": want }
	if after != want:
		out["applied"] = false
		out["note"] = "Dungeondraft did not accept layer %d; it kept %d" % [want, after]
	else:
		out["applied"] = true
	return _ok(out)

func _layer_index(layer : int) -> int:
	# The patch appends its Above Lights layer after 900, as the menu's 16th.
	if layer == PATCH_ABOVE_LIGHTS_LAYER:
		return int((LAYER_MAX - LAYER_MIN) / LAYER_STEP) + 1
	return int((layer - LAYER_MIN) / LAYER_STEP)

func _layers_supported() -> Array:
	var names := []
	for name in Global.Editor.Tools.keys():
		if _layer_tool(str(name)) != null:
			names.append(str(name))
	names.sort()
	return names

func _select_tool(req : Dictionary) -> Dictionary:
	var name = str(req.get("tool", ""))
	if name == "":
		return _err("'tool' is required; call list_tool_controls to see the names")
	if not Global.Editor.Tools.has(name):
		return _err("no tool named '%s'" % name)
	if not Global.Editor.has_method("OnSelectTool"):
		return _err("this build exposes no Editor.OnSelectTool")
	var before = Global.Editor.ActiveToolName

	Global.Editor.OnSelectTool(name)
	var after = Global.Editor.ActiveToolName
	return _ok({ "tool": str(after), "was": str(before),
		"applied": str(after) == name })

func _list_tool_controls(req : Dictionary) -> Dictionary:
	var tname = str(req.get("tool", ""))
	if not Global.Editor.Tools.has(tname):
		return _err("unknown tool: " + tname)
	var tool = Global.Editor.Tools[tname]
	var controls = tool.get("Controls")
	if controls == null:
		return _ok({ "tool": tname, "controls": [], "note": "tool exposes no Controls dictionary" })
	var out := []
	for key in controls.keys():
		var c = controls[key]
		var cls = "?"
		if c != null and c.has_method("get_class"):
			cls = str(c.get_class())
		var entry = str(key) + " : " + cls
		# Option-like controls are useless without knowing their valid values —
		# guessing an item name ("Square" for GridStyle) simply fails.
		if c != null and c.has_method("get_item_count") and c.has_method("get_item_text"):
			var items := []
			var n = c.get_item_count()
			for i in range(min(n, 40)):
				items.append(str(c.get_item_text(i)))
			entry += " = [" + PoolStringArray(items).join(", ") + "]"
			if n > 40:
				entry += " (+" + str(n - 40) + " more)"
		out.append(entry)
	out.sort()
	return _ok({ "tool": tname, "controls": out })

const DD_SCRIPT_HEADER := "var Global = {}\nvar Script=null\n\n"
var _bridge_sha := ""

func _bridge_sha256() -> String:
	if _bridge_sha != "":
		return _bridge_sha
	var script = get_script()
	if script == null or not script.has_method("get_source_code"):
		return ""
	var src = str(script.get_source_code())
	if not src.begins_with(DD_SCRIPT_HEADER):
		return ""
	# Carriage returns are dropped on both sides, so a CRLF checkout agrees.
	_bridge_sha = src.substr(DD_SCRIPT_HEADER.length()).replace("\r", "").sha256_text()
	return _bridge_sha

const BRIDGE_MANIFEST := "mcp_bridge.ddmod"
var _bridge_version := ""

func _read_bridge_version() -> String:
	var path = str(Global.get("Root", "")) + BRIDGE_MANIFEST
	var f = File.new()
	if not f.file_exists(path) or f.open(path, File.READ) != OK:
		return ""
	var parsed = JSON.parse(f.get_as_text())
	f.close()
	if parsed.error != OK or typeof(parsed.result) != TYPE_DICTIONARY:
		return ""
	return str(parsed.result.get("version", ""))

func _ok(result) -> Dictionary:
	return { "ok": true, "result": result }

func _err(msg) -> Dictionary:
	return { "ok": false, "error": msg }

const SNAP_DEFAULT_LABELS := ["Place exactly where asked", "Snap to my grid"]
const SNAP_DEFAULT_VALUES := ["none", "auto"]
const PANEL_OFFICIAL := "Battlemap MCP official releases:\ngithub.com/thekannen/battlemap-mcp"

func _register_tool():
	# CreateButton loads its icon argument: "" logged "Error opening file ''"
	# once per button (Windows, 2026-09-24), so buttons reuse the panel icon,
	# as the Custom Snap Mod gives every button a real one.
	var icon = _panel_icon()
	var panel = Global.Editor.Toolset.CreateModTool(self, "Settings", "mcp_bridge", "Battlemap MCP Bridge", icon)
	if panel == null:
		return
	_panel = panel
	_panel_labels = {}
	_panel_controls = {}
	var settings = _read_settings()

	_panel_label(panel, "listening", "Listening on %s:%d" % [HOST, _port])
	_panel_label(panel, "bridge", "Bridge protocol %d, build %s" % [PROTOCOL_VERSION, _bridge_sha256().left(12)])
	_panel_label(panel, "last", "No requests yet")
	_panel_label(panel, "history", "")
	panel.CreateSeparator()

	var pause = panel.CreateCheckButton("Pause AI edits", "mcp_pause", _paused)
	if pause != null:
		pause.connect("toggled", self, "_on_panel_pause")
		_panel_controls["pause"] = pause
	var undo = panel.CreateButton("Undo the assistant's last step", icon)
	if undo != null:
		undo.connect("pressed", self, "_on_panel_undo")
	panel.CreateSeparator()

	var updates = panel.CreateCheckButton("Check for updates", "mcp_update_check",
		bool(settings.get("update_check", true)))
	if updates != null:
		updates.connect("toggled", self, "_on_panel_update_check")
	_update_notice = _update_notice_text(settings)
	if _update_notice != "":
		_panel_label(panel, "update", _update_notice)
	var chosen = SNAP_DEFAULT_VALUES.find(str(settings.get("snap_default", "none")))
	var snap = panel.CreateLabeledDropdownMenu("mcp_snap_default", "Placements",
		SNAP_DEFAULT_LABELS, SNAP_DEFAULT_LABELS[max(chosen, 0)])
	if snap != null:
		snap.connect("item_selected", self, "_on_panel_snap_default")
	var keep = int(settings.get("capture_retention", 20))
	_panel_label(panel, "captures", _captures_text(keep))
	var slider = panel.CreateSlider("mcp_capture_retention", float(keep), 0.0, 100.0, 1.0, false)
	if slider != null:
		slider.connect("value_changed", self, "_on_panel_captures")
	panel.CreateSeparator()

	var verbose = panel.CreateCheckButton("Verbose log", "mcp_verbose", _verbose)
	if verbose != null:
		verbose.connect("toggled", self, "_on_panel_verbose")
		_panel_controls["verbose"] = verbose
	var folder = panel.CreateButton("Open output folder", icon)
	if folder != null:
		folder.connect("pressed", self, "_on_panel_open_output")
	_panel_label(panel, "output", "")

	panel.CreateNote("Pause, updates, placements and captures belong to you: " +
		"your assistant can read them but cannot change them. This mod never " +
		"downloads anything: your assistant updates, after you agree. Verbose " +
		"log is for troubleshooting, either of you can switch it, and it lasts " +
		"until Dungeondraft closes.")
	panel.CreateSeparator()
	# Two lines, so a Label (which does not wrap) cannot widen the panel.
	panel.CreateLabel(PANEL_OFFICIAL)
	_refresh_panel()

func _panel_icon() -> String:
	var shipped = str(Global.get("Root", "")) + PANEL_ICON
	if File.new().file_exists(shipped):
		return shipped
	var path = "user://mcp_bridge.png"
	if not File.new().file_exists(path):
		var img = Image.new()
		img.create(32, 32, false, Image.FORMAT_RGBA8)
		img.fill(Color(0.96, 0.96, 0.96))
		img.save_png(path)
	return path

# CreateLabel returns nothing, so find the Label it just added by its text,
# within this panel only, to update it later.
func _panel_label(panel, key : String, text : String) -> void:
	var marker = "__mcp_%s__" % key
	panel.CreateLabel(marker)
	var found = _find_label(panel, marker, 0)
	if found != null:
		found.text = text
		_panel_labels[key] = found

func _find_label(node, text : String, depth : int):
	if depth > 6 or node == null:
		return null
	for child in node.get_children():
		if child is Label and child.text == text:
			return child
		var deeper = _find_label(child, text, depth + 1)
		if deeper != null:
			return deeper
	return null

func _set_panel_text(key : String, text : String) -> void:
	var label = _panel_labels.get(key)
	if label != null and is_instance_valid(label):
		label.text = text

func _note_request(cmd : String) -> void:
	if cmd == "" or cmd == "ping":
		return
	_last_request = "%s at %s" % [cmd, _clock()]
	_refresh_panel()

func _clock() -> String:
	var t = OS.get_time()
	return "%02d:%02d:%02d" % [t["hour"], t["minute"], t["second"]]

func _refresh_panel() -> void:
	if _panel == null:
		return
	_set_panel_text("last", "Last request: " + (_last_request if _last_request != "" else "none yet"))
	_set_panel_text("history", "Assistant history: %d of %d steps" % [_undo_stack.size(), MAX_UNDO_OPS])
	var verbose = _panel_controls.get("verbose")
	if verbose != null and is_instance_valid(verbose) and verbose.pressed != _verbose:
		verbose.set_pressed_no_signal(_verbose)

func _captures_text(keep : int) -> String:
	return "Keep the last %d screenshots and exports" % keep

# The panel's update line: shown only with Check for updates on, and only for
# a release newer than this bridge. Two short lines, since a Label does not wrap.
var _update_notice := ""

func _update_notice_text(settings : Dictionary) -> String:
	var base = _state_directory()
	if base == "" or not bool(settings.get("update_check", true)):
		return ""
	var f = File.new()
	var path = base.plus_file(UPDATE_NOTICE_FILE)
	if f.open(path, File.READ) != OK:
		return ""
	var text = f.get_buffer(min(f.get_len(), 4096)).get_string_from_utf8()
	f.close()
	var notice = _parse_peer_json(text)
	if typeof(notice) != TYPE_DICTIONARY:
		return ""
	var latest = str(notice.get("latest", ""))
	if not _version_newer(latest, _bridge_version):
		return ""
	return "Version %s is available.\nAsk your AI assistant to update." % latest

func _version_newer(candidate : String, current : String) -> bool:
	var a = _version_parts(candidate)
	var b = _version_parts(current)
	if a.empty() or b.empty():
		return false
	for i in range(3):
		if a[i] != b[i]:
			return a[i] > b[i]
	return false

func _version_parts(text : String) -> Array:
	var parts = text.split(".")
	if parts.size() != 3:
		return []
	var out = []
	for part in parts:
		if not part.is_valid_integer() or part.begins_with("-") or part.length() > 4:
			return []
		out.append(int(part))
	return out

func _settings_path() -> String:
	var base = _state_directory()
	return base.plus_file(SETTINGS_FILE) if base != "" else ""

func _read_settings() -> Dictionary:
	return _read_json_file(_settings_path())

# Only the _on_panel_* handlers call this; check_engine_guards enforces it.
func _panel_write_setting(key : String, value) -> void:
	var settings = _read_settings()
	settings[key] = value
	var path = _settings_path()
	if not _write_json_file(path, settings):
		print("[mcp-bridge] could not write %s" % path)

func _on_panel_pause(pressed : bool) -> void:
	_paused = pressed
	print("[mcp-bridge] AI edits %s from the panel" % ("paused" if pressed else "resumed"))

func _on_panel_undo() -> void:
	if _saving() or _export_running():
		_set_panel_text("last", "Cannot undo while Dungeondraft is saving or exporting")
		return
	var result = _do_undo()
	if result.get("ok", false) and result["result"].get("undone", false):
		# The map changed since its last save, as any bridge edit does; the
		# panel is the user's, so it is counted as no session's.
		_unsaved_edits += 1
		_unsaved_sessions["panel"] = true
		_set_panel_text("last", "Undid the assistant's %s at %s" % [result["result"]["kind"], _clock()])
	elif result.get("ok", false):
		_set_panel_text("last", "Nothing of the assistant's to undo")
	else:
		_set_panel_text("last", "Could not undo: " + str(result.get("error", "")))
	_set_panel_text("history", "Assistant history: %d of %d steps" % [_undo_stack.size(), MAX_UNDO_OPS])

func _on_panel_update_check(pressed : bool) -> void:
	_panel_write_setting("update_check", pressed)

func _on_panel_snap_default(index : int) -> void:
	if index >= 0 and index < SNAP_DEFAULT_VALUES.size():
		_panel_write_setting("snap_default", SNAP_DEFAULT_VALUES[index])

func _on_panel_captures(value : float) -> void:
	_set_panel_text("captures", _captures_text(int(value)))
	_panel_write_setting("capture_retention", int(value))

func _on_panel_verbose(pressed : bool) -> void:
	_verbose = pressed

func _on_panel_open_output() -> void:
	var folder = _state_directory().plus_file(OUTPUT_SUBDIR)
	if folder == "":
		return
	Directory.new().make_dir_recursive(folder)

	if OS.get_name() == "OSX":
		OS.execute("/usr/bin/open", [folder], false)
	elif OS.get_name() == "Windows":
		OS.shell_open(folder)
	else:
		_open_folder_unix(folder)

func _open_folder_unix(folder : String) -> void:
	var found = []
	OS.execute("/bin/sh", ["-c", "command -v xdg-open || command -v wslpath || true"], true, found)
	var opener = str(found[0]).strip_edges() if found.size() > 0 else ""
	if opener.ends_with("/xdg-open"):
		OS.execute(opener, [folder], false)
	elif opener.ends_with("/wslpath"):
		OS.execute("/bin/sh", ["-c", "explorer.exe \"$(wslpath -w \"$1\")\"", "sh", folder], false)
	elif _panel_labels.has("output"):
		_panel_labels["output"].text = "No file manager found. Captures are in: " + folder

# A create/group record can age out while a later merge still owns its detached
# wall. Keep that node alive until the merge itself leaves history.
func _held_by_wall_merge(node, excluding) -> bool:
	for op in _undo_stack + _redo_stack:
		if op != excluding and op.get("kind") == "wall_merge" and op.get("absorbed") == node:
			return true
	return false

func _wall_merge_history_error(op, undoing : bool) -> String:
	if op.get("kind") != "wall_merge": return ""
	var level = Global.World.GetCurrentLevel()
	if level == null or int(level.ID) != int(op.level):
		return "switch to the original level before undoing/redoing this wall merge"
	if not is_instance_valid(op.survivor) or not is_instance_valid(op.absorbed):
		return "wall merge history references a wall that no longer exists"
	if Global.World.GetNodeByID(int(op.id)) != op.survivor:
		return "wall merge survivor no longer resolves; history was not changed"
	for entry in op.portals:
		if not is_instance_valid(entry.node) or Global.World.GetNodeByID(int(entry.id)) != entry.node:
			return "wall merge portal no longer resolves; history was not changed"
	if not undoing and Global.World.GetNodeByID(int(op.absorbed_id)) != op.absorbed:
		return "wall merge source no longer resolves; history was not changed"
	return ""

func _merge_walls(req : Dictionary) -> Dictionary:
	var ids = req.get("ids")
	if typeof(ids) != TYPE_ARRAY or ids.size() != 2:
		return _err("ids must contain exactly two distinct wall IDs")
	for value in ids:
		if (typeof(value) != TYPE_INT and typeof(value) != TYPE_REAL) or is_nan(float(value)) or is_inf(float(value)) or float(value) != float(int(value)) or float(value) < 0:
			return _err("wall IDs must be nonnegative integers")
	if int(ids[0]) == int(ids[1]): return _err("ids must contain two distinct walls")
	var level = Global.World.GetCurrentLevel()
	if level == null: return _err("no map open")
	var walls := []
	for value in ids:
		var wall = Global.World.GetNodeByID(int(value))
		if wall == null or wall.get_parent() != level.Walls or not wall.has_method("InsertPortal"):
			return _err("each ID must identify a wall on the current level")
		var pending = _tree_pending_error([wall])
		if pending != "": return _err(pending)
		if not (int(wall.Type) in [0, 1]) or wall.Loop:
			return _err("merge supports open automatic/manual walls, not loops or cave walls")
		if wall.position != Vector2() or wall.rotation != 0 or wall.scale != Vector2(1, 1):
			return _err("merge requires wall geometry baked into its points")
		if wall.Points.size() < 2 or wall.Points.size() > MAX_WALL_POINTS:
			return _err("each wall must have 2..%d points" % MAX_WALL_POINTS)
		walls.append(wall)
	var first = walls[0]
	var second = walls[1]
	for property in ["Type", "Joint", "Color", "HasShadow", "NormalizeUV", "z_index", "modulate", "self_modulate"]:
		if first.get(property) != second.get(property):
			return _err("wall styles differ: " + property)
	for property in ["Texture", "EndTexture"]:
		var atex = first.get(property)
		var btex = second.get(property)
		if atex != btex and (atex == null or btex == null or atex.resource_path == "" or atex.resource_path != btex.resource_path):
			return _err("wall styles differ: " + property)
	var a = Array(first.Points)
	var b = Array(second.Points)
	var matches := 0
	var ai := -1
	var bi := -1
	for i in [0, a.size() - 1]:
		for j in [0, b.size() - 1]:
			if a[i].distance_to(b[j]) <= 0.01:
				matches += 1
				ai = i
				bi = j
	if matches != 1: return _err("walls must share exactly one endpoint; T-junctions and loops are unsupported")
	# Preserve the first wall's direction, including when the second is prepended.
	var joined := []
	if ai == a.size() - 1:
		if bi != 0: b.invert()
		joined = a.duplicate()
		for i in range(1, b.size()): joined.append(b[i])
	else:
		if bi == 0: b.invert()
		joined = b.duplicate()
		joined.pop_back()
		joined += a
	if not _simple_wall_run(joined):
		return _err("merged run would overlap, cross itself, or contain degenerate segments")
	var entries := []
	for wall in walls:
		for portal in wall.Portals:
			# A door another request is re-attaching has no parent yet.
			var door_pending = _tree_pending_error([portal])
			if door_pending != "": return _err(door_pending)
			var anchor = _merge_portal_anchor(joined, portal.position)
			if anchor < 0: return _err("a mounted portal does not lie on the merged run")

			entries.append({ "node": portal, "id": _id(portal), "wall": wall,
				"wall_id": int(portal.WallID), "index": int(portal.WallPointIndex),
				"distance": float(portal.WallDistance), "new_index": anchor,
				"new_distance": anchor + portal.position.distance_to(joined[anchor]) / joined[anchor].distance_to(joined[anchor + 1]) })
	for i in range(entries.size()):
		for j in range(i + 1, entries.size()):
			if abs(entries[i].new_distance - entries[j].new_distance) < 0.00001:
				return _err("two portals occupy the same merged anchor; move one before merging")
	var op = { "kind": "wall_merge", "level": int(level.ID), "id": int(ids[0]),
		"survivor": first, "absorbed": second, "absorbed_id": int(ids[1]),
		"parent": second.get_parent(), "before": PoolVector2Array(first.Points),
		"after": PoolVector2Array(joined), "portals": entries }
	_apply_wall_merge(op, false)
	_push_undo(op)
	var portal_ids := []
	for entry in entries: portal_ids.append(entry.id)
	return _ok({ "id": int(ids[0]), "removed_ids": [int(ids[1])],
		"portal_ids": portal_ids, "point_count": joined.size() })

func _merge_portal_anchor(points, position) -> int:
	for i in range(points.size() - 1):
		if _closest_point_on_segment(position, points[i], points[i + 1]).distance_to(position) <= 0.01:
			return i
	return -1

func _simple_wall_run(points) -> bool:
	for point in points:
		if is_nan(point.x) or is_inf(point.x) or is_nan(point.y) or is_inf(point.y): return false
	for i in range(points.size() - 1):
		var a = points[i]
		var b = points[i + 1]
		if a.distance_to(b) <= 0.01: return false
		for j in range(i + 1, points.size() - 1):
			var c = points[j]
			var d = points[j + 1]
			if j == i + 1:
				# Adjacent straight segments are fine; doubling back is not.
				if abs((b-a).normalized().cross((d-c).normalized())) < 0.00001 and (b-a).dot(d-c) < 0: return false
				continue
			if Geometry.segment_intersects_segment_2d(a, b, c, d) != null: return false
			if _closest_point_on_segment(c, a, b).distance_to(c) <= 0.01 or _closest_point_on_segment(d, a, b).distance_to(d) <= 0.01 or _closest_point_on_segment(a, c, d).distance_to(a) <= 0.01: return false
	return true

func _apply_wall_merge(op, undoing : bool):
	var survivor = op.survivor

	for entry in op.portals:
		entry.node.get_parent().remove_child(entry.node)
	if undoing: _attach_node(op.absorbed, op.parent, int(op.absorbed_id), false)
	survivor.Points = op.before if undoing else op.after
	for entry in op.portals:
		var portal = entry.node
		var destination = entry.wall if undoing else survivor
		portal.WallID = int(entry.wall_id) if undoing else int(op.id)
		portal.WallPointIndex = int(entry.index) if undoing else int(entry.new_index)
		portal.WallDistance = entry.distance if undoing else entry.new_distance
		# InsertPortal adds membership and defers parenting; do not add twice.
		destination.InsertPortal(portal, true)
		Global.World.SetNodeID(portal, int(entry.id))
		# Parentless until next frame: a same-frame delete must be refused.
		_note_tree_pending(portal)
	# Native portal insertion rebuilds its destination. Only refresh walls
	# without portals explicitly; a duplicate rebuild corrupts pending children.
	if survivor.Portals.empty(): survivor.RemakeLines()
	if undoing and op.absorbed.Portals.empty(): op.absorbed.call_deferred("RemakeLines")
	if not undoing: _detach_node(op.absorbed, int(op.absorbed_id))

func _reshape_wall(req : Dictionary) -> Dictionary:
	var node = _resolve(req)
	if node == null: return _err("no element with id " + str(req.get("id")))
	var pending = _tree_pending_error([node])
	if pending != "": return _err(pending)
	if not _is_wall(node):
		return _err("element " + str(req.get("id")) + " is a " + _kind_name(node) + ", not a wall")
	if not (int(node.Type) in [0, 1]):
		return _err("reshape supports automatic and manual walls, not cave walls")
	if node.position != Vector2() or node.rotation != 0 or node.scale != Vector2(1, 1):
		return _err("the wall's geometry is not baked into its points; move_element it first")
	var raw = req.get("points")
	if typeof(raw) != TYPE_ARRAY or raw.size() > MAX_WALL_POINTS:
		return _err("'points' must be a list of up to %d [x, y] pairs" % MAX_WALL_POINTS)
	var pts = _points(raw)
	if pts.size() != raw.size(): return _err("every point must be an [x, y] pair")
	var loop = bool(node.Loop)
	if pts.size() < (3 if loop else 2):
		return _err("a looped wall needs at least 3 points" if loop else "'points' needs at least 2 points")
	if not _simple_wall_run(pts):
		return _err("the new run would overlap, cross itself, or repeat a point")
	var n = pts.size()
	if loop:
		var a = pts[n - 1]
		var b = pts[0]
		if a.distance_to(b) <= 0.01: return _err("a looped wall's last point must not repeat its first")
		for j in range(1, n - 2):
			if Geometry.segment_intersects_segment_2d(a, b, pts[j], pts[j + 1]) != null:
				return _err("the closing segment would cross the wall")
	var old = PoolVector2Array(node.Points)
	var portals = node.Portals
	if not portals.empty() and n != old.size():
		return _err(("this wall has %d point(s) and mounted doors or windows; keep the same " +
			"point count so each one stays on its segment. No changes were made.") % old.size())
	var pending_door = _tree_pending_error(portals)
	if pending_door != "": return _err(pending_door)
	var segments = n if loop else n - 1
	var moves := []
	for portal in portals:
		var index = int(portal.WallPointIndex)
		if index < 0 or index >= segments:
			return _err("portal " + str(_id(portal)) + " names a segment this wall does not have")
		var fraction = clamp(float(portal.WallDistance) - index, 0.0, 1.0)
		var a0 = old[index]
		var b0 = old[(index + 1) % n]
		var a1 = pts[index]
		var b1 = pts[(index + 1) % n]
		var length = a1.distance_to(b1)
		var radius = float(portal.get("Radius")) if portal.get("Radius") != null else 0.0
		# A door must stay inside its segment, which also means it fits.
		var along = fraction * length
		if along < radius - 0.01 or length - along < radius - 0.01:
			return _err(("portal %d is %d woxels wide and would hang past the end of its " +
				"%d-woxel segment. No changes were made.") % [_id(portal), int(2.0 * radius), int(length)])
		var turn = (b1 - a1).angle() - (b0 - a0).angle()
		moves.append({ "node": portal, "segment": index, "along": along, "radius": radius,
			"position": a1.linear_interpolate(b1, fraction),
			"direction": Vector2(portal.Direction).rotated(turn).normalized(),
			"rotation": portal.rotation + turn })
	for i in range(moves.size()):
		var m = moves[i]
		for j in range(i + 1, moves.size()):
			var o = moves[j]
			if o.segment == m.segment and abs(o.along - m.along) < m.radius + o.radius - 0.01:
				return _err(("portals %d and %d would overlap. No changes were made.") % [_id(m.node), _id(o.node)])
	_set_wall_geometry(node, pts, moves)
	var described := []
	for m in moves:
		described.append({ "id": _id(m.node), "position": _vec(m.position) })
	return _ok({ "id": _id(node), "point_count": n, "loop": loop, "portals": described })

func _set_wall_geometry(wall, pts : PoolVector2Array, moves : Array) -> void:
	wall.Points = pts
	for m in moves:
		m.node.position = m.position
		m.node.Direction = m.direction
		m.node.rotation = m.rotation
	wall.RemakeLines()
