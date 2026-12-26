extends RefCounted
## Only presentation copy. The server remains authoritative over the kit.
const Language := preload("res://scripts/arena/ArenaText.gd")
const REVISION := "mvp-vault-warden-r2"
const COPY := {
	"title": ["Vault Warden combat kit", "Бойовий набір Вартового Сховища", "Zestaw bojowy Strażnika Skarbca"],
	"attacks": ["Attacks", "Атаки", "Ataki"],
	"traits": ["Traits", "Риси", "Cechy"],
	"phases": ["Phases", "Фази", "Fazy"],
	"stone_fist": ["Stone Fist", "Кам’яний кулак", "Kamienna pięść"],
	"stone_fist_tip": ["A single close-range punch.", "Один удар по цілі зблизька.", "Jeden cios w cel z bliska."],
	"vault_breaker": ["Vault Breaker", "Зламувач", "Łamacz skarbca"],
	"vault_breaker_tip": ["A heavy rising punch with a long recovery.", "Важкий висхідний удар із довгим відновленням.", "Ciężki cios od dołu z długim powrotem do gardy."],
	"stone_sweep": ["Stone Sweep", "Кам’яна дуга", "Kamienny łuk"],
	"stone_sweep_tip": ["A wide frontal sweep; the core opens after impact.", "Широкий удар перед собою; після удару ядро відкривається.", "Szerokie uderzenie z przodu; po trafieniu rdzeń się otwiera."],
	"fault_slam": ["Fault Slam", "Розлом", "Wstrząs uskoku"],
	"fault_slam_tip": ["A slow ground impact around the boss; the core opens afterwards.", "Повільний удар по землі навколо боса; після нього ядро відкривається.", "Powolne uderzenie w ziemię wokół bossa; potem rdzeń się otwiera."],
	"stone_plates": ["Stone Plates", "Кам’яні плити", "Kamienne płyty"],
	"stone_plates_tip": ["Frontal direct hits are reduced; side and rear attacks avoid this extra protection. It weakens as the armor cracks and pauses while the core is exposed.", "Прямі удари спереду послаблюються; збоку та ззаду цей додатковий захист не діє. Він слабшає з руйнуванням броні й вимикається, поки ядро відкрите.", "Bezpośrednie ciosy z przodu są osłabiane; ataki z boku i z tyłu omijają tę dodatkową ochronę. Słabnie ona wraz z pękaniem pancerza i znika, gdy rdzeń jest odsłonięty."],
	"exposed_core": ["Exposed Core", "Відкрите ядро", "Odsłonięty rdzeń"],
	"exposed_core_tip": ["After a sweep or slam, hits resolved to the torso deal more damage for a short time.", "Після дуги або розлому удари, що влучили в торс, короткий час завдають більшої шкоди.", "Po łuku lub wstrząsie trafienia w tułów przez krótki czas zadają większe obrażenia."],
	"colossus_mass": ["Colossus Mass", "Вага колоса", "Masa kolosa"],
	"colossus_mass_tip": ["The guardian resists some displacement but can still be interrupted.", "Вартовий частково опирається відкиданню, але його дію все ще можна перервати.", "Strażnik częściowo opiera się odrzuceniu, ale nadal można przerwać jego akcję."],
	"sealed_guardian": ["Sealed Guardian", "Запечатаний вартовий", "Zapieczętowany strażnik"],
	"cracked_shell": ["Cracked Shell", "Потрісканий панцир", "Popękany pancerz"],
	"unstable_core": ["Unstable Core", "Нестабільне ядро", "Niestabilny rdzeń"],
	"core_exposed_status": ["Core exposed", "Ядро відкрите", "Rdzeń odsłonięty"],
}

static func text(key: String) -> String:
	var words: Array = COPY.get(key, [])
	if words.size() != 3:
		return ""
	var index := Language.LOCALES.find(Language.current_locale())
	return str(words[index if index >= 0 else 0])

static func is_matching_revision(selected: Dictionary, boss: Dictionary) -> bool:
	return str(boss.get("canonical_code", "")) == "mvp_vault_warden" and str(selected.get("balance_policy_version", "")) == REVISION
