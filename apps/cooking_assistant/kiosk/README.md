# Cooking Assistant kiosk (Touch Display 2)

Fullscreen Chromium/Wayland UI at **1280×720** with **56px+** touch targets.

## Voice + touch parity

Every control issues the same coordinator intent as Hey Chef touch flows:

```http
POST /api/command
Content-Type: application/json

{"intent": "hey_chef"}
```

`intent`, `command`, or `name` are accepted; remaining JSON fields are forwarded to `publish_ui_intent` unchanged (same as `TOPIC_COMMAND`).

Examples:

- Hub: `{"intent": "hey_chef"}`
- Nav: `{"intent": "nav_10_day"}`, `{"intent": "nav_browse"}`
- Export drawer: `{"intent": "export_pdf", "phase": "drawer", "recipe_id": 1}`
- Meal plan: `{"intent": "meal_plan_grocery_rollup"}`

Poll UI state: `GET /api/ui` → `{ "kind", "payload", "flow_overlay"? }`.

## Run

```bash
python -m cooking_assistant --kiosk --kiosk-port 8765
```

Open `http://127.0.0.1:8765/` on the 7-inch display.