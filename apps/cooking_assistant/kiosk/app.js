const POLL_MS = 500;
const OVERLAY_STATES = new Set(["listening", "thinking", "speaking"]);

const topBarEl = document.getElementById("top-bar");
const viewEl = document.getElementById("view");
const dockEl = document.getElementById("bottom-dock");
const flowPillEl = document.getElementById("flow-pill");
const toastEl = document.getElementById("toast");

let lastToastKey = "";

async function postCommand(body) {
  await fetch("/api/command", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function cmd(intent, fields = {}) {
  return postCommand({ intent, ...fields });
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

function button(label, className, onClick, extra = {}) {
  const btn = el("button", className || "card-btn", label);
  btn.type = "button";
  btn.addEventListener("click", onClick);
  Object.assign(btn, extra);
  return btn;
}

function renderTopBar(payload) {
  topBarEl.replaceChildren();
  const top = payload.top_bar || {};
  const badge = el("div", "badge", top.fsm_badge || (payload.state || "IDLE").toUpperCase());
  topBarEl.appendChild(badge);
  topBarEl.appendChild(el("div", "profile-label", top.cooker_profile_label || "Cook"));

  const tabs = el("nav", "nav-tabs");
  const navTabs = top.nav_tabs || payload.nav_tabs || [];
  const screen = payload.screen;
  navTabs.forEach((tab) => {
    const active =
      (tab.id === "home" && screen === "session_hub") ||
      (tab.id === "browse" && screen === "discovery") ||
      (tab.id === "10_day" && screen === "meal_planner");
    tabs.appendChild(
      button(tab.label, `tab-btn${active ? " active" : ""}`, () => cmd(tab.command))
    );
  });
  topBarEl.appendChild(tabs);

  const settings = top.settings;
  if (settings && screen !== "user_preferences") {
    topBarEl.appendChild(
      button(settings.label || "Settings", "settings-btn", () => cmd(settings.command))
    );
  }
}

function renderDock(payload) {
  dockEl.replaceChildren();
  const dock = payload.bottom_dock || {};
  const timers = el("div", "timers-strip");
  const sessionTimers = payload.timers || [];
  if (sessionTimers.length) {
    sessionTimers.forEach((t) => {
      timers.appendChild(el("span", "timer-chip", t.label || t.id || "Timer"));
    });
  } else {
    timers.appendChild(el("span", "timer-chip", "No active timers"));
    timers.appendChild(button("+ Timer", "pill-btn", () => cmd("timer_add", { minutes: 5 })));
  }
  dockEl.appendChild(timers);

  const share = dock.share_pdf || {};
  dockEl.appendChild(
    button(share.label || "Share PDF", "dock-btn", () =>
      cmd(share.command || "export_pdf", {
        phase: share.phase || "drawer",
        recipe_id: payload.recipe_id || 1,
        servings: payload.servings || 4,
      })
    )
  );

  const cta = dock.session_cta;
  if (cta) {
    dockEl.appendChild(
      button(cta.label || "Hey Chef", "dock-btn primary", () => cmd(cta.command || "hey_chef"))
    );
  }
}

function renderPreferences(payload) {
  viewEl.replaceChildren();
  viewEl.appendChild(el("h1", "prefs-title", payload.title || "Your preferences"));
  viewEl.appendChild(el("p", "prefs-subtitle", payload.subtitle || ""));

  const selected = new Set(payload.selected_cuisine_ids || []);
  let language = payload.conversation_language || payload.default_conversation_language || "en";

  (payload.cuisine_groups || []).forEach((group) => {
    const section = el("section", "prefs-group");
    section.appendChild(el("h2", "", group.region_group || "Cuisines"));
    const row = el("div", "prefs-chip-row");
    (group.chips || []).forEach((chip) => {
      const active = selected.has(chip.cuisine_id);
      const chipBtn = button(
        chip.name,
        `prefs-chip${active ? " active" : ""}`,
        () => {
          if (selected.has(chip.cuisine_id)) selected.delete(chip.cuisine_id);
          else selected.add(chip.cuisine_id);
          chipBtn.classList.toggle("active");
        },
        { "aria-pressed": active }
      );
      row.appendChild(chipBtn);
    });
    section.appendChild(row);
    viewEl.appendChild(section);
  });

  const langSection = el("section", "prefs-group");
  langSection.appendChild(el("h2", "", "Conversation language"));
  const langRow = el("div", "prefs-lang-row");
  (payload.language_options || []).forEach((opt) => {
    langRow.appendChild(
      button(
        opt.label,
        `prefs-lang${opt.selected ? " active" : ""}`,
        () => {
          language = opt.code;
          langRow.querySelectorAll(".prefs-lang").forEach((node) => node.classList.remove("active"));
          langRow.querySelectorAll(".prefs-lang").forEach((node) => {
            if (node.textContent === opt.label) node.classList.add("active");
          });
        },
        { "aria-pressed": !!opt.selected }
      )
    );
  });
  langSection.appendChild(langRow);
  viewEl.appendChild(langSection);

  const actions = el("div", "prefs-actions");
  const save = payload.primary_action || {};
  actions.appendChild(
    button(save.label || "Continue", "card-btn primary", () =>
      cmd(save.command || "preferences_save", {
        cuisine_ids: Array.from(selected),
        conversation_language: language,
      })
    )
  );
  const skip = payload.skip_action;
  if (skip) {
    actions.appendChild(
      button(skip.label || "Skip for now", "tile-btn", () =>
        cmd(skip.command || "preferences_skip", { conversation_language: language })
      )
    );
  }
  viewEl.appendChild(actions);
}

function renderHub(payload) {
  viewEl.replaceChildren();
  const card = payload.hey_chef_card || {};
  viewEl.appendChild(
    button(card.label || "Hey Chef", "hey-chef-card card-btn", () =>
      cmd(card.command || payload.cta || "hey_chef")
    )
  );

  if (payload.import_prompt) {
    viewEl.appendChild(el("p", "", "Import: paste a URL in Hey Chef when ready."));
  }

  const tiles = el("div", "quick-tiles");
  (payload.quick_tiles || []).forEach((tile) => {
    tiles.appendChild(button(tile.label, "tile-btn", () => cmd(tile.command)));
  });
  viewEl.appendChild(tiles);

  (payload.recommendation_shelves || []).forEach((shelf) => {
    const section = el("section", "shelf");
    section.appendChild(el("h2", "", shelf.title));
    const row = el("div", "shelf-row");
    (shelf.items || []).forEach((item) => {
      const cardEl = el("div", "shelf-card");
      cardEl.appendChild(el("strong", "", item.title));
      cardEl.appendChild(el("span", "", item.reason || ""));
      cardEl.appendChild(
        button("Open", "card-btn", () =>
          cmd(item.pick_command || "recipe_pick", { recipe_id: item.recipe_id })
        )
      );
      row.appendChild(cardEl);
    });
    section.appendChild(row);
    viewEl.appendChild(section);
  });
}

function renderDiscovery(payload) {
  viewEl.replaceChildren();
  // #region agent log
  fetch("http://127.0.0.1:7852/ingest/c534007e-939c-4788-a391-a2612731160f", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Debug-Session-Id": "a61b35" },
    body: JSON.stringify({
      sessionId: "a61b35",
      location: "kiosk/app.js:renderDiscovery",
      message: "render discovery",
      hypothesisId: "H4",
      data: {
        sectionCount: (payload.sections || []).length,
        chipCount: (payload.dimension_chips || []).length,
        emptyCatalog: !!payload.empty_catalog,
      },
      timestamp: Date.now(),
    }),
  }).catch(() => {});
  // #endregion
  const toolbar = el("div", "discovery-toolbar");
  (payload.pivot?.options || []).forEach((opt) => {
    const selected = opt.id === payload.pivot?.value;
    toolbar.appendChild(
      button(opt.label, `pill-btn${selected ? " active" : ""}`, () =>
        cmd(payload.pivot?.command || "discovery_pivot", { pivot: opt.id })
      )
    );
  });
  (payload.sort?.options || []).forEach((opt) => {
    const selected = opt.id === payload.sort?.value;
    toolbar.appendChild(
      button(opt.label, `pill-btn${selected ? " active" : ""}`, () =>
        cmd(payload.sort?.command || "discovery_sort", { sort: opt.id })
      )
    );
  });
  viewEl.appendChild(toolbar);

  const chips = payload.dimension_chips || [];
  if (chips.length) {
    const chipRow = el("div", "dimension-chips");
    const axis =
      payload.dimension_axis === "category" ? "Categories" : "Cuisines";
    chipRow.appendChild(el("span", "chip-axis-label", axis));
    chips.forEach((chip) => {
      chipRow.appendChild(
        button(chip.label, `pill-btn${chip.selected ? " active" : ""}`, () =>
          cmd(chip.command || "discovery_select", { dimension: chip.id })
        )
      );
    });
    if (payload.dimension_filter) {
      chipRow.appendChild(
        button("All", "pill-btn", () =>
          cmd(payload.dimension_clear_command || "discovery_select", { clear: true })
        )
      );
    }
    viewEl.appendChild(chipRow);
  }

  if (payload.empty_catalog) {
    viewEl.appendChild(
      el(
        "p",
        "empty-hint",
        "No recipes in the library yet. Import a recipe or run migrate to load the demo catalog."
      )
    );
  }

  (payload.sections || []).forEach((section) => {
    viewEl.appendChild(el("h3", "section-title", section.label));
    (section.groups || []).forEach((group) => {
      viewEl.appendChild(el("h4", "", group.label));
      const row = el("div", "shelf-row");
      (group.recipes || []).forEach((recipe) => {
        const cardEl = el("div", "shelf-card");
        cardEl.appendChild(el("strong", "", recipe.title));
        const meta = [recipe.source_creator, recipe.cuisine].filter(Boolean).join(" · ");
        cardEl.appendChild(el("span", "", meta));
        cardEl.appendChild(
          button("Cook", "recipe-btn", () =>
            cmd(recipe.pick_command || "recipe_pick", { recipe_id: recipe.recipe_id })
          )
        );
        row.appendChild(cardEl);
      });
      viewEl.appendChild(row);
    });
  });
}

function renderMealPlanner(payload) {
  viewEl.replaceChildren();
  viewEl.appendChild(button("Grocery rollup", "tile-btn", () => cmd("meal_plan_grocery_rollup")));
  const grid = el("div", "grid-days");
  (payload.days || []).forEach((day) => {
    const col = el("div", "day-col");
    col.appendChild(el("h3", "", `Day ${day.day_index}`));
    Object.entries(day.slots || {}).forEach(([slot, info]) => {
      const row = el("div", "slot-row");
      row.appendChild(el("span", "", `${slot}: ${info.recipe_title || "—"}`));
      col.appendChild(row);
    });
    grid.appendChild(col);
  });
  viewEl.appendChild(grid);
}

function renderGrocery(payload) {
  viewEl.replaceChildren();
  viewEl.appendChild(el("h2", "", "Grocery rollup"));
  const list = el("ul", "");
  (payload.grocery?.numeric_lines || []).forEach((line) => {
    const li = el("li", "", `${line.qty_numeric || ""} ${line.unit || ""} ${line.name}`.trim());
    list.appendChild(li);
  });
  viewEl.appendChild(list);
}

function renderExportDrawer(payload) {
  viewEl.replaceChildren();
  viewEl.appendChild(el("h2", "", `Export · ${payload.drawer_phase || "configure"}`));
  const panel = el("div", "export-panel");
  panel.appendChild(el("p", "", `Recipe #${payload.recipe_id} · ${payload.servings} servings`));

  (payload.channels || []).forEach((ch) => {
    const row = el("label", "");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "channel";
    input.value = ch.id;
    input.checked = !!ch.selected;
    input.disabled = !ch.selectable;
    row.appendChild(input);
    row.appendChild(document.createTextNode(ch.label));
    panel.appendChild(row);
  });

  panel.appendChild(
    button("Export PDF", "dock-btn primary", () => {
      const selected = panel.querySelector('input[name="channel"]:checked');
      cmd("export_pdf", {
        recipe_id: payload.recipe_id,
        servings: payload.servings,
        channel: selected ? selected.value : "lan_qr",
        ui_confirmed: true,
      });
    })
  );
  viewEl.appendChild(panel);

  if (payload.toast?.message) {
    showToast(payload.toast.message, payload.toast.variant);
  }
  if (payload.qr?.download_url) {
    const qr = el("div", "qr-box", payload.qr.download_url);
    viewEl.appendChild(qr);
  }
}

function renderActiveCook(payload) {
  viewEl.replaceChildren();
  viewEl.appendChild(el("h2", "", payload.recipe_title || "Cooking"));
  viewEl.appendChild(
    el(
      "div",
      "step-card",
      payload.step_card?.text || `Step ${payload.step_index + 1} / ${payload.step_total}`
    )
  );
  viewEl.appendChild(
    button("Ingredients", "tile-btn", () => {
      const drawer = payload.ingredients_drawer || {};
      alert((drawer.items || []).map((i) => i.name).join("\n") || "No ingredients");
    })
  );
}

function renderFlowOverlay(overlay) {
  if (!overlay) {
    flowPillEl.classList.add("hidden");
    return;
  }
  const state = (overlay.state || "").toLowerCase();
  if (!OVERLAY_STATES.has(state)) {
    flowPillEl.classList.add("hidden");
    return;
  }
  flowPillEl.classList.remove("hidden");
  const transcript = overlay.transcript ? ` — ${overlay.transcript}` : "";
  flowPillEl.textContent = `${state.toUpperCase()}${transcript}`;
}

function showToast(message, variant) {
  const key = `${variant}:${message}`;
  if (key === lastToastKey) return;
  lastToastKey = key;
  toastEl.textContent = message;
  toastEl.classList.remove("hidden", "error");
  if (variant === "error") toastEl.classList.add("error");
  setTimeout(() => toastEl.classList.add("hidden"), 4000);
}

function renderView(kind, payload) {
  renderTopBar(payload);
  renderDock(payload);
  const screen = payload.screen || kind;
  if (screen === "user_preferences" || kind === "user_preferences") renderPreferences(payload);
  else if (screen === "session_hub" || kind === "session_hub") renderHub(payload);
  else if (screen === "discovery" || kind === "discovery") renderDiscovery(payload);
  else if (screen === "meal_planner" || kind === "meal_planner") renderMealPlanner(payload);
  else if (screen === "grocery_rollup" || kind === "grocery_rollup") renderGrocery(payload);
  else if (screen === "export_drawer" || kind === "export_drawer") renderExportDrawer(payload);
  else if (screen === "active_cook" || kind === "active_cook") renderActiveCook(payload);
  else viewEl.replaceChildren(el("p", "", `Waiting (${kind})…`));
}

async function pollUi() {
  try {
    const res = await fetch("/api/ui");
    const data = await res.json();
    if (data.kind === "flow_state") {
      renderFlowOverlay(data.payload);
      return;
    }
    if (data.payload) renderView(data.kind, data.payload);
    renderFlowOverlay(data.flow_overlay);
  } catch (err) {
    viewEl.replaceChildren(el("p", "", "Connecting to coordinator…"));
  }
}

setInterval(pollUi, POLL_MS);
pollUi();