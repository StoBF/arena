shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

uniform vec4 base_color : source_color = vec4(0.10, 0.145, 0.19, 1.0);
uniform vec4 grid_color : source_color = vec4(0.16, 0.40, 0.46, 1.0);
uniform float minor_spacing = 2.0;
uniform float major_spacing = 8.0;
varying vec3 world_position;

void vertex() {
	world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

float grid_line(vec2 position, float spacing, float width, float footprint) {
	vec2 distance_to_line = abs(fract(position / spacing + 0.5) - 0.5) * spacing;
	float nearest = min(distance_to_line.x, distance_to_line.y);
	return 1.0 - smoothstep(width - footprint, width + footprint, nearest);
}

void fragment() {
	vec2 position = world_position.xz;
	vec2 derivatives = fwidth(position);
	float footprint = max(max(derivatives.x, derivatives.y), 0.002);
	float minor_fade = 1.0 - smoothstep(0.035, 0.13, footprint);
	float minor = grid_line(position, minor_spacing, 0.018, footprint) * minor_fade;
	float major = grid_line(position, major_spacing, 0.034, footprint);
	float panels = mod(floor(position.x / minor_spacing) + floor(position.y / minor_spacing), 2.0);
	vec3 slate = base_color.rgb * (1.0 + panels * 0.035);
	ALBEDO = mix(slate, grid_color.rgb, minor * 0.12 + major * 0.27);
	EMISSION = grid_color.rgb * major * 0.055;
	METALLIC = 0.12;
	ROUGHNESS = 0.9;
}
