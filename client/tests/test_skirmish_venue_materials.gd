extends SceneTree
## Material-only checks. Never invokes the JSON writer or changes arena files.
const Exporter := preload("res://scripts/arena_authoring/ArenaJsonExporter.gd")
const Contract := preload("res://scripts/arena_authoring/ArenaGameplayContract.gd")
const EXPECTED_CHECKSUM := "sha256:3d0179bcc0ca92f538f13b4e0f028c05093d159700de3bc2c25bbf0c7a54dfc9"
var failures: Array[String] = []
var checks := 0

func check(value: bool, label: String) -> void:
	checks += 1
	if not value:
		failures.append(label)
		push_error("[VenueMaterials] " + label)

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	print("[VenueMaterials] ambient_color_enum=", Environment.AMBIENT_SOURCE_COLOR, " bg_color_enum=", Environment.BG_COLOR)
	var arena := load("res://scenes/combat/arenas/Arena_Skirmish_V2.tscn").instantiate() as Node3D
	root.add_child(arena)
	var definition: Dictionary = Contract.new().finalize_definition(Exporter.new()._build_definition(arena.get_node("AuthoringRoot")))
	print("[VenueMaterials] gameplay_checksum=", definition.checksum)
	check(definition.checksum == EXPECTED_CHECKSUM, "in-memory semantic export preserves the original gameplay checksum")
	check(arena.find_children("*", "MeshInstance3D", true, false).size() == 15, "all original meshes remain; no visual geometry added")
	check(arena.find_children("*", "Light3D", true, false).size() == 1, "venue keeps its single original light")
	var floor_material: ShaderMaterial = arena.get_node("Visuals/Floor").material_override
	check(floor_material.shader != null and floor_material.shader.resource_path.ends_with("SkirmishFloor.gdshader"), "floor has a real slate world-grid shader")
	var shared_mesh: Mesh = arena.get_node("Visuals/Props/CentralRuinPillar").mesh
	var structure: ShaderMaterial = shared_mesh.surface_get_material(0)
	check(structure.shader != null, "shared structures no longer use an empty ShaderMaterial")
	for shader: Shader in [floor_material.shader, structure.shader, load("res://shaders/arena/SkirmishZone.gdshader")]:
		check(shader.get_mode() == Shader.MODE_SPATIAL and not shader.get_shader_uniform_list().is_empty(), "spatial shader parses and exposes its material uniforms")
	for pair: Array in [["ShallowWestPool", "shallow_west_pool"], ["SmallFireEastBreach", "small_fire_east_breach"]]:
		var visual: MeshInstance3D = arena.get_node("Visuals/Props/" + pair[0])
		var marker: Node3D = arena.get_node("GameplayMarkers/TerrainZones/" + pair[1])
		var material: ShaderMaterial = visual.material_override
		check(material.shader != null, "zone visual uses a bounded material")
		check(material.get_shader_parameter("zone_center") == Vector2(marker.global_position.x, marker.global_position.z), "zone visual stays at the original marker center")
		check(is_equal_approx(float(material.get_shader_parameter("zone_radius")), float(marker.get("radius_cm")) / 100.0), "zone visual radius matches the existing authoritative marker")
	var environment: Environment = arena.get_node("Lights/VenueEnvironment").environment
	check(environment.ambient_light_source == Environment.AMBIENT_SOURCE_COLOR and environment.ambient_light_energy > 0.0, "soft ambient fill keeps unlit faces readable")
	arena.queue_free()
	await process_frame
	print("[VenueMaterials] checks=%d failures=%d" % [checks, failures.size()])
	quit(0 if failures.is_empty() else 1)
