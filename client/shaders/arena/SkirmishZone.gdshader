shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

// The historical visual planes share the full floor mesh. Restrict their
// appearance to the existing authoritative marker circles, without moving or
// resizing any mesh, node, collision or gameplay marker.
uniform vec2 zone_center = vec2(0.0);
uniform float zone_radius = 1.0;
uniform vec4 zone_color : source_color = vec4(0.13, 0.38, 0.78, 0.5);
varying vec3 world_position;

void vertex() {
	world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	float radius = length(world_position.xz - zone_center);
	if (radius > zone_radius) {
		discard;
	}
	float edge = smoothstep(zone_radius - 0.16, zone_radius - 0.035, radius);
	float coverage = 1.0 - smoothstep(zone_radius - 0.035, zone_radius, radius);
	ALBEDO = zone_color.rgb;
	ALPHA = zone_color.a * coverage;
	EMISSION = zone_color.rgb * (0.035 + edge * 0.2);
	ROUGHNESS = 0.72;
}
