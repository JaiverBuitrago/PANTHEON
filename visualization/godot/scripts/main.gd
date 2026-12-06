extends Control

const WorldViewScript := preload("res://scripts/world_view.gd")
const SESSION_PATH := "user://pantheon_session.cfg"

var world_view: Control
var stats_label: RichTextLabel
var selection_label: RichTextLabel
var status_label: Label
var speed_label: Label
var start_button: Button
var speed_slider: HSlider

var python_executable := "python"
var database_path := ""
var world_id := ""
var species_colors: Dictionary = {}
var running := false
var busy := false
var accumulator := 0.0
var speed := 2.0


func _ready() -> void:
	_build_ui()
	python_executable = _find_python()
	database_path = _database_path()
	var saved_world := _load_session()
	if saved_world.is_empty():
		_init_world()
	else:
		world_id = saved_world
		var response := _run_bridge(["snapshot", "--world-id", world_id])
		if str(response.get("status", "")) == "ok":
			_apply_snapshot(response.get("snapshot", {}))
		else:
			_init_world()


func _process(delta: float) -> void:
	if not running or busy:
		return
	accumulator += delta * speed
	if accumulator >= 1.0:
		accumulator = 0.0
		_step_once()


func _build_ui() -> void:
	var background := ColorRect.new()
	background.color = Color(0.06, 0.07, 0.09)
	background.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(background)

	var columns := HBoxContainer.new()
	columns.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	columns.add_theme_constant_override("separation", 12)
	add_child(columns)

	world_view = WorldViewScript.new()
	world_view.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	world_view.size_flags_vertical = Control.SIZE_EXPAND_FILL
	world_view.connect("entity_selected", _on_entity_selected)
	columns.add_child(world_view)

	var panel := VBoxContainer.new()
	panel.custom_minimum_size = Vector2(360, 0)
	panel.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panel.add_theme_constant_override("separation", 8)
	columns.add_child(panel)

	var title := Label.new()
	title.text = "PANTHEON — Green Valley"
	title.add_theme_font_size_override("font_size", 20)
	panel.add_child(title)

	var buttons := HBoxContainer.new()
	panel.add_child(buttons)

	start_button = Button.new()
	start_button.text = "Start"
	start_button.pressed.connect(_toggle_running)
	buttons.add_child(start_button)

	var step_button := Button.new()
	step_button.text = "Step"
	step_button.pressed.connect(_step_once)
	buttons.add_child(step_button)

	var run_button := Button.new()
	run_button.text = "Run 10"
	run_button.pressed.connect(_run_ten)
	buttons.add_child(run_button)

	var reset_button := Button.new()
	reset_button.text = "Reset"
	reset_button.pressed.connect(_reset_world)
	buttons.add_child(reset_button)

	var speed_row := HBoxContainer.new()
	panel.add_child(speed_row)

	var speed_caption := Label.new()
	speed_caption.text = "Speed"
	speed_row.add_child(speed_caption)

	speed_slider = HSlider.new()
	speed_slider.min_value = 0.5
	speed_slider.max_value = 20.0
	speed_slider.step = 0.5
	speed_slider.value = speed
	speed_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	speed_slider.value_changed.connect(_on_speed_changed)
	speed_row.add_child(speed_slider)

	speed_label = Label.new()
	speed_label.text = "%.1fx" % speed
	speed_row.add_child(speed_label)

	var stats_title := Label.new()
	stats_title.text = "Ecosystem"
	stats_title.add_theme_font_size_override("font_size", 16)
	panel.add_child(stats_title)

	stats_label = RichTextLabel.new()
	stats_label.bbcode_enabled = true
	stats_label.fit_content = true
	stats_label.custom_minimum_size = Vector2(0, 250)
	panel.add_child(stats_label)

	var selection_title := Label.new()
	selection_title.text = "Selection"
	selection_title.add_theme_font_size_override("font_size", 16)
	panel.add_child(selection_title)

	selection_label = RichTextLabel.new()
	selection_label.bbcode_enabled = true
	selection_label.fit_content = true
	selection_label.custom_minimum_size = Vector2(0, 120)
	selection_label.text = "Click a region, population, or individual."
	panel.add_child(selection_label)

	status_label = Label.new()
	status_label.text = "Starting..."
	status_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status_label.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panel.add_child(status_label)


func _find_python() -> String:
	var configured := OS.get_environment("PANTHEON_PYTHON")
	if configured != "":
		return configured
	var project_root := ProjectSettings.globalize_path("res://")
	var candidates := [
		project_root.path_join("../../.venv/Scripts/python.exe"),
		project_root.path_join("../../.venv/bin/python"),
		"python",
		"python3",
	]
	for candidate in candidates:
		if candidate == "python" or candidate == "python3" or FileAccess.file_exists(candidate):
			return candidate
	return "python"


func _database_path() -> String:
	var configured := OS.get_environment("PANTHEON_DB")
	if configured != "":
		return configured
	var directory := OS.get_user_data_dir()
	DirAccess.make_dir_recursive_absolute(directory)
	return directory.path_join("pantheon.db")


func _load_session() -> String:
	var config := ConfigFile.new()
	if config.load(SESSION_PATH) != OK:
		return ""
	return str(config.get_value("simulation", "world_id", ""))


func _save_session() -> void:
	var config := ConfigFile.new()
	config.set_value("simulation", "world_id", world_id)
	config.save(SESSION_PATH)


func _run_bridge(arguments: Array) -> Dictionary:
	var command_arguments := PackedStringArray(
		["-m", "pantheon.simulation.cli", "--db", database_path]
	)
	for argument in arguments:
		command_arguments.append(str(argument))
	var output: Array = []
	var exit_code := OS.execute(python_executable, command_arguments, output, true)
	var text := ""
	for line in output:
		text += str(line) + "\n"
	var start := text.find("{")
	var end := text.rfind("}")
	if start >= 0 and end >= start:
		text = text.substr(start, end - start + 1)
	var parsed = JSON.parse_string(text)
	if typeof(parsed) != TYPE_DICTIONARY:
		return {"status": "error", "error": "Invalid bridge output: " + text}
	var result: Dictionary = parsed
	if exit_code != 0 and str(result.get("status", "")) != "error":
		return {"status": "error", "error": "Bridge exited with code %d" % exit_code}
	return result


func _handle_response(response: Dictionary) -> void:
	if str(response.get("status", "")) != "ok":
		_set_status("Error: " + str(response.get("error", "unknown bridge error")))
		return
	var snapshot: Dictionary = response.get("snapshot", {})
	if snapshot.is_empty():
		_set_status("Bridge returned no snapshot")
		return
	_apply_snapshot(snapshot)


func _apply_snapshot(snapshot: Dictionary) -> void:
	if snapshot.is_empty():
		return
	species_colors.clear()
	var scenario: Dictionary = snapshot.get("scenario", {})
	for species in scenario.get("species", []):
		if species is Dictionary:
			species_colors[str(species.get("species_id", ""))] = str(
				species.get("color", "#ffffff")
			)
	world_view.call("set_snapshot", snapshot)
	stats_label.text = _format_stats(snapshot)
	var state: Dictionary = snapshot.get("state", {})
	var world: Dictionary = snapshot.get("world", {})
	status_label.text = "World %s | cycle %s | %s" % [
		str(world.get("world_id", "")).substr(0, 8),
		state.get("cycle", 0),
		"running" if running else "paused",
	]


func _format_stats(snapshot: Dictionary) -> String:
	var stats: Dictionary = snapshot.get("statistics", {})
	var lines: Array[String] = []
	lines.append(
		"[b]Cycle[/b] %s    [b]Version[/b] %s"
		% [stats.get("cycle", 0), stats.get("version", 0)]
	)
	lines.append(
		"[b]Species[/b] %s    [b]Regions[/b] %s"
		% [stats.get("species_count", 0), stats.get("region_count", 0)]
	)
	lines.append("[b]Total fauna[/b] %s" % stats.get("total_fauna", stats.get("total_population", 0)))
	lines.append(
		"Aggregated fauna: %s    Individuals: %s"
		% [stats.get("aggregated_population", 0), stats.get("individual_population", 0)]
	)
	lines.append(
		"[b]Vegetation[/b] %.1f    [b]Water[/b] %.1f"
		% [
			float(stats.get("total_vegetation", 0.0)),
			float(stats.get("total_water", 0.0)),
		]
	)
	lines.append(
		"[b]Births[/b] %s    [b]Deaths[/b] %s    [b]Predation[/b] %s"
		% [
			stats.get("births", 0),
			stats.get("deaths", 0),
			stats.get("predation_deaths", 0),
		]
	)
	lines.append(
		"[b]Extinctions[/b] %s    [b]Events[/b] %s"
		% [stats.get("extinctions", 0), stats.get("events", 0)]
	)
	lines.append("")
	for item in stats.get("populations", []):
		if item is Dictionary:
			var color := _species_color(str(item.get("species_id", "")))
			lines.append(
				"[color=#%s]■[/color] %s: %s (agg %s, ind %s)"
				% [
					color.to_html(false),
					item.get("name", ""),
					item.get("population", 0),
					item.get("aggregated", 0),
					item.get("individuals", 0),
				]
			)
	return "\n".join(PackedStringArray(lines))


func _species_color(species_id: String) -> Color:
	return Color.from_string(str(species_colors.get(species_id, "#ffffff")), Color.WHITE)


func _on_entity_selected(info: Dictionary) -> void:
	var attributes: Dictionary = info.get("attributes", {})
	var lines: Array[String] = []
	lines.append(
		"[b]%s[/b]  (%s)" % [str(info.get("name", "")), str(info.get("type", ""))]
	)
	for key in attributes.keys():
		lines.append("%s: %s" % [str(key), str(attributes[key])])
	selection_label.text = "\n".join(PackedStringArray(lines))


func _toggle_running() -> void:
	running = not running
	start_button.text = "Pause" if running else "Start"
	accumulator = 0.0
	_set_status("Running" if running else "Paused")


func _step_once() -> void:
	if world_id.is_empty() or busy:
		return
	busy = true
	_set_status("Advancing one cycle...")
	var response := _run_bridge(["step", "--world-id", world_id])
	busy = false
	_handle_response(response)


func _run_ten() -> void:
	_run_many(10)


func _run_many(count: int) -> void:
	if world_id.is_empty() or busy:
		return
	busy = true
	_set_status("Advancing %d cycles..." % count)
	var response := _run_bridge(
		["run", "--world-id", world_id, "--cycles", str(count)]
	)
	busy = false
	_handle_response(response)


func _init_world() -> void:
	busy = true
	_set_status("Creating the initial ecosystem...")
	var response := _run_bridge(["init", "--name", "Green Valley"])
	busy = false
	if str(response.get("status", "")) == "ok":
		world_id = str(response.get("world_id", ""))
		_save_session()
	_handle_response(response)


func _reset_world() -> void:
	running = false
	start_button.text = "Start"
	busy = true
	_set_status("Resetting the scenario...")
	var response := _run_bridge(["reset", "--name", "Green Valley", "--random-id"])
	busy = false
	if str(response.get("status", "")) == "ok":
		world_id = str(response.get("world_id", ""))
		_save_session()
	_handle_response(response)


func _on_speed_changed(value: float) -> void:
	speed = value
	speed_label.text = "%.1fx" % speed


func _set_status(text: String) -> void:
	status_label.text = text
