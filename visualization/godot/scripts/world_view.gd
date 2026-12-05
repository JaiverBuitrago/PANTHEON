extends Control

signal entity_selected(info: Dictionary)

var snapshot: Dictionary = {}

var _map_scale: float = 1.0
var _map_offset: Vector2 = Vector2.ZERO


func _ready() -> void:
	custom_minimum_size = Vector2(640, 480)
	mouse_filter = Control.MOUSE_FILTER_STOP


func set_snapshot(value: Dictionary) -> void:
	snapshot = value
	queue_redraw()


func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), Color(0.06, 0.07, 0.09))
	if snapshot.is_empty():
		draw_string(
			ThemeDB.fallback_font,
			Vector2(24, 36),
			"Waiting for a simulation snapshot...",
			HORIZONTAL_ALIGNMENT_LEFT,
			-1.0,
			16,
			Color(0.8, 0.82, 0.86)
		)
		return

	var scenario: Dictionary = snapshot.get("scenario", {})
	var map_width := maxf(1.0, float(scenario.get("map_width", 32)))
	var map_height := maxf(1.0, float(scenario.get("map_height", 18)))
	var margin := 24.0
	var available := size - Vector2(margin * 2.0, margin * 2.0)
	_map_scale = minf(available.x / map_width, available.y / map_height)
	_map_offset = Vector2(
		margin + (available.x - map_width * _map_scale) / 2.0,
		margin + (available.y - map_height * _map_scale) / 2.0
	)

	_draw_regions()
	_draw_populations()
	_draw_individuals()
	_draw_settlements()


func _draw_regions() -> void:
	for region in snapshot.get("regions", []):
		if not (region is Dictionary):
			continue
		var attributes: Dictionary = region.get("attributes", {})
		var rect := _screen_rect(attributes)
		var terrain := str(attributes.get("terrain", "grassland"))
		draw_rect(rect, _terrain_color(terrain))
		draw_rect(rect, Color(0.0, 0.0, 0.0, 0.35), false, 2.0)

		var capacity := maxf(1.0, float(attributes.get("plant_capacity", 1.0)))
		var density := clampf(float(attributes.get("vegetation", 0.0)) / capacity, 0.0, 1.0)
		var plants := int(density * 22.0)
		var region_key := str(attributes.get("region_id", "region"))
		for index in range(plants):
			var point := _pseudo_point(rect, region_key + ":plant:" + str(index))
			draw_circle(point, 2.5, Color(0.18, 0.55, 0.2, 0.8))

		if terrain == "water":
			draw_rect(rect, Color(0.1, 0.35, 0.8, 0.28))
		draw_string(
			ThemeDB.fallback_font,
			rect.position + Vector2(8, 20),
			str(region.get("name", "")),
			HORIZONTAL_ALIGNMENT_LEFT,
			-1.0,
			14,
			Color(1, 1, 1, 0.9)
		)


func _draw_populations() -> void:
	var regions := _region_lookup()
	for population in snapshot.get("populations", []):
		if not (population is Dictionary):
			continue
		var attributes: Dictionary = population.get("attributes", {})
		if str(attributes.get("species_kind", "")) == "plant":
			continue
		var region: Dictionary = regions.get(str(attributes.get("region_id", "")), {})
		if region.is_empty():
			continue
		var rect := _screen_rect(region.get("attributes", {}))
		var count := int(attributes.get("count", 0))
		var shown := mini(count, 50)
		var color := _species_color(str(attributes.get("species_id", "")))
		var population_key := str(population.get("entity_id", "population"))
		for index in range(shown):
			var point := _pseudo_point(rect, population_key + ":" + str(index))
			draw_circle(point, 3.0, color)
		if count > shown:
			draw_string(
				ThemeDB.fallback_font,
				rect.position + Vector2(8, rect.size.y - 10),
				"+%d" % (count - shown),
				HORIZONTAL_ALIGNMENT_LEFT,
				-1.0,
				12,
				Color(1, 1, 1, 0.8)
			)


func _draw_individuals() -> void:
	for individual in snapshot.get("individuals", []):
		if not (individual is Dictionary):
			continue
		var attributes: Dictionary = individual.get("attributes", {})
		var point := _map_offset + Vector2(
			float(attributes.get("x", 0.0)), float(attributes.get("y", 0.0))
		) * _map_scale
		var color := _species_color(str(attributes.get("species_id", "")))
		draw_circle(point, 6.0, color)
		draw_circle(point, 6.0, Color(1, 1, 1, 0.9), false, 1.5)
		var energy := clampf(float(attributes.get("energy", 0.0)) / 100.0, 0.0, 1.0)
		draw_arc(
			point,
			8.5,
			-PI / 2.0,
			-PI / 2.0 + TAU * energy,
			24,
			Color(0.95, 0.9, 0.5, 0.8),
			2.0
		)


func _draw_settlements() -> void:
	for settlement in snapshot.get("settlements", []):
		if not (settlement is Dictionary):
			continue
		var attributes: Dictionary = settlement.get("attributes", {})
		var point := _map_offset + Vector2(
			float(attributes.get("x", 0.0)), float(attributes.get("y", 0.0))
		) * _map_scale
		draw_rect(Rect2(point - Vector2(9, 7), Vector2(18, 14)), Color(0.72, 0.62, 0.42))
		draw_colored_polygon(
			PackedVector2Array(
				[
					point + Vector2(-11, -7),
					point + Vector2(0, -16),
					point + Vector2(11, -7),
				]
			),
			Color(0.55, 0.3, 0.2)
		)
		draw_string(
			ThemeDB.fallback_font,
			point + Vector2(12, 4),
			str(settlement.get("name", "")),
			HORIZONTAL_ALIGNMENT_LEFT,
			-1.0,
			13,
			Color(1, 0.95, 0.8)
		)


func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mouse_event := event as InputEventMouseButton
		if mouse_event.button_index == MOUSE_BUTTON_LEFT and mouse_event.pressed:
			var hit := _hit_test(mouse_event.position)
			if not hit.is_empty():
				entity_selected.emit(hit)
				queue_redraw()


func _hit_test(mouse: Vector2) -> Dictionary:
	for individual in snapshot.get("individuals", []):
		if not (individual is Dictionary):
			continue
		var attributes: Dictionary = individual.get("attributes", {})
		var point := _map_offset + Vector2(
			float(attributes.get("x", 0.0)), float(attributes.get("y", 0.0))
		) * _map_scale
		if point.distance_to(mouse) <= 10.0:
			return {
				"type": "individual",
				"name": str(individual.get("name", "")),
				"entity_id": str(individual.get("entity_id", "")),
				"attributes": attributes,
			}

	var regions := _region_lookup()
	for population in snapshot.get("populations", []):
		if not (population is Dictionary):
			continue
		var attributes: Dictionary = population.get("attributes", {})
		if str(attributes.get("species_kind", "")) == "plant":
			continue
		var region: Dictionary = regions.get(str(attributes.get("region_id", "")), {})
		if region.is_empty():
			continue
		var rect := _screen_rect(region.get("attributes", {}))
		var count := int(attributes.get("count", 0))
		var population_key := str(population.get("entity_id", "population"))
		for index in range(mini(count, 50)):
			var point := _pseudo_point(rect, population_key + ":" + str(index))
			if point.distance_to(mouse) <= 6.0:
				return {
					"type": "population",
					"name": str(population.get("name", "")),
					"entity_id": str(population.get("entity_id", "")),
					"attributes": attributes,
				}

	for region in snapshot.get("regions", []):
		if not (region is Dictionary):
			continue
		var attributes: Dictionary = region.get("attributes", {})
		if _screen_rect(attributes).has_point(mouse):
			return {
				"type": "region",
				"name": str(region.get("name", "")),
				"entity_id": str(region.get("entity_id", "")),
				"attributes": attributes,
			}
	return {}


func _region_lookup() -> Dictionary:
	var result := {}
	for region in snapshot.get("regions", []):
		if region is Dictionary:
			var attributes: Dictionary = region.get("attributes", {})
			result[str(attributes.get("region_id", ""))] = region
	return result


func _screen_rect(attributes: Dictionary) -> Rect2:
	var x := float(attributes.get("x", 0.0))
	var y := float(attributes.get("y", 0.0))
	var width := float(attributes.get("width", 1.0))
	var height := float(attributes.get("height", 1.0))
	return Rect2(_map_offset + Vector2(x, y) * _map_scale, Vector2(width, height) * _map_scale)


func _pseudo_point(rect: Rect2, key: String) -> Vector2:
	var x := rect.position.x + 6.0 + _hash01(key, 1) * maxf(1.0, rect.size.x - 12.0)
	var y := rect.position.y + 6.0 + _hash01(key, 2) * maxf(1.0, rect.size.y - 12.0)
	return Vector2(x, y)


func _hash01(text: String, salt: int) -> float:
	var value := 2166136261
	for index in range(text.length()):
		value = (value ^ text.unicode_at(index)) * 16777619
		value = value & 0x7fffffff
	value = (value ^ salt) * 16777619
	value = value & 0x7fffffff
	return float(value % 10000) / 10000.0


func _species_color(species_id: String) -> Color:
	var scenario: Dictionary = snapshot.get("scenario", {})
	for species in scenario.get("species", []):
		if species is Dictionary and str(species.get("species_id", "")) == species_id:
			return Color.from_string(str(species.get("color", "#ffffff")), Color.WHITE)
	return Color.WHITE


func _terrain_color(terrain: String) -> Color:
	match terrain:
		"forest":
			return Color.from_string("#245a38", Color(0.14, 0.35, 0.22))
		"grassland":
			return Color.from_string("#4f8f4a", Color(0.31, 0.56, 0.29))
		"open":
			return Color.from_string("#8a7a4f", Color(0.54, 0.48, 0.31))
		"water":
			return Color.from_string("#245f9e", Color(0.14, 0.37, 0.62))
		_:
			return Color(0.33, 0.33, 0.33)
