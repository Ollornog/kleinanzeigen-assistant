# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/), versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- CI: the `audit` gate ignores GHSA-rr9w-vmjp-9cg9 (pillow ImageMath divide trap) on the `newest` and `floor` resolutions. No fixed pillow release exists yet and the project never calls ImageMath. The ignore is dated in the workflow and is to be removed once pillow ships a fix (follow-up 2027-01-31).

### Changed

- Contact address is now mail@ollornog.de.

- kleinanzeigen-bot pin raised from 2687db6 to fe19f07 (upstream `latest`, 2026-12-01): brings unchanged-images update (#1428, #1430), direct edit link (#1429), safer delete (#1414).

### Fixed

- ci: Dependabot pip jobs work again. The `registries:` block (PyPI as the only Python index) is removed: any
  configured registry switches on `reject-external-code`, and dependabot-core's pip file parser then aborts every
  job with `unexpected_external_code`, so no pip update PR was opened. Guard against dependabot-core#12260 dropped.
- Comments, tests and notes no longer name private infrastructure (a host or a private tool); wording is neutral. No behaviour change.
- CI: the `concurrency` group of `ci.yml` starts with `${{ github.workflow }}`. The nightly repeat run calls `ci.yml` and shares `github.ref` with the push run on `main`; with the bare `ci-<ref>` group it displaced that run.

### Security

- CodeQL `py/stack-trace-exposure` on the item save is a false positive: the text sent back is the app's own validation sentence. A test (`test_invalid_save_answers_with_the_validation_sentence_only`) pins that no traceback, source path or data folder is in the answer.

### Added

- Sidebar shows where a sync stands: "checking Kleinanzeigen …", "2 of 9: KVM Switch", or "1 of 9 done ·
  pause until 04:11:20 · next: KVM Switch".

- Overview: online ads with changes not sent yet are marked "changed, not online" and can be ticked;
  "Send changes" approves the ticked ones and starts the sync (which sends them with its pauses and limits).
- Buttons answer a click: they give a little under the pointer; "take" shows "✓ taken" and the fields it
  filled light up.

- Item actions in two rows: **Kleinanzeigen** (one state button: publish ad / send changes / apply price /
  list again / sync; reserve ⇄ resume; sold …; delete ad) and **kassist** (save, archive, delete). The approve
  toggle is gone: "Publish ad" approves and publishes in one step (`approved: true` in listing.yaml still queues an
  item for the next sync); "List again" brings a withdrawn or sold item back.
- Sold …: sale price and note; the ad is deleted, the folder moves to `<items>/verkauft/<name>` with a
  `sale.yaml` (sale price, note, date, title, ad id).
- Archive: folder to `<items>/archiv/<name>`. `verkauft/` and `archiv/` are never listed as items.
- "Direkt kaufen" (`sell_directly`): the buyer pays through Kleinanzeigen with buyer protection, your price
  applies. Per item in the price card, default in the settings; needs a shipping package and a fixed price or VB.
- Key data **function** (flawless / ok / defect → "Funktion: …") and **bought used** (second / first hand).
  Settings → Templates: which key data go into the ad text by default, like the standard texts.
- The key data condition also fills Kleinanzeigen's condition field (`condition_s`: Neu / Sehr gut / Gut /
  In Ordnung / Defekt) unless the item sets it in its category fields; categories without it are skipped.
- Closing the app window closes the Kleinanzeigen browser once no run holds it; quitting kassist does too.
  Setting `browser.close_with_window` (on by default).

### Changed

- Pause between two actions of a run: 20–55 s by default (was 45–150 s); still set in Settings → General.
- Limits per run: 6 new ads and 15 actions by default (was 3 and 8). What a run leaves over follows in a
  follow-up run 20 minutes later (`limits.followup_minutes`) instead of waiting for the next daily sync; not
  after a captcha.

- Price card: max, min and price type side by side, the last price below, then the price plan and
  "Direkt kaufen" (moved from the shipping card); the AI suggestion sits between the AI text and "Check
  prices". Shipping packages: DHL left, Hermes right, one row per size.
- Item editor polish: all photo tiles one size (the cover keeps its badge), "Add" and "Camera" are tiles at the
  end of the grid; one type scale (card heading, field label, value) instead of uppercase labels and bold
  prices; every control as wide as its column; shipping packages as a grid (size as a small heading, two
  packages per line, faded while shipping is off); reference prices laid out like the price fields with "in the
  text" beside them and the take buttons below; the state card is a list (status, price now, next step) and
  also says which changes are not sent yet, instead of a banner above the page; the main action is a normal
  one-line button.
- Item header: the main action (publish / send changes / sync …) with pause or resume beside it; sold,
  delete on Kleinanzeigen, archive and trash moved into a "More" menu (Kleinanzeigen above the line, local
  below). A save bar with "Save" and "Discard" appears while edits are unsaved; the separate save button and
  the two labelled action rows are gone.
- Item editor reordered: the ad on the left in its own order (photos, title, text, key data, standard texts,
  category, seller), selling on the right: state with the next price step, price (with the price plan folded
  into a one-line summary), shipping and buying, market (reference prices, checks, AI take-over). Availability,
  place, republish, price search and category fields are folded under "Further settings", which says whether
  anything differs from the usual.
- Help texts under fields sit behind an ⓘ next to the label (editor and settings); without JavaScript they stay
  visible.
- Settings: sections listed on the left (item defaults, texts, sellers, general, AI). All item defaults stand
  in one place, grouped like the editor: price, shipping and buying (incl. buy directly), ad text (seller,
  standard texts, key data in text), after expiry, price check.
- New defaults: "reduce to" and the lowest sale price as percent of the start price (for items without own
  values), and words that never count in a price check (items add their own).
- Fields with a default follow it instead of copying it: the editor marks them "default" or "own value", ↺
  puts the default back, and saving leaves unchanged defaults out of the item, so a later change of a default
  reaches it. Items that store a value equal to a default are listed under Settings; after a default changes,
  kassist lists the items that still store the old value and asks whether they should follow (nothing changes
  without a tick).
- AI figures of the last price check can be taken over: the AI suggestion into start / reduce to / min. price
  in one click, the AI median next to the Kleinanzeigen median, and a new AI estimate of the new price (current
  shop price or original RRP, from the AI's knowledge, not searched live) into "market price new".
- The item's action rows are labelled "Kleinanzeigen" and "Local" (was "kassist").
- Price check in the editor runs in the page: the button spins, the market card dims, then only the market
  card and the median button are loaded again, with the result in the card. No reload, no jump, nothing typed
  lost (it is saved first). The AI cross-check runs whenever an AI is set up (no checkbox); if the AI fails,
  the Kleinanzeigen prices still count and the card says why.
- Key data: choosing or typing a value ticks "in text", emptying it unticks.
- No browser `confirm()` pop-ups any more: pause/resume, trash, quit, sending a reply and unsaved edits ask in
  the C22 dialog of the page.
- Item actions are icon buttons (name and explanation as tooltip and `aria-label`), except the state button
  (publish ad / send changes / sync …), which keeps its text.
- Item actions: 2×3 aligned icons (Kleinanzeigen / kassist), the state button to the right spanning both rows;
  "Sold …" only while the ad is online (a private sale without an ad: archive).
- The state button is a tile like New/Sync in the sidebar (icon above, one word per line); the back button
  on the item page is an arrow only (name as tooltip and `aria-label`).
- An open app window reloads itself when kassist was restarted (e.g. after an update), unless edits are unsaved;
  `/status` carries the server run (`boot`).
- The Kleinanzeigen state button (publish ad / send changes / …) saves what is typed first, then sends it,
  instead of asking about unsaved edits.
- "Publish ad" no longer asks for confirmation: the click is the decision.
- Kleinanzeigen actions (price check, publish/send, reserve, resume, delete ad, sold, archive, trash) are
  background jobs: queued in the scheduler, run one after the other with the sync, the page answers at once; the
  pressed button spins (also after a reload), the sidebar shows the job and how many wait, the status poll runs
  every 2 s while jobs are open and reloads the page with the result when one finishes.
- The Kleinanzeigen browser no longer takes the keyboard focus when it starts or shows itself while the bot
  works: Chrome grabs the focus on every appear/restore, kassist hands it straight back to the window that had it
  (X11: xprop/wmctrl). When a person is needed (login, captcha, "show browser") it still comes to the front.
- The editor shows the values from the settings (shipping, publish again, price type, seller) instead of
  "default" – including the default shipping packages; saving writes them into the item.
- Item page: a price card on the right above the market (start price large, reduce-to and minimum with €,
  reference prices own/new/median with their "in the text" tick, shipping and packages); the left card keeps the
  price schedule, the place card only the place.
- Delete (trash) and archive delete an online ad first instead of refusing; the trash button moved from the
  page foot into the kassist row.
- CI: kit 0.73.0 checks unused dependencies in `scripts/check.sh`; `kleinanzeigen-bot` (run as a CLI, never imported)
  is allowed with a reason in `.github/abhaengigkeiten.json`.

### Fixed

- A listing.yaml with empty (null) values in a block the defaults do not have (e.g. the price plan) could
  not be read ("int() argument … NoneType").
- Sidebar: "Show browser" and "Quit kassist" sit together at the bottom (each pushed itself down, so they were
  split apart).
- Price check lost what was typed in the editor: it sent its own form and reloaded the page. It now saves the
  editor first (like "Send changes"), then queues the check; ticking "with AI" is no longer an unsaved edit.
- "asyncio.run() cannot be called from a running event loop" on price check, ad actions and sending a reply: async
  routes called blocking engine code (which starts its own event loop) directly. All of them, and the AI
  proposals/test (which blocked the whole server while the AI ran), now run in a worker thread with their own
  store; a test reads app.py and fails on any direct blocking call in an async route.
- Opening kassist could hide its own window: the focus was handed back to the window active before the
  browser started, even after the kassist window had opened. Now the focus is only taken back from the
  Kleinanzeigen browser itself. The tray raised the wrong window too: `wmctrl -x -a kassist` also matched the
  browser (profile path …/kassist/chrome-profile); the app window is now found by its exact class.
- "Unsaved changes" before a price check: ticking "with AI check" counted as an edit of the item.
- "Send changes" / "Publish ad" from the editor failed with "asyncio.run() cannot be called from a running event
  loop": the save route is async and called the blocking run directly. It now runs in a worker thread; the
  test double runs its own event loop like the real one.
- Publishing with shipping failed ("Individual shipping (shipping_costs) is no longer supported"): Kleinanzeigen
  takes no free shipping price any more. `shipping.cost` is replaced by `shipping.options`, the carrier packages
  of one size (S: DHL_2, Hermes_Päckchen, Hermes_S · M: DHL_5, Hermes_M · L: DHL_10, DHL_20, DHL_31,5, Hermes_L),
  ticked in the editor or as defaults in the settings. An old `cost` is refused with a clear message; the AI
  import turns a stated shipping price into a hint.
- Closing the app window was never noticed: Chrome rewrites its command line into one space-separated field,
  the check looked for separate arguments. Now both forms count, the test uses Chrome's real form.
- A tray click opened a second app window; an open window now comes to the front (`wmctrl`, window class
  `kassist`), a new one opens only if there is none or it cannot be raised.

### Security

- Vendored C22 (`js/c22.js`): a `data-href` on an explorer row or merged cell opens only a target on the GUI's own
  origin; a `javascript:` target ran as script on a double click (CodeQL `js/xss-through-dom`). Only this change of
  C22 PR #160 is applied, noted in `ORIGIN`. Test `tests/test_c22_vendor.py` runs the guard in node.

## [0.1.0] - 2026-11-22

First public release.

### Added

- **Item folders and listing structure.** One folder per item with photos and `listing.yaml`: pricing
  (start, reduce_to, min_sale, schedule), availability window (publish not before, withdraw after),
  location, shipping, seller profiles, standard text blocks, republish, price check, category
  attributes, photo order and skip. `kassist new` writes the commented template; empty values fall back
  to `listing_defaults`. Seller and text block names keep their case and match regardless of case.
  Category is required before approval (picker with the bot's category list, hierarchy columns, search).
- **Import.** `*_inserat_*.md` drafts become a full commented `listing.yaml` (title shortened at a word
  boundary, sections that equal a text block map to `texts`). A folder with only a `.txt`/`.md` file is
  taken as it is (short first line as title) or read by the AI (title, text, prices, price type and
  shipping only where the text says so; prices not in the text are dropped in code; hints go into the
  file header).
- **Price schedule and planner.** Hold the start price, then equal steps (default 3) or a fixed/percent
  step (per-item switch) down to a floor; pure planner for publish, price update, republish after
  expiry and caps per run; "run now" per item; price plan preview with dates.
- **State and sync.** SQLite state, sync with the account's ad list, kleinanzeigen-bot driven with
  explicit ad ids and pinned to commit 2687db6 instead of the rolling tag `latest`; bot errors reported
  from its ERROR lines. Sync on start and daily (setting in hours), messages every 10 minutes while
  ads are online; with nothing online and nothing due there is no sync, no browser and no traffic.
- **Staged changes.** Changes to an online ad (title, text, category, photos, shipping, seller …) are
  shown as pending and only sent after approval; kassist keeps a snapshot of what is online. Key data
  kept as AI context never stages anything.
- **Browser and portal access.** Persistent visible Chrome with its own profile and remote debugging;
  starts only when needed, minimized, and comes to the front for login, captcha, SMS/device check,
  errors and (setting) while ads change. Own ads, messages and price searches run as the page's own
  `fetch()` inside an open Kleinanzeigen tab; connections are closed per tab.
- **Inbox and replies.** Message polling, desktop notifications, reply modes off / draft / on. Drafts
  marked [SCAM?] or [OWNER] (sale or final price agreed, pickup time, address, unanswerable question)
  always wait for the owner; at most N automatic replies per conversation (default 3). The lowest price
  stays secret; the counter-offer is computed (two thirds of the way from the lowest to the asking
  price); the AI never proposes times or places.
- **Price overview.** `kassist prices` and the "Market" column: asking prices of similar ads from a
  Kleinanzeigen search, parsed by content, filtered (search words and model numbers, exclude words,
  own ads, IQR outliers), median and quartiles per item; the last 3 checks are kept in a `market` block
  at the end of `listing.yaml`. Also for listings not ready for approval.
- **AI market check.** `--ai` compares condition, contents and key specs of up to 60 offers with the
  item, treats other brands as comparable with a price adjustment, drops outliers among the adjusted
  prices and suggests start / reduce_to / min_sale.
- **AI providers.** Claude Code (local program, default) and Mistral (API, key via a write-only field,
  pinned model names from the account's list) set up side by side; "Active AI" picks the one asked
  first, the other answers when it fails; test button and status per provider. AI buttons in the editor
  improve the text, suggest titles (≤ 65 characters) and categories (known list only).
- **Key data per item.** Condition (seven levels, editable wording), own purchase price, market price
  new, Kleinanzeigen median and free rows; ticked rows go under the item text, the others are AI context.
- **GUI.** `kassist gui` as an app window (en/de): items list (skeleton first, live filter), full
  listing editor (fixed head with the same actions always in the same places, icons, help text under
  every field), photos (order by dragging, cover, leave out, crop and rotate as a new file, camera
  capture, thumbnails cached on disk), settings in tabs (general, profiles, templates with sortable
  standard texts, shipping, AI), messages with drafts, log, "New" and "Sync" buttons, readable success
  banners, delete to `.papierkorb`. Look from the vendored C22 design system, icons from Lucide.
  Caching of the folder scan, model list and static files.
- **Background mode.** Tray icon (Cinnamon XApp or Ayatana AppIndicator) with Open, Sync now, Show
  browser, Quit; closing the window keeps kassist running; optional start at login (XDG autostart);
  `kassist install-desktop` adds a menu entry.
- **Project.** Published under AGPL-3.0-or-later with English and German README, contributing guide,
  security policy, code of conduct, third-party notices, backlog with decisions (ADRs), CI on GitHub
  (tests, hygiene, packaging smoke test) and a release workflow with checksums.

### Security

- The GUI server listens on 127.0.0.1 only; a Host/Origin guard blocks other websites from driving it.
- Secrets live in `~/.config/kassist/secrets.env` (0600), never in `config.yaml`;
  `examples/config.yaml` keeps the locked-down Claude command (a test guards it).
- Claude Code runs without tools, MCP servers, hooks, CLAUDE.md or saved sessions, outside the project
  folder, because buyer messages are untrusted text.
- Tests run with a throw-away config directory and can never start Chrome, touch a real browser
  window or start an AI program.

[Unreleased]: https://github.com/Ollornog/kleinanzeigen-assistant/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Ollornog/kleinanzeigen-assistant/releases/tag/v0.1.0
