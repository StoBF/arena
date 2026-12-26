shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

uniform vec4 base_color : source_color = vec4(0.16, 0.22, 0.28, 1.0);
uniform vec4 seam_color : source_color = vec4(0.12, 0.24, 0.29, 1.0);
varying vec3 world_position;

void vertex() {
	world_position = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

void fragment() {
	float band_distance = abs(fract(world_position.y / 1.1 + 0.5) - 0.5) * 1.1;
	float footprint = max(fwidth(world_position.y), 0.002);
	float seam = 1.0 - smoothstep(0.012 - footprint, 0.025 + footprint, band_distance);
	ALBEDO = mix(base_color.rgb, seam_color.rgb, seam * 0.35);
	EMISSION = seam_color.rgb * seam * 0.025;
	METALLIC = 0.22;
	ROUGHNESS = 0.82;
}
