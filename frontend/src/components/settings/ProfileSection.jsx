// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Profile: name, units, biological sex, weight, height, age and time zone —
// one card, laid out as the phone's Profile card (BodyForm, ProfileForms.kt):
// units beside sex, and weight, height and age on one row. It was two cards
// here (Profile and Body Stats), which the phone never split.
//
// Text and numbers save on blur; the choices and the time zone at once. Until
// there are runs to measure, the body numbers set the estimate running paces
// start from (backend calculators/plan/running_fitness.py).
//
// Age is required: it is asked at setup, and a blank here is not saved — the
// stored value stays — so it cannot be cleared from Settings either.
import { useCallback, useEffect, useState } from "react";
import { api } from "../../api/client";
import { useAuth } from "../../auth/AuthContext";
import { ageFromBirthYear, birthYearFromAge, MAX_AGE, MIN_AGE } from "../../lib/age";
import { INPUT, SELECT, Section, FieldRow, InlineError, UnitInput, useSaveStatus } from "./primitives";
import Tabs from "../ui/Tabs";
import { setAccountZone } from "../../lib/today";

const TIMEZONES_COMMON = [
  "UTC",
  "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles",
  "America/Anchorage", "America/Honolulu",
  "Europe/London", "Europe/Paris", "Europe/Berlin", "Europe/Stockholm",
  "Europe/Helsinki", "Europe/Moscow",
  "Asia/Dubai", "Asia/Kolkata", "Asia/Bangkok", "Asia/Shanghai",
  "Asia/Tokyo", "Asia/Seoul",
  "Australia/Sydney", "Australia/Melbourne", "Pacific/Auckland",
];

/** What biological sex is used for — the phone's SEX_NOTE says the same. */
const SEX_NOTE = "Chooses which anatomy model the muscle diagrams draw, and sets starting run paces. " +
  "Sorry — there are only male and female models for now; a more androgynous one isn't available yet.";

export default function ProfileSection({ user, settings, onSaved }) {
  const { refreshUser } = useAuth();
  const imperial = settings?.units === "imperial";
  const toDisplay = useCallback((kg) => {
    if (kg == null) return "";
    return imperial ? (kg * 2.20462).toFixed(1) : kg.toFixed(1);
  }, [imperial]);
  const toDisplayHeight = useCallback((cm) => {
    if (cm == null) return "";
    return imperial ? (cm / 2.54).toFixed(1) : cm.toFixed(1);
  }, [imperial]);

  const [name, setName] = useState(user?.name ?? "");
  const [units, setUnits] = useState(settings?.units ?? "metric");
  const [tz, setTz] = useState(settings?.timezone ?? "UTC");
  const [weight, setWeight] = useState("");
  const [height, setHeight] = useState("");
  const [sex, setSex] = useState("");
  const [age, setAge] = useState("");
  const [ageError, setAgeError] = useState("");
  const { status, startSave, markSaved, markError } = useSaveStatus();

  useEffect(() => { setName(user?.name ?? ""); }, [user]);
  useEffect(() => {
    setUnits(settings?.units ?? "metric");
    setTz(settings?.timezone ?? "UTC");
    setWeight(toDisplay(settings?.weight_kg));
    setHeight(toDisplayHeight(settings?.height_cm));
    setSex(settings?.sex || "");
    setAge(settings?.birth_year != null ? String(ageFromBirthYear(settings.birth_year)) : "");
    setAgeError("");
  }, [settings, toDisplay, toDisplayHeight]);

  async function save(payload) {
    startSave();
    try {
      await api.updateSettings(payload);
      onSaved();
      markSaved();
    } catch { markError(); }
  }

  async function saveName() {
    if (!name.trim() || name.trim() === user?.name) return;
    startSave();
    try {
      await api.updateMe({ name: name.trim() });
      await refreshUser();
      onSaved();
      markSaved();
    } catch { markError(); }
  }

  function saveUnits(v) { setUnits(v); save({ units: v }); }
  function saveSex(v) { setSex(v); save({ sex: v }); }
  function saveTz(v) { setTz(v); setAccountZone(v); save({ timezone: v }); }

  function saveWeight() {
    const val = parseFloat(weight);
    if (weight === "" || isNaN(val)) return;
    save({ weight_kg: imperial ? val / 2.20462 : val });
  }

  function saveHeight() {
    const val = parseFloat(height);
    if (height === "" || isNaN(val)) return;
    save({ height_cm: imperial ? val * 2.54 : val });
  }

  function saveAge() {
    const year = birthYearFromAge(age);
    if (year == null) {
      setAgeError(`Enter an age from ${MIN_AGE} to ${MAX_AGE}.`);
      return;
    }
    setAgeError("");
    if (year !== settings?.birth_year) save({ birth_year: year });
  }

  return (
    <Section title="Profile" status={status}
      info="Until you have runs recorded, your weight, height, age and sex set the paces a running plan starts from. After that, your runs do.">
      <FieldRow label="Name">
        <input className={INPUT} type="text" value={name}
          onChange={e => setName(e.target.value)}
          onBlur={saveName}
          placeholder="Your name" />
      </FieldRow>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <FieldRow label="Units">
          <Tabs stretch tabs={[{ key: "metric", label: "Metric" }, { key: "imperial", label: "Imperial" }]}
            value={units} onChange={saveUnits} label="Units" />
        </FieldRow>
        {/* Two buttons rather than a dropdown, as in setup and on the phone:
            both choices are visible without opening anything. */}
        <FieldRow label="Biological sex" info={SEX_NOTE}>
          <Tabs stretch tabs={[{ key: "male", label: "Male" }, { key: "female", label: "Female" }]}
            value={sex} onChange={saveSex} label="Biological sex" />
        </FieldRow>
      </div>
      <div>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <FieldRow label="Weight">
            <UnitInput unit={imperial ? "lb" : "kg"} type="number" step="0.1" min={0} aria-label="Weight"
              placeholder={imperial ? "165" : "75"} value={weight}
              onChange={e => setWeight(e.target.value)} onBlur={saveWeight} />
          </FieldRow>
          <FieldRow label="Height">
            <UnitInput unit={imperial ? "in" : "cm"} type="number" step="0.5" min={0} aria-label="Height"
              placeholder={imperial ? "70" : "175"} value={height}
              onChange={e => setHeight(e.target.value)} onBlur={saveHeight} />
          </FieldRow>
          {/* Accounts made before age was required may have none yet; say so
              here, since nothing else will ask again. */}
          <FieldRow label="Age" hint={settings?.birth_year == null ? "Required" : null}>
            <UnitInput type="number" step="1" min={MIN_AGE} max={MAX_AGE} required aria-label="Age"
              placeholder="35" value={age} aria-invalid={!!ageError}
              onChange={e => setAge(e.target.value)} onBlur={saveAge} />
          </FieldRow>
        </div>
        <InlineError msg={ageError} />
      </div>
      {/* The phone has no such field: it keeps the account's zone in step
          with its own (AppContainer.syncTimezone). */}
      <FieldRow label="Time zone">
        <select className={SELECT} value={tz} onChange={e => saveTz(e.target.value)} aria-label="Time zone">
          {TIMEZONES_COMMON.map(t => <option key={t} value={t}>{t.replace(/_/g, " ")}</option>)}
        </select>
      </FieldRow>
    </Section>
  );
}
