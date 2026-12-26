"use strict";
(() => {
  let token = "";
  let session = 0;
  let previewGeneration = 0;
  const previewUrls = new Map();
  const labels = {
    uk: {uploadHeading: "3. Завантажити зображення", language: "Мова інструментів завантаження", limits: "Статичний PNG, 4:1, до 1024 × 256 і 256 КіБ. Завантаження не є погодженням. Сервер перевіряє та канонізує байти.", file: "Новий PNG", upload: "Завантажити PNG", asset: "Збережене зображення (потребує модерації)", reviewRule: "Для кожної мови кампанії створіть і погодьте окремий креатив. HTML, відео, анімація та зовнішні URL зображень не приймаються.", success: "Операцію підтверджено сервером.", choose: "Виберіть один PNG до 256 КіБ.", preview: "ПРИВАТНИЙ ПЕРЕГЛЯД АДМІНІСТРАТОРА", stored: "SHA-256 збереженого PNG", source: "SHA-256 завантажених байтів", newAsset: "Завантажене зображення", builtin: "Вбудоване демозображення", session: "Сесію змінено; повторіть дію.", failed: "Недійсне зображення попереднього перегляду."},
    en: {uploadHeading: "3. Upload an image", language: "Upload tools language", limits: "Static PNG, 4:1, up to 1024 × 256 and 256 KiB. Upload is not approval. The server validates and canonicalizes bytes.", file: "New PNG", upload: "Upload PNG", asset: "Stored image (creative review required)", reviewRule: "Create and approve a separate creative for every campaign locale. HTML, video, animation and remote image URLs are rejected.", success: "Operation confirmed by the server.", choose: "Choose one PNG up to 256 KiB.", preview: "PRIVATE ADMIN PREVIEW", stored: "Stored PNG SHA-256", source: "Uploaded bytes SHA-256", newAsset: "Uploaded image", builtin: "Built-in demo image", session: "Session changed; repeat the action.", failed: "Invalid preview image."},
    pl: {uploadHeading: "3. Prześlij obraz", language: "Język narzędzi przesyłania", limits: "Statyczny PNG, 4:1, do 1024 × 256 i 256 KiB. Przesłanie nie oznacza zatwierdzenia. Serwer sprawdza i kanonizuje bajty.", file: "Nowy PNG", upload: "Prześlij PNG", asset: "Zapisany obraz (wymaga moderacji kreacji)", reviewRule: "Utwórz i zatwierdź osobną kreację dla każdego języka kampanii. HTML, wideo, animacje i zdalne adresy obrazów są odrzucane.", success: "Operacja potwierdzona przez serwer.", choose: "Wybierz jeden PNG do 256 KiB.", preview: "PRYWATNY PODGLĄD ADMINISTRATORA", stored: "SHA-256 zapisanego PNG", source: "SHA-256 przesłanych bajtów", newAsset: "Przesłany obraz", builtin: "Wbudowany obraz demonstracyjny", session: "Sesja zmieniona; powtórz operację.", failed: "Nieprawidłowy obraz podglądu."}
  };
  Object.assign(labels.uk, {bindingLocale: "\u041c\u043e\u0432\u0430 \u043a\u0440\u0435\u0430\u0442\u0438\u0432\u0443", bindingHeading: "6. Закріпити спонсора зустрічі", bindingContext: "Контекст", bindingMatch: "Звичайний матч", bindingRaid: "Canonical Raid", bindingNumeric: "Numeric PvP Room ID", bindingUuid: "Canonical Raid room UUID", bindingCampaign: "Чинна погоджена кампанія", bindingSubmit: "Закріпити до першого призначення", bindingRules: "PvP використовує число, Raid — окремий канонічний UUID. Уже призначений спонсор не перепризначається. Пізнє призначення є рекламою під час replay, без твердження про спонсорство минулого бою. Пауза зберігає binding і дає нейтральний fallback.", bindingCreated: "Призначено", bindingAfterCombat: "Реклама під час Raid replay", bindingNoCampaign: "Немає чинної кампанії з placements цього контексту"});
  Object.assign(labels.en, {bindingLocale: "Creative language", bindingHeading: "6. Bind an encounter sponsor", bindingContext: "Context", bindingMatch: "Normal match", bindingRaid: "Canonical Raid", bindingNumeric: "Numeric PvP Room ID", bindingUuid: "Canonical Raid room UUID", bindingCampaign: "Currently eligible reviewed campaign", bindingSubmit: "Bind before first assignment", bindingRules: "PvP uses a number; Raid uses a separate canonical UUID. An assigned sponsor cannot be replaced. A late assignment is advertising during replay, without claiming sponsorship of the past fight. Pause preserves the binding and returns neutral fallback.", bindingCreated: "Assigned", bindingAfterCombat: "Advertising during Raid replay", bindingNoCampaign: "No eligible campaign with placements for this context"});
  Object.assign(labels.pl, {bindingLocale: "J\u0119zyk kreacji", bindingHeading: "6. Przypisz sponsora spotkania", bindingContext: "Kontekst", bindingMatch: "Zwykły mecz", bindingRaid: "Canonical Raid", bindingNumeric: "Numeryczny PvP Room ID", bindingUuid: "Kanoniczny UUID pokoju Raid", bindingCampaign: "Aktualna zatwierdzona kampania", bindingSubmit: "Przypisz przed pierwszym przydziałem", bindingRules: "PvP używa liczby, Raid osobnego kanonicznego UUID. Przydzielonego sponsora nie można zastąpić. Późny przydział oznacza reklamę podczas powtórki, bez twierdzenia o sponsorowaniu dawnej walki. Pauza zachowuje przydział i daje neutralny widok.", bindingCreated: "Przypisano", bindingAfterCombat: "Reklama podczas powtórki Raid", bindingNoCampaign: "Brak aktualnej kampanii z miejscami dla tego kontekstu"});
  let catalog = {sponsors: [], campaigns: [], creatives: []};
  const el = id => document.getElementById(id);
  const t = key => (labels[el("upload_language").value] || labels.uk)[key];
  el("upload_language").addEventListener("change", () => {
    for (const node of document.querySelectorAll("[data-upload-label]")) node.textContent = t(node.dataset.uploadLabel);
    bindingOptions();
  });
  function clearPreviews() {
    previewGeneration++;
    for (const url of previewUrls.values()) URL.revokeObjectURL(url);
    previewUrls.clear();
    el("preview_surface").replaceChildren(); el("upload_preview").replaceChildren();
  }
  function forgetProtectedState() {
    token = ""; session++; clearPreviews();
    catalog = {sponsors: [], campaigns: [], creatives: []};
    el("controls").hidden = true; el("output").textContent = "";
    el("upload_result").textContent = ""; el("upload_file").value = "";
    el("binding_result").textContent = "";
    el("local_preview").replaceChildren(); el("board_guide_image").replaceChildren();
    el("campaign_list").replaceChildren();
    el("transition_context").textContent = "";
  }
  async function previewImage(hash, alt, target) {
    if (!/^[0-9a-f]{64}$/.test(hash) || !token) throw new Error(t("failed"));
    const currentSession = session, currentGeneration = ++previewGeneration;
    const response = await fetch("/sponsorship/admin/assets/" + hash + ".png", {
      headers: {Authorization: "Bearer " + token}, cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(8000)});
    if (session === currentSession && [401, 403].includes(response.status)) forgetProtectedState();
    if (!response.ok) throw new Error("HTTP " + response.status);
    if (!(response.headers.get("content-type") || "").startsWith("image/png")) throw new Error(t("failed"));
    const bytes = await response.arrayBuffer();
    if (!bytes.byteLength || bytes.byteLength > 262144) throw new Error(t("failed"));
    const actualHash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))].map(value => value.toString(16).padStart(2, "0")).join("");
    if (actualHash !== hash) throw new Error(t("failed"));
    if (session !== currentSession || currentGeneration !== previewGeneration || !token) throw new Error(t("session"));
    if (previewUrls.has(target)) URL.revokeObjectURL(previewUrls.get(target));
    const url = URL.createObjectURL(new Blob([bytes], {type: "image/png"})); previewUrls.set(target, url);
    const image = document.createElement("img"); image.src = url; image.alt = alt;
    el(target).replaceChildren(image);
  }
  const status = text => { el("status").textContent = text; };
  const values = form => Object.fromEntries(new FormData(form).entries());
  const output = data => { el("output").textContent = JSON.stringify(data, null, 2); };
  async function api(path, body, anonymous = false) {
    const currentSession = session;
    const headers = {"Content-Type": "application/json"};
    if (!anonymous) {
      if (!token) throw new Error("Спочатку увійдіть.");
      headers.Authorization = "Bearer " + token;
    }
    const response = await fetch(path, {method: body === undefined ? "GET" : "POST", headers,
      body: body === undefined ? undefined : JSON.stringify(body), cache: "no-store", credentials: "same-origin"});
    if (currentSession === session && !anonymous && [401, 403].includes(response.status)) forgetProtectedState();
    const data = await response.json();
    if (currentSession !== session) throw new Error(t("session"));
    if (!response.ok) throw new Error("HTTP " + response.status + " · " + JSON.stringify(data.detail));
    return data;
  }
  function options(select, rows, label) {
    const previous = select.value;
    select.replaceChildren();
    for (const row of rows) {
      const option = document.createElement("option");
      option.value = String(row.id); option.textContent = label(row); select.append(option);
    }
    if (rows.some(row => String(row.id) === previous)) select.value = previous;
  }
  function bindingOptions() {
    const raid = el("binding_context").value === "raid";
    const form = el("binding");
    el("match_room_field").hidden = raid; form.elements.room_id.disabled = raid; form.elements.room_id.required = !raid;
    el("raid_room_field").hidden = !raid; form.elements.raid_room_id.disabled = !raid; form.elements.raid_room_id.required = raid;
    const codes = raid ? ["raid_room_card", "raid_arena_wall", "raid_result_credit", "raid_replay_overlay"] : ["arena_perimeter", "arena_wall", "prematch_card", "result_credit", "replay_overlay", "event_banner"];
    const now = Date.now();
    const locale = form.elements.locale.value;
    const rows = catalog.campaigns.filter(row => row.status === "active" && Date.parse(row.starts_at) <= now && Date.parse(row.ends_at) > now && row.placement_codes.some(code => codes.includes(code)) && row.locales.includes(locale) && catalog.creatives.some(creative => creative.campaign_id === row.id && creative.locale === locale && creative.moderation_status === "approved") && catalog.sponsors.some(sponsor => sponsor.id === row.sponsor_id && sponsor.status === "active"));
    options(el("binding_campaigns"), rows, row => row.id + " · " + row.name + " · v" + row.version);
    if (!rows.length) {
      const option = document.createElement("option"); option.value = ""; option.textContent = t("bindingNoCampaign"); el("binding_campaigns").append(option);
    }
  }
  el("binding_context").addEventListener("change", () => { el("binding_result").textContent = ""; bindingOptions(); });
  el("binding").elements.locale.addEventListener("change", () => { el("binding_result").textContent = ""; bindingOptions(); });
  async function refresh() {
    catalog = await api("/sponsorship/admin/catalog");
    showReadiness(catalog.readiness);
    showCampaigns();
    for (const select of document.querySelectorAll("select[data-kind]")) {
      const kind = select.dataset.kind;
      options(select, catalog[kind], row => row.id + " · " + (row.display_name || row.name || row.alt_text) + " · " + (row.status || row.moderation_status) + " · v" + row.version);
    }
    if (!el("placements").children.length) for (const row of catalog.placements) {
      const option = document.createElement("option"); option.value = row.code; option.textContent = row.arena_id ? row.arena_id + " / " + row.code : "UI / " + row.code;
      option.selected = !row.arena_id && !row.code.startsWith("raid_"); el("placements").append(option);
    }
    options(el("assets"), Object.keys(catalog.assets).map(key => ({id: key})), row => row.id + " / " + t(catalog.assets[row.id].uploaded ? "newAsset" : "builtin"));
    bindingOptions();
    showTransitionContext();
    el("controls").hidden = false; output(catalog);
  }
  function showReadiness(readiness) {
    if (!readiness) return;
    el("advertising_readiness").textContent = readiness.upload_available
      ? "Реклама доступна. Завантаження PNG готове; для керування потрібен чинний адміністратор бази."
      : (readiness.causes || []).map(cause => cause.code + ": " + cause.message + " " + cause.action).join("\n");
  }
  function showCampaigns() {
    const table = document.createElement("table"), header = document.createElement("tr");
    for (const name of ["ID / кампанія", "Стан", "Арена / фізичні слоти", "Розклад (UTC)", "Зображення", "Дія"]) {
      const cell = document.createElement("th"); cell.textContent = name; header.append(cell);
    }
    table.append(header);
    const now = Date.now();
    for (const campaign of catalog.campaigns) {
      const row = document.createElement("tr");
      const state = campaign.status === "expired" ? "Відкликана / завершена" : Date.parse(campaign.ends_at) <= now ? "Період завершено" : campaign.status === "paused" ? "Пауза" : campaign.status === "active" && Date.parse(campaign.starts_at) > now ? "Запланована" : campaign.status === "active" ? "Активна" : campaign.status;
      const images = catalog.creatives.filter(creative => creative.campaign_id === campaign.id && creative.format === "image");
      const details = [campaign.id + " / " + campaign.name, state, campaign.placement_codes.filter(code => catalog.placements.some(placement => placement.code === code && placement.arena_id)).join(", ") || "Лише інтерфейс", campaign.starts_at + " → " + campaign.ends_at, images.map(creative => "#" + creative.id + " " + creative.locale + " " + creative.moderation_status).join(", ")];
      for (const value of details) { const cell = document.createElement("td"); cell.textContent = value; row.append(cell); }
      const cell = document.createElement("td");
      if (["approved", "active", "paused"].includes(campaign.status)) {
        const button = document.createElement("button"); button.type = "button"; button.textContent = "Відкликати #" + campaign.id;
        button.addEventListener("click", () => run(async () => {
          await api("/sponsorship/admin/campaigns/" + campaign.id + "/transition", {expected_version: campaign.version, status: "expired"});
          await refresh();
        })); cell.append(button);
      }
      row.append(cell); table.append(row);
    }
    el("campaign_list").replaceChildren(table);
  }
  function showTransitionContext() {
    const form = el("transition"), target = el("transition_context");
    const campaign = catalog.campaigns.find(row => row.id === Number(form.elements.campaign_id.value));
    if (!campaign) { target.textContent = "Виберіть кампанію, щоб перевірити місце показу перед дією."; return; }
    const action = form.elements.status.selectedOptions[0]?.textContent || form.elements.status.value;
    const boards = campaign.placement_codes.map(code => catalog.placements.find(row => row.code === code && row.arena_id))
      .filter(Boolean).map(row => row.arena_id + " / " + row.code);
    const images = catalog.creatives.filter(row => row.campaign_id === campaign.id && row.format === "image")
      .sort((a, b) => a.id - b.id).map(row => "#" + row.id + " " + row.locale + " · " + row.moderation_status);
    target.textContent = [
      "Дія: " + action + ". Кампанія #" + campaign.id + " «" + campaign.name + "» (зараз: " + campaign.status + ").",
      boards.length ? "Арена / фізичний щит: " + boards.join(", ") + "." : "Фізичних щитів немає. Місця інтерфейсу: " + campaign.placement_codes.join(", ") + ".",
      "Розклад UTC: " + campaign.starts_at + " → " + campaign.ends_at + ". Мови: " + campaign.locales.join(", ") + ".",
      "Зображення: " + (images.join("; ") || "не додані") + ".",
      boards.length ? "Для нового бою: до чотирьох погоджених зображень однієї мови, за ID, по 15 секунд. Чинний бій не перепризначається." : ""
    ].filter(Boolean).join("\n");
  }
  el("transition").elements.campaign_id.addEventListener("change", showTransitionContext);
  el("transition").elements.status.addEventListener("change", showTransitionContext);
  async function run(action) {
    const buttons = [...document.querySelectorAll("button")];
    buttons.forEach(button => { button.disabled = true; });
    try { await action(); status(t("success")); }
    catch (error) { status(String(error.message || error)); }
    finally { buttons.forEach(button => { button.disabled = false; }); }
  }
  function submit(id, action) {
    el(id).addEventListener("submit", event => { event.preventDefault(); run(() => action(values(event.target), event.target)); });
  }
  const selected = (kind, id) => {
    const row = catalog[kind].find(item => item.id === Number(id));
    if (!row) throw new Error("Оновіть каталог і виберіть запис.");
    return row;
  };
  submit("login", async body => {
    forgetProtectedState();
    const data = await api("/auth/login", body, true); clearPreviews(); session++; token = data.access_token;
    el("login").elements.password.value = ""; await refresh();
  });
  el("forget").addEventListener("click", () => {
    forgetProtectedState();
    status("Локальну сесію забуто. Для серверного logout використайте звичайний вихід з облікового запису.");
  });
  submit("sponsor", async body => {
    body.demo = body.category === "demo";
    body.approved_domains = body.approved_domains.split(",").map(item => item.trim()).filter(Boolean);
    if (!body.legal_identity) delete body.legal_identity;
    const result = await api("/sponsorship/admin/sponsors", body); await refresh(); output(result);
  });
  submit("campaign", async (body, form) => {
    body.sponsor_id = Number(body.sponsor_id); body.priority = Number(body.priority);
    body.starts_at = new Date(body.starts_at).toISOString(); body.ends_at = new Date(body.ends_at).toISOString();
    body.placement_codes = [...form.elements.placement_codes.selectedOptions].map(option => option.value);
    body.locales = [...form.elements.locales.selectedOptions].map(option => option.value);
    if (!body.destination_url) delete body.destination_url;
    const result = await api("/sponsorship/admin/campaigns", body); await refresh(); output(result);
  });
  submit("creative", async body => {
    body.campaign_id = Number(body.campaign_id);
    if (body.format === "image") delete body.text; else delete body.asset_key;
    const result = await api("/sponsorship/admin/creatives", body); await refresh(); output(result);
  });
  el("upload_file").addEventListener("change", async () => {
    const file = el("upload_file").files[0], surface = el("local_preview"), statusNode = el("local_preview_status");
    surface.replaceChildren(); statusNode.textContent = "";
    if (!file) return;
    if (file.type !== "image/png" || !file.size || file.size > 262144) {
      statusNode.textContent = "PNG only; maximum 256 KiB."; return;
    }
    try {
      const bitmap = await createImageBitmap(file);
      const width = bitmap.width, height = bitmap.height; bitmap.close();
      if (width > 1024 || height > 256 || width !== 4 * height) throw new Error("4:1 PNG, maximum 1024 x 256 pixels.");
      const image = document.createElement("img"), url = URL.createObjectURL(file);
      image.onload = () => URL.revokeObjectURL(url); image.onerror = () => URL.revokeObjectURL(url);
      image.src = url; image.alt = "Local preview before upload"; surface.replaceChildren(image);
      statusNode.textContent = width + " x " + height + " | " + file.size + " B | 4:1";
    } catch (error) { statusNode.textContent = String(error.message || error); }
  });
  el("upload").addEventListener("submit", event => {
    event.preventDefault(); run(async () => {
      const file = el("upload_file").files[0], currentSession = session;
      if (!file || !file.size || file.size > 262144) throw new Error(t("choose"));
      if (!token) throw new Error(t("session"));
      const response = await fetch("/sponsorship/admin/assets", {method: "POST",
        headers: {"Content-Type": "image/png", Authorization: "Bearer " + token}, body: file,
        cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(10000)});
      if (currentSession === session && [401, 403].includes(response.status)) forgetProtectedState();
      const result = await response.json();
      if (currentSession !== session || !token) throw new Error(t("session"));
      if (!response.ok) throw new Error("HTTP " + response.status + " · " + JSON.stringify(result.detail));
      await refresh(); el("assets").value = result.asset_key;
      el("upload_result").textContent = t("stored") + ": " + result.sha256 + " · " + result.width + " × " + result.height + " · " + result.bytes + " B\n" + t("source") + ": " + result.submitted_sha256;
      await previewImage(result.sha256, t("preview"), "upload_preview");
      el("upload_file").value = ""; output(result);
    });
  });
  submit("review", async body => {
    const creative = selected("creatives", body.creative_id); delete body.creative_id;
    body.expected_version = creative.version;
    const result = await api("/sponsorship/admin/creatives/" + creative.id + "/review", body); await refresh(); output(result);
  });
  submit("transition", async body => {
    const campaign = selected("campaigns", body.campaign_id); delete body.campaign_id;
    body.expected_version = campaign.version; if (!body.review_note) delete body.review_note;
    const result = await api("/sponsorship/admin/campaigns/" + campaign.id + "/transition", body); await refresh(); output(result);
  });
  submit("binding", async body => {
    body.campaign_id = Number(body.campaign_id);
    if (body.context === "raid") delete body.room_id;
    else { delete body.raid_room_id; body.room_id = Number(body.room_id); }
    const result = await api("/sponsorship/admin/bindings", body);
    output(result);
    el("binding_result").textContent = t("bindingCreated") + " · " + result.context_key + " · " + result.created_at + (result.postcombat_assignment ? " · " + t("bindingAfterCombat") : "");
  });
  el("preview").addEventListener("click", () => run(async () => {
    const creative = selected("creatives", el("review").elements.creative_id.value);
    const surface = el("preview_surface"); surface.replaceChildren();
    const description = document.createElement("p");
    description.textContent = t("preview") + " · " + creative.moderation_status + " · " + creative.alt_text;
    if (creative.format === "image" && /^[0-9a-f]{64}$/.test(creative.content_hash)) {
      await previewImage(creative.content_hash, creative.alt_text, "preview_surface");
    } else { const text = document.createElement("p"); text.textContent = creative.text; surface.append(text); }
    surface.prepend(description);
  }));
  el("show_board_guide").addEventListener("click", () => run(async () => {
    const current = session, arena = el("board_guide").value;
    if (!["signal_ring_v1", "relay_station_v1", "vault_warden_lair_v1"].includes(arena)) throw new Error("Unknown arena");
    const response = await fetch("/sponsorship/admin/arena-guides/" + arena + ".png", {headers: {Authorization: "Bearer " + token}, cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(8000)});
    if (current === session && [401, 403].includes(response.status)) forgetProtectedState();
    if (!response.ok || !(response.headers.get("content-type") || "").startsWith("image/png")) throw new Error("Arena guide unavailable");
    const bytes = await response.arrayBuffer();
    if (current !== session || !token || bytes.byteLength > 524288) throw new Error(t("session"));
    const url = URL.createObjectURL(new Blob([bytes], {type: "image/png"}));
    const image = document.createElement("img"); image.alt = "Статичний вигляд арени з нейтральними щитами";
    image.onload = () => URL.revokeObjectURL(url); image.onerror = () => URL.revokeObjectURL(url); image.src = url;
    el("board_guide_image").replaceChildren(image);
  }));
  el("refresh").addEventListener("click", () => run(refresh));
  el("stats").addEventListener("click", () => run(async () => output(await api("/sponsorship/admin/statistics"))));
  el("retention").addEventListener("click", () => run(async () => output(await api("/sponsorship/admin/retention", {}))));
  const showUTC = () => {
    const form = el("campaign"), start = new Date(form.elements.starts_at.value), end = new Date(form.elements.ends_at.value);
    el("campaign_utc").textContent = isNaN(start) || isNaN(end) ? "" : "UTC: " + start.toISOString() + " → " + end.toISOString() + " · " + Intl.DateTimeFormat().resolvedOptions().timeZone;
  };
  el("campaign").elements.starts_at.addEventListener("change", showUTC);
  el("campaign").elements.ends_at.addEventListener("change", showUTC);
  const localDate = date => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  el("campaign").elements.starts_at.value = localDate(new Date(Date.now() - 60000));
  el("campaign").elements.ends_at.value = localDate(new Date(Date.now() + 7 * 86400000));
  showUTC();
  fetch("/sponsorship/status", {cache: "no-store", signal: AbortSignal.timeout(8000)})
    .then(response => { if (!response.ok) throw new Error("HTTP " + response.status); return response.json(); })
    .then(showReadiness).catch(error => { el("advertising_readiness").textContent = "Перевірка реклами недоступна: " + error.message; });
})();
