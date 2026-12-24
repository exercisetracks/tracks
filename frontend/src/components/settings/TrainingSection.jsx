// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
// Training: how much detail an activity's graphs draw — the phone's Training
// card (TrainingPrefsForm), whose note this repeats. Four short choices, so
// a segmented row as on the phone rather than a dropdown.
//
// The phone's card also holds a workout reminder and the dashboard's Start
// activity button; both belong to the phone, so the web has neither.
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { Section, FieldRow, useSaveStatus } from "./primitives";
import Tabs from "../ui/Tabs";

const CHART_DETAIL_NOTE = "How many points an activity's graphs draw. Lower is faster to load but smooths over " +
  "short peaks — a sprint, a surge on a climb. Raw draws every sample the watch recorded and can be slow on " +
  "very long activities. Only the graphs change: summary numbers are always computed from every sample.";

const OPTIONS = [
  { key: "low", label: "Low" }, { key: "medium", label: "Medium" },
  { key: "high", label: "High" }, { key: "raw", label: "Raw" },
];

export default function TrainingSection({ settings, onSaved }) {
  const [detail, setDetail] = useState(settings?.chart_resolution ?? "high");
  const { status, startSave, markSaved, markError } = useSaveStatus();

  useEffect(() => { setDetail(settings?.chart_resolution ?? "high"); }, [settings]);

  async function save(v) {
    setDetail(v);
    startSave();
    try { await api.updateSettings({ chart_resolution: v }); onSaved(); markSaved(); }
    catch { markError(); }
  }

  return (
    <Section title="Training" status={status}>
      <FieldRow label="Chart detail" info={CHART_DETAIL_NOTE}>
        <Tabs stretch tabs={OPTIONS} value={detail} onChange={save} label="Chart detail" />
      </FieldRow>
    </Section>
  );
}
