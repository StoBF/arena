class_name Palette
## Orbital Circuit identity shared by scenes, controls, and compact chat.

const BG_BASE        := Color("070c13")
const BG_VOID        := Color("070c13")
const PANEL_BG       := Color("0d1520")
const PANEL_BG_LIGHT := Color("142231")
const PANEL_BG_DEEP  := Color("0a111a")

const CYAN           := Color("55ddf0")
const CYAN_DIM       := Color("287e91")
const BLUE           := Color("408cff")
const ORANGE         := Color("ffbf69")
# Preserve existing consumers while moving the warm accent to energy orange.
const GOLD           := ORANGE
const RED            := Color("ff7e89")
const GREEN          := Color("72dfbe")

const GLOW_CYAN      := Color(0.08, 0.77, 1.0, 0.18)
const GLOW_GOLD      := Color(1.0, 0.48, 0.12, 0.15)
const GLOW_RED       := Color(1.0, 0.20, 0.35, 0.15)

const BORDER_NONE    := Color("162430")
const BORDER_FAINT   := Color("243849")
const BORDER_DIM     := Color("294055")

const TEXT_BRIGHT    := Color("edf5fc")
const TEXT_PRIMARY   := Color("edf5fc")
const TEXT_SECONDARY := Color("a4b5c9")
const TEXT_MUTED     := Color("8da0b3")
const TEXT_FAINT     := Color("4c6c81")
const TEXT_DANGER    := RED
const TEXT_SUCCESS   := GREEN

const BTN_BG         := Color("14212c")
const BTN_EDGE       := Color("3b5260")
const BTN_EDGE_HOVER := CYAN
const BTN_BG_HOVER   := Color("1a3440")
const BTN_BG_PRESSED := Color("204956")
const BTN_BG_OFF     := Color("131d26")

const CTA_BG         := Color("33291d")
const CTA_BORDER     := ORANGE

const INPUT_BG       := Color("09121c")
const INPUT_BORDER   := BORDER_DIM
const INPUT_FOCUS    := CYAN
