// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Privacy & connectivity: the central place to see — and toggle — every opt-in
// feature that can talk to an external service. Each boolean (AGPS, map tiles,
// weather) has a live switch wired to updateSettings. AI coaching and AGPS
// carry their full configuration in an expandable panel under their row, so
// they don't need standalone sections; the rest expand to explain what they
// send.
import { useState } from "react";
import { api } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { Section, Rows, SettingRow } from "./primitives";
import Switch from "../ui/Switch";
import AgpsConfigPanel from "./AgpsConfigPanel";
import AiConfigPanel from "./AiConfigPanel";

// Chevron that expands a row's configuration panel.
function ExpandButton({ open, onClick, label }) {
  return (
    <button
      type="button" onClick={onClick} aria-label={label} aria-expanded={open}
      className="shrink-0 p-1 rounded text-slate-400 hover:text-slate-600 dark:hover:text-slate-300 transition-colors"
    >
      <svg className={`w-4 h-4 transition-transform ${open ? "rotate-90" : ""}`}
           fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M9 5l7 7-7 7" />
      </svg>
    </button>
  );
}

export default function PrivacySummarySection({ settings, onSaved }) {
  const [busy, setBusy] = useState(null);       // which field is mid-save
  const [expanded, setExpanded] = useState(null); // which row's config panel is open

  const aiProvider = settings?.ai_provider;
  const aiIsLocal = aiProvider === "ollama";
  const aiIsRemote = aiProvider && !aiIsLocal;
  const agpsEnabled = settings?.agps_enabled ?? false;
  // Off until chosen, as on the server (models/user_settings.py says why).
  const weatherEnabled = settings?.weather_enabled ?? false;
  const mapEnabled = settings?.map_enabled ?? false;
  // Whether the server's maps are on: an admin's switch decides it, for every
  // account (backend app.services.maps_switch). A member sees it, not a switch.
  const mapsOn = settings?.maps_on ?? mapEnabled;
  const { user } = useAuth() || {};
  const admin = Boolean(user?.is_admin);
  const wildfireEnabled = settings?.wildfire_enabled ?? false;

  async function toggle(field, next) {
    setBusy(field);
    try {
      await api.updateSettings({ [field]: next });
      await onSaved?.();
    } finally {
      setBusy(null);
    }
  }

  // Each row: its name, what it sends right now, and a switch — or, where
  // the switch is not this account's, what it is. The chevron opens a row's
  // configuration or the longer account of what it sends. Names and wording
  // follow the phone's PrivacyForm (ProfileForms.kt).
  const rows = [
    {
      key: "ai", name: "AI coaching", on: !!aiProvider, control: "status",
      statusText: aiProvider ? (aiIsLocal ? "Local" : "Connected") : "Off",
      tone: aiIsLocal ? "ok" : aiIsRemote ? "warn" : "off",
      desc: aiIsRemote
        ? `Sends training summaries to ${aiProvider === "anthropic" ? "Anthropic" : "OpenAI"}`
        : aiIsLocal ? "Runs on your own Ollama — your data stays home"
        : "Off — open to choose a provider",
      panel: <AiConfigPanel settings={settings} onSaved={onSaved} />,
    },
    {
      key: "agps_enabled", name: "Satellite pre-fetch", on: agpsEnabled, control: "toggle", tone: agpsEnabled ? "warn" : "off",
      desc: agpsEnabled ? "GPS predictions from Garmin, written to the watch" : "No outside requests",
      panel: agpsEnabled ? <AgpsConfigPanel settings={settings} onSaved={onSaved} /> : null,
    },
    {
      key: "map_enabled", name: "Map tiles", on: admin ? mapEnabled : mapsOn,
      control: admin ? "toggle" : "status", statusText: mapsOn ? "On" : "Off",
      tone: mapEnabled || mapsOn ? "ok" : "off",
      desc: admin && mapEnabled ? "Downloaded to your server once, then served from it"
        : mapsOn ? (admin ? "On for this server — another admin turned them on"
          : "On for this server — turned on by its admin")
        : admin ? "No outside requests"
        : "Off — this server's admin turns them on for every account",
      panel: (
        <p className="field-hint">
          Turning this on downloads the worldwide basemap and elevation data from Protomaps and
          Mapterhorn to your server, once (about 3.5 GB), for every account on it — so only an
          admin turns it on or off. After that every tile is served from your own server: your
          location and map view never leave your network.
        </p>
      ),
    },
    {
      key: "weather_enabled", name: "Weather", on: weatherEnabled, control: "toggle", tone: weatherEnabled ? "info" : "off",
      desc: weatherEnabled ? "Sends locations to Open-Meteo for forecasts" : "No outside requests",
      panel: (
        <p className="field-hint">
          Open-Meteo (free, no account) is asked for weather at a race plan&apos;s location and a point
          you tap on the map, by your server, and where your phone last was, for your watch&apos;s
          forecast, by the phone itself — so its forecasts work away from home. Where the phone last
          was is stored on your server, rounded to about a kilometre, and cleared when this is off.
          Each request sends those coordinates and nothing else. Off, which it is until you turn it
          on, race plans pace without a weather adjustment and the map shows no forecast.
        </p>
      ),
    },
    {
      key: "wildfire_enabled", name: "Live wildfire & smoke", on: wildfireEnabled, control: "toggle", tone: wildfireEnabled ? "warn" : "off",
      desc: wildfireEnabled ? "US/Canada fire and NOAA smoke feeds — no location sent" : "No outside requests",
      panel: (
        <p className="field-hint">
          While the map&apos;s Wildfires &amp; Smoke layer is on, your server fetches the country-wide
          fire feeds from NIFC and NRCan and the smoke analysis from NOAA every few minutes. Your
          location and map view are never sent.
        </p>
      ),
    },
  ];

  return (
    <Section title="Privacy & connectivity"
      info="Nothing leaves your hardware unless it is turned on here. Tracks sends no telemetry or analytics.">
      <Rows>
        {rows.map((r) => (
          <SettingRow key={r.key} title={r.name} detail={r.desc} tone={r.tone}
            below={r.panel && expanded === r.key ? r.panel : null}>
            {r.control === "toggle" ? (
              <Switch checked={r.on} disabled={busy === r.key} label={r.name}
                      onChange={v => toggle(r.key, v)} />
            ) : (
              <span className="text-sm text-slate-500 dark:text-slate-400">{r.statusText}</span>
            )}
            {/* A row without a panel (pre-fetch while off) keeps the
                chevron's width, so every switch lines up in one column. */}
            {r.panel ? (
              <ExpandButton open={expanded === r.key} label={`More about ${r.name.toLowerCase()}`}
                            onClick={() => setExpanded(expanded === r.key ? null : r.key)} />
            ) : (
              <span className="w-6 shrink-0" aria-hidden="true" />
            )}
          </SettingRow>
        ))}
      </Rows>
    </Section>
  );
}
