extends AcceptDialog
const Words := preload("res://scripts/ui/experience/ExperienceText.gd")
const Style := preload("res://scripts/ui/experience/ExperienceStyle.gd")
const Stats := preload("res://scripts/ui/components/StatPresentation.gd")
const ATTRIBUTES := Stats.PRIMARY
var _heroes: Array = []
var _left: OptionButton
var _right: OptionButton
var _values: RichTextLabel

func configure(heroes: Array) -> void:
	_heroes = heroes.duplicate(true)
	title = Words.text("compare")
	min_size = Vector2i(620, 430)
	var box := VBoxContainer.new()
	add_child(box)
	var row := HBoxContainer.new()
	box.add_child(row)
	_left = OptionButton.new()
	_right = OptionButton.new()
	for select: OptionButton in [_left, _right]:
		select.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		select.clip_text = true
		row.add_child(select)
		for hero: Dictionary in _heroes:
			select.add_item(str(hero.get("name", "—")))
		select.item_selected.connect(func(_index: int) -> void: _render())
	_right.select(1 if _heroes.size() > 1 else 0)
	_values = RichTextLabel.new()
	_values.bbcode_enabled = true
	_values.custom_minimum_size = Vector2(580, 330)
	box.add_child(_values)
	_render()

func _render() -> void:
	if _heroes.is_empty():
		_values.text = Words.text("no_data")
		return
	var a: Dictionary = _heroes[_left.selected]
	var b: Dictionary = _heroes[_right.selected]
	var lines: Array[String] = ["[b]%s[/b]" % Words.text("attributes")]
	_values.tooltip_text = ""
	for key: String in ATTRIBUTES:
		var first: Variant = Stats.value(a, key)
		var second: Variant = Stats.value(b, key)
		var delta := "—"
		if first != null and second != null:
			delta = "%+d" % (int(second) - int(first))
		lines.append("%s:   %s   →   %s    (%s)" % [Stats.code(key), Stats.format_number(first), Stats.format_number(second), delta])
		_values.tooltip_text += Stats.tooltip(a, key) + "\n\n"
	lines.append("\n%s\n%s" % [Words.text("unarmed"), Words.text("primary_stats_note")])
	_values.text = "\n".join(lines)
